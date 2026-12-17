"""Reads a video, turns every frame into a left/right pair, writes a file the Quest can play."""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import cv2
import numpy as np

from .depth import DepthModel, SteadyDepth, depth_size
from .stereo import disparity, make_sbs

NOWIN = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
LAYOUT = {"Full SBS (best quality)": "full", "Half SBS (smaller file)": "half"}
MAX_HEIGHT = {"Up to 1080p": 1080, "Up to 1440p": 1440, "Same as original": 2160}


class Cancelled(Exception):
    pass


class VideoError(Exception):
    """Message is written for the person using the app."""


def ffmpeg():
    if os.environ.get("DC_FFMPEG"):
        return os.environ["DC_FFMPEG"]
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(args, **k):
    return subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", *args], stdin=subprocess.DEVNULL,
                          capture_output=True, **NOWIN, **k)


def _rate(fps):
    for n in (24000, 30000, 60000, 48000, 120000):
        if abs(fps - n / 1001) < 0.006:
            return Fraction(n, 1001)
    return Fraction(fps).limit_denominator(1000)


class Info:
    def __init__(self, path):
        self.path = path
        text = _run(["-i", path]).stderr.decode("utf-8", "replace")
        video = [l for l in text.splitlines() if re.search(r"Stream #0.*: Video:", l) and "attached pic" not in l]
        if not video:
            raise VideoError("This file has no video that can be read. It may be damaged or copy-protected.")
        v = video[0]
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
        self.duration = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0
        m = re.search(r"([\d.]+)(k?) fps", v) or re.search(r"([\d.]+)(k?) tbr", v)
        fps = float(m[1]) * (1000 if m[2] else 1) if m else 25.0
        t = re.search(r"([\d.]+) tbr", v)         # phones wander a little around their real rate
        if t and fps != float(t[1]) and abs(float(t[1]) - fps) < 0.1 * fps:
            fps = float(t[1])
        self.fps = _rate(fps if 1 <= fps <= 125 else 30.0)
        self.stream = re.search(r"#(0:\d+)", v)[1]
        self.hdr = "smpte2084" in v or "arib-std-b67" in v
        self.audio = re.findall(r"Stream #0.*: Audio: (\w+)", text)
        self.subs = re.findall(r"Stream #0.*: Subtitle: (\w+)", text)
        m = re.search(r"(\d{2,5})x(\d{2,5})", v)
        self.size = (int(m[1]), int(m[2])) if m else (0, 0)
        m = re.search(r"Video: \w+.*?yuv\w*\(([^)]*)\)", v)
        tags = m[1] if m else ""
        self.matrix = "auto" if re.search(r"bt709|bt2020|bt470|smpte170|gbr", tags) or self.size[1] < 720 else "bt709"

    @property
    def frames(self):
        return int(self.duration * self.fps)


def _filters(info, max_h):
    f = ["yadif=deint=interlaced"]
    if info.hdr:     # bring HDR films into the normal range so colours do not look washed out
        f.append("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius:param=0.6:desat=0:peak=5,"
                 "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    matrix = "bt709" if info.hdr else info.matrix
    f.append(f"scale=w='2*trunc(iw*sar*min(1,{max_h}/ih)/2)':h='2*trunc(ih*min(1,{max_h}/ih)/2)'"
             f":in_color_matrix={matrix}:flags=lanczos+accurate_rnd,setsar=1")
    return f


def grab(info, at, max_h=1080):
    """One frame, as it will be used in the conversion."""
    for t in (at, max(0, at - 1), 0):
        r = _run(["-ss", f"{t:.3f}", "-i", info.path, "-map", info.stream, "-frames:v", "1",
                  "-vf", ",".join(_filters(info, max_h)), "-f", "image2pipe", "-c:v", "bmp", "-"])
        if r.stdout:
            im = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
            if im is not None:
                return im
    raise VideoError("Could not read a picture from this video.\n" + r.stderr.decode("utf-8", "replace")[-300:])


_encoder = None


def encoder():
    """The graphics card's encoder when it works, otherwise the processor."""
    global _encoder
    if _encoder is None:
        _encoder = "libx264"
        t = _run(["-f", "lavfi", "-i", "color=s=640x360:d=0.2", "-c:v", "hevc_nvenc", "-f", "null", "-"])
        if t.returncode == 0:
            _encoder = "hevc_nvenc"
    return _encoder


def _encode_args(enc, width):
    if enc == "hevc_nvenc":
        return ["-c:v", enc, "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "24", "-b:v", "0",
                "-spatial-aq", "1", "-tag:v", "hvc1"]
    if width > 4096:      # too wide for H.264 on the headset
        return ["-c:v", "libx265", "-preset", "veryfast", "-crf", "21", "-tag:v", "hvc1", "-x265-params", "log-level=error"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19"]


def output_path(src, folder, layout, test=False):
    stem = os.path.splitext(os.path.basename(src))[0]
    tag = "_LRF_Full_SBS" if layout == "full" else "_LR_Half_SBS"
    base = os.path.join(folder or os.path.dirname(src), f"{stem}{' test' if test else ''}_3D{tag}")
    path, n = base + ".mp4", 2
    while os.path.exists(path):
        path, n = f"{base} ({n}).mp4", n + 1
    return path


def _put(q, item, stop):
    while not stop.is_set():
        try:
            return q.put(item, timeout=0.2)
        except queue.Full:
            pass


def _get(q, stop):
    while not stop.is_set():
        try:
            return q.get(timeout=0.2)
        except queue.Empty:
            pass
    return None


def convert(src, dst, strength=2.0, popout=0.5, detail="Balanced", layout="full", max_h=1080,
            start=0.0, length=None, progress=None, cancel=None, force_cpu=False):
    """progress(done, total, fps, seconds_left, device). Returns a dict about the finished job."""
    cancel = cancel or threading.Event()
    info = Info(src)
    first = grab(info, start, max_h)
    h, w = first.shape[:2]
    out_w = w * 2 if layout == "full" else w
    span = min(length or 1e12, max(0.0, info.duration - start)) if info.duration else length
    total = max(1, int((span or 0) * info.fps))
    folder = os.path.dirname(os.path.abspath(dst))
    need = (span or 60) * out_w * h * 2.2 / 4147200 * 1.2e6 * 1.3
    free = shutil.disk_usage(folder).free
    if free < need * 2:
        raise VideoError(f"Not enough space: about {need * 2 / 1e9:.1f} GB is needed while converting, "
                         f"and {free / 1e9:.1f} GB is free. Choose another folder or Half SBS.")
    dw, dh = depth_size(w, h, detail)
    model = DepthModel(dw, dh, detail, force_cpu)
    steady = SteadyDepth()
    enc = encoder()
    part = dst + ".part.mkv"
    errors, stop = [], threading.Event()
    rate = f"{info.fps.numerator}/{info.fps.denominator}"
    seek = ["-ss", f"{start:.3f}"] if start else []
    limit = ["-t", f"{length:.3f}"] if length else []
    log_r, log_w = deque(maxlen=20), deque(maxlen=20)

    reader = subprocess.Popen(
        [ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", *seek, *limit, "-i", src, "-map", info.stream,
         "-vf", ",".join([f"fps={rate}:start_time=0", *_filters(info, max_h)]),
         "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, **NOWIN)
    writer = subprocess.Popen(
        [ffmpeg(), "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
         "-s", f"{out_w}x{h}", "-r", rate, "-i", "-",
         "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd,format=yuv420p",
         *_encode_args(enc, out_w), "-g", str(max(1, round(info.fps * 2))),
         "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv", part],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, bufsize=0, **NOWIN)

    frames, ready = queue.Queue(6), queue.Queue(8)
    builders = ThreadPoolExecutor(3)
    size, done = w * h * 3, [0]

    def guard(fn):
        def run():
            try:
                fn()
            except BaseException as e:
                errors.append(e)
                stop.set()
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def drain(pipe, log):
        for line in iter(pipe.readline, b""):
            log.append(line.decode("utf-8", "replace").strip())

    def read():
        while not stop.is_set():
            buf = bytearray(size)
            view, got = memoryview(buf), 0
            while got < size:
                n = reader.stdout.readinto(view[got:])
                if not n:
                    break
                got += n
            if got < size:
                break
            _put(frames, np.frombuffer(buf, np.uint8).reshape(h, w, 3), stop)
        _put(frames, None, stop)

    def build(frame, depth):
        sbs = make_sbs(frame, disparity(depth, w, h, strength, popout))
        return cv2.resize(sbs, (out_w, h), interpolation=cv2.INTER_AREA) if layout == "half" else sbs

    def think():
        while not stop.is_set():
            f = _get(frames, stop)
            if f is None:
                break
            raw, small = model.raw(f)
            _put(ready, builders.submit(build, f, steady(raw, small)), stop)
        _put(ready, None, stop)

    def write():
        t0, marks = time.time(), deque(maxlen=60)
        while not stop.is_set():
            job = _get(ready, stop)
            if job is None:
                break
            view = memoryview(job.result()).cast("B")
            sent = 0
            while sent < len(view):
                sent += writer.stdin.write(view[sent:])
            done[0] += 1
            now = time.time()
            marks.append(now)
            if progress and (done[0] % 5 == 0 or done[0] == 1):
                speed = (len(marks) - 1) / (now - marks[0]) if len(marks) > 5 else done[0] / max(now - t0, 1e-3)
                progress(done[0], max(total, done[0]), speed, max(0, total - done[0]) / max(speed, 1e-3), model.device)

    for pipe, log in ((reader.stderr, log_r), (writer.stderr, log_w)):
        threading.Thread(target=drain, args=(pipe, log), daemon=True).start()
    began = time.time()
    threads = [guard(read), guard(think), guard(write)]
    try:
        while any(t.is_alive() for t in threads):
            if cancel.is_set():
                stop.set()
                raise Cancelled()
            if stop.is_set():
                break
            time.sleep(0.05)
        if errors:
            time.sleep(0.2)
            raise VideoError("The conversion stopped: " + (" ".join(log_w) or str(errors[0]) or type(errors[0]).__name__)[:400])
        writer.stdin.close()
        if writer.wait() != 0:
            raise VideoError("Saving the video failed: " + " ".join(log_w)[:400])
        if not done[0]:
            raise VideoError("No pictures could be read from this video. " + " ".join(log_r)[:300])
        if span and done[0] < total * 0.97 - 5:
            damaged = f"Only {done[0] / float(info.fps):.0f} of {span:.0f} seconds could be read; the original may be damaged."
        else:
            damaged = ""
        _finish(info, part, dst, seek, limit)
    finally:
        stop.set()
        for p in (reader, writer):
            if p.poll() is None:
                p.kill()
            p.wait()
        builders.shutdown(wait=True, cancel_futures=True)
        if os.path.exists(part) and os.path.exists(dst):
            os.remove(part)
        elif os.path.exists(part) and (cancel.is_set() or errors or not done[0]):
            os.remove(part)
    took = time.time() - began
    return {"path": dst, "frames": done[0], "seconds": took, "fps": done[0] / took, "device": model.device,
            "encoder": enc, "size": (out_w, h), "warning": damaged, "note": model.note}


def _finish(info, part, dst, seek, limit):
    """Adds the original sound and text subtitles. Falls back step by step, never losing the video."""
    keep = all(a in ("aac", "ac3", "eac3", "mp3") for a in info.audio)
    sound = ["-map", "1:a?", "-c:a", *(["copy"] if keep else ["aac", "-b:a", "256k"])]
    again = ["-map", "1:a?", "-c:a", "aac", "-b:a", "256k"]
    subs = []
    for i, s in enumerate(info.subs):
        if s in ("subrip", "ass", "ssa", "mov_text", "webvtt", "text"):
            subs += ["-map", f"1:s:{i}"]
    subs = subs and [*subs, "-c:s", "mov_text"]
    tag = ["-tag:v", "hvc1"] if encoder() == "hevc_nvenc" else []
    temp = dst + ".joining.mp4"
    tries = [sound + subs, sound, again] if info.audio or subs else [[]]
    for extra in tries:
        r = _run(["-v", "error", "-y", "-i", part, *seek, *limit, "-i", info.path, "-map", "0:v", *extra,
                  "-c:v", "copy", *tag, "-map_metadata", "-1", "-map_chapters", "-1" if seek or limit else "1",
                  "-movflags", "+faststart", temp])
        if r.returncode == 0:
            os.replace(temp, dst)
            return
    if os.path.exists(temp):
        os.remove(temp)
    raise VideoError("The 3D picture was made but the sound could not be joined to it. "
                     f"The silent version is saved as {os.path.basename(part)}.")
