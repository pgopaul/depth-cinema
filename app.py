"""Depth Cinema: turns ordinary videos into 3D for a Quest headset. Everything runs on this PC."""
import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
from tkinter import filedialog

import customtkinter as ctk
import cv2
import numpy as np
from PIL import Image

from core import video
from core.depth import DETAIL, DepthModel, SteadyDepth, depth_size
from core.share import Share
from core.stereo import disparity, make_sbs

WIN = sys.platform == "win32"
BG, PANEL, RAISED, LINE = "#15181d", "#1c2026", "#282e36", "#39414c"
TEXT, MUTED, ACCENT, ACCENT_HOVER, INK, BAD = "#eceae6", "#a5a9b1", "#f2a052", "#ffb770", "#1b1307", "#ff8d7a"
DATA = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~/.config"), "Depth Cinema")
TYPES = "*.mp4 *.mkv *.mov *.avi *.m4v *.webm *.wmv *.ts *.m2ts *.mpg *.mpeg *.flv *.3gp *.vob"
VIEWS = ["3D wiggle", "Depth", "Red-cyan", "Original"]
DEFAULTS = {"strength": 2.0, "popout": 0.5, "detail": "Balanced", "layout": list(video.LAYOUT)[0],
            "height": "Up to 1080p", "folder": os.path.join(os.path.expanduser("~"), "Videos", "Depth Cinema")}


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(os.path.join(DATA, "settings.json"), encoding="utf-8") as f:
            saved = json.load(f)
        ok = {"detail": DETAIL, "layout": video.LAYOUT, "height": video.MAX_HEIGHT}
        for k in s:
            if isinstance(saved.get(k), (int, float) if isinstance(s[k], float) else str) and (k not in ok or saved[k] in ok[k]):
                s[k] = saved[k]
        s["strength"], s["popout"] = min(4.0, max(0.5, s["strength"])), min(1.0, max(0.0, s["popout"]))
    except (OSError, ValueError, AttributeError):
        pass
    return s


def log(text):
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, "log.txt"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + text + "\n")
    except OSError:
        pass


def span(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min"
    return f"{sec // 3600} h {sec % 3600 // 60:02d} min"


def clock(sec):
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


class Item:
    def __init__(self, info):
        self.info, self.status, self.state = info, "", "waiting"


class App(ctk.CTk):
    def __init__(self, paths=()):
        super().__init__(fg_color=BG)
        self.title("Depth Cinema")
        self.geometry("1180x780")
        self.minsize(1020, 700)
        self.s = load_settings()
        self.items, self.current, self.made = [], None, []
        self.calls, self.wants = queue.Queue(), queue.Queue()
        self.busy, self.cancel, self.share, self.closing = False, threading.Event(), None, False
        self.preview, self.wiggle, self.token, self.picture = None, 0, 0, None
        self.font = lambda size=14, weight="normal": ctk.CTkFont(size=size, weight=weight)
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        threading.Thread(target=self._preview_worker, daemon=True).start()
        self.after(40, self._pump)
        self.after(170, self._tick)
        if paths:
            self.add(paths)

    # ---------- layout ----------
    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        left = ctk.CTkFrame(self, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(22, 11), pady=(20, 10))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(left, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ctk.CTkLabel(head, text="Depth Cinema", font=self.font(22, "bold"), text_color=TEXT).pack(side="left")
        self.views = ctk.CTkSegmentedButton(head, values=VIEWS, command=lambda _: self._draw(), font=self.font(13),
                                            fg_color=PANEL, unselected_color=PANEL, unselected_hover_color=RAISED,
                                            selected_color=RAISED, selected_hover_color=RAISED, text_color=TEXT, height=32)
        self.views.set(VIEWS[0])
        self.views.pack(side="right")

        self.stage = ctk.CTkFrame(left, fg_color="#0c0e11", corner_radius=10)
        self.stage.grid(row=1, column=0, sticky="nsew")
        self.stage.grid_propagate(False)
        self.stage.pack_propagate(False)
        self.screen = ctk.CTkLabel(self.stage, text="", font=self.font(15), text_color=MUTED)
        self.screen.place(relx=.5, rely=.5, anchor="center")
        self.empty = ctk.CTkFrame(self.stage, fg_color="transparent")
        ctk.CTkLabel(self.empty, text="Choose a video to see it in 3D", font=self.font(20, "bold"), text_color=TEXT).pack(pady=(0, 6))
        ctk.CTkLabel(self.empty, text="Films, phone clips and old family videos all work.", font=self.font(14), text_color=MUTED).pack(pady=(0, 18))
        self._button(self.empty, "Add videos", self.browse, main=True, width=150).pack()
        self.empty.place(relx=.5, rely=.5, anchor="center")
        self.stage.bind("<Configure>", lambda e: self._draw())

        bar = ctk.CTkFrame(left, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", pady=(10, 8))
        bar.grid_columnconfigure(0, weight=1)
        self.seek = ctk.CTkSlider(bar, from_=0, to=1, command=self._seeking, progress_color=LINE, fg_color=RAISED,
                                  button_color=TEXT, button_hover_color="#ffffff", height=18)
        self.seek.set(0.2)
        self.seek.grid(row=0, column=0, sticky="ew")
        self.seek.bind("<ButtonRelease-1>", lambda e: self.ask_preview(), add="+")
        self.when = ctk.CTkLabel(bar, text="0:00", width=120, anchor="e", font=self.font(13), text_color=MUTED)
        self.when.grid(row=0, column=1, padx=(10, 0))

        self.list = ctk.CTkScrollableFrame(left, height=118, fg_color=PANEL, corner_radius=10,
                                           scrollbar_button_color=LINE, scrollbar_button_hover_color=MUTED)
        self.list._scrollbar.configure(height=0)       # otherwise it forces the list to be 200 high
        self.list.grid(row=3, column=0, sticky="ew")
        self.list.grid_columnconfigure(0, weight=1)

        side = ctk.CTkFrame(self, width=330, fg_color=PANEL, corner_radius=10)
        side.grid(row=0, column=1, sticky="ns", padx=(11, 22), pady=(20, 10))
        side.pack_propagate(False)
        pad = {"padx": 20, "anchor": "w"}

        self.k_strength = self._slider(side, "3D strength", 0.5, 4.0, 35, "strength")
        self.k_popout = self._slider(side, "Position", 0.0, 1.0, 20, "popout")
        self._choice(side, "Depth detail", list(DETAIL), "detail")
        self._choice(side, "Picture size", list(video.MAX_HEIGHT), "height")
        self._choice(side, "3D format", list(video.LAYOUT), "layout")

        ctk.CTkLabel(side, text="Save to", font=self.font(14, "bold"), text_color=TEXT).pack(pady=(14, 0), **pad)
        row = ctk.CTkFrame(side, fg_color="transparent")
        row.pack(fill="x", padx=20)
        self.where = ctk.CTkLabel(row, text="", font=self.font(13), text_color=MUTED, anchor="w")
        self.where.pack(side="left", fill="x", expand=True)
        self._button(row, "Change", self.pick_folder, width=76, height=30).pack(side="right")
        self._show_folder()

        foot = ctk.CTkFrame(side, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=20, pady=18)
        self.b_test = self._button(foot, "Make a 30-second test", lambda: self.start(True), height=38)
        self.b_test.pack(fill="x", pady=(0, 8))
        self.b_go = self._button(foot, "Convert to 3D", lambda: self.start(False), main=True, height=46)
        self.b_go.pack(fill="x")

        base = ctk.CTkFrame(self, fg_color="transparent")
        base.grid(row=1, column=0, columnspan=2, sticky="ew", padx=22, pady=(0, 16))
        base.grid_columnconfigure(0, weight=1)
        self.bar = ctk.CTkProgressBar(base, height=6, fg_color=RAISED, progress_color=ACCENT)
        self.bar.set(0)
        self.bar.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        self.msg = ctk.CTkLabel(base, text="Add a video to begin.", font=self.font(14), text_color=MUTED, anchor="w", justify="left", wraplength=800)
        self.msg.grid(row=1, column=0, sticky="w")
        self.b_open = self._button(base, "Open folder", self.open_folder, width=112)
        self.b_open.grid(row=1, column=1, padx=8)
        self.b_share = self._button(base, "Send to Quest", self.toggle_share, width=136)
        self.b_share.grid(row=1, column=2)
        self._rows()
        self._buttons()

    def _button(self, parent, text, cmd, main=False, width=120, height=34):
        return ctk.CTkButton(parent, text=text, command=cmd, width=width, height=height, corner_radius=8,
                             font=self.font(15 if main else 13, "bold" if main else "normal"),
                             fg_color=ACCENT if main else RAISED, hover_color=ACCENT_HOVER if main else LINE,
                             text_color=INK if main else TEXT, text_color_disabled="#6d7178" if not main else "#6b4a28")

    def _slider(self, parent, title, lo, hi, steps, key):
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=(16, 2))
        ctk.CTkLabel(top, text=title, font=self.font(14, "bold"), text_color=TEXT).pack(side="left")
        note = ctk.CTkLabel(top, text="", font=self.font(13), text_color=MUTED)
        note.pack(side="right")

        def say(v):
            if key == "strength":
                word = "Gentle" if v < 1.5 else "Natural" if v <= 2.5 else "Strong" if v <= 3 else "May tire your eyes"
                note.configure(text=f"{v:.1f}  {word}", text_color=ACCENT if v > 3 else MUTED)
            else:
                note.configure(text="Behind the screen" if v < .3 else "Around the screen" if v <= .7 else "Towards you")

        def moved(v):
            self.s[key] = round(float(v), 2)
            say(self.s[key])
            self._redo()
        s = ctk.CTkSlider(parent, from_=lo, to=hi, number_of_steps=steps, command=moved, fg_color=RAISED, progress_color=ACCENT,
                          button_color=TEXT, button_hover_color="#ffffff", height=18)
        s.set(self.s[key])
        s.pack(fill="x", padx=18)
        say(self.s[key])
        return s

    def _choice(self, parent, title, values, key):
        ctk.CTkLabel(parent, text=title, font=self.font(14, "bold"), text_color=TEXT).pack(anchor="w", padx=20, pady=(14, 3))

        def chosen(v):
            self.s[key] = v
            if key != "layout":
                self.ask_preview()
        m = ctk.CTkOptionMenu(parent, values=values, command=chosen, font=self.font(13), dropdown_font=self.font(13), height=34,
                              fg_color=RAISED, button_color=RAISED, button_hover_color=LINE, text_color=TEXT,
                              dropdown_fg_color=RAISED, dropdown_hover_color=LINE, dropdown_text_color=TEXT, corner_radius=8)
        m.set(self.s[key])
        m.pack(fill="x", padx=20)

    # ---------- videos ----------
    def browse(self):
        got = filedialog.askopenfilenames(title="Choose videos", filetypes=[("Videos", TYPES), ("All files", "*.*")])
        if got:
            self.add(got)

    def add(self, paths):
        self.say("Reading the video…")

        def work():
            good, bad = [], []
            for p in paths:
                try:
                    good.append(Item(video.Info(os.path.abspath(p))))
                except Exception as e:
                    bad.append(f"{os.path.basename(p)}: {e}")
                    log(f"add {p}: {e!r}")
            self.calls.put(lambda: self._added(good, bad))
        threading.Thread(target=work, daemon=True).start()

    def _added(self, good, bad):
        have = {i.info.path for i in self.items}
        new = [i for i in good if i.info.path not in have]
        self.items += new
        if new:
            self.empty.place_forget()
            self.select(new[0])
            self.say("Adjust the 3D, then make a short test before converting a whole film.")
        if bad:
            self.say(bad[0], BAD)
        elif not new:
            self.say("That video is already in the list.")
        self._rows()
        self._buttons()

    def select(self, item):
        self.current = item
        self.seek.set(0.2)
        self._time()
        self._rows()
        self.ask_preview()

    def remove(self, item):
        if item.state == "working":
            return
        self.items.remove(item)
        if item is self.current:
            self.current, self.preview, self.picture = None, None, None
            if self.items:
                self.select(self.items[0])
            else:
                self.token += 1
                self._blank("")
                self.empty.place(relx=.5, rely=.5, anchor="center")
        self._rows()
        self._buttons()

    def _rows(self):
        for w in self.list.winfo_children():
            w.destroy()
        for n, it in enumerate(self.items):
            on = it is self.current
            row = ctk.CTkFrame(self.list, fg_color=RAISED if on else "transparent", corner_radius=8, height=36)
            row.grid(row=n, column=0, sticky="ew", pady=1)
            row.grid_columnconfigure(0, weight=1)
            name = os.path.basename(it.info.path)
            name = name if len(name) < 58 else name[:38] + "…" + name[-18:]
            a = ctk.CTkLabel(row, text=name, anchor="w", font=self.font(13), text_color=TEXT)
            a.grid(row=0, column=0, sticky="ew", padx=12, pady=4)
            b = ctk.CTkLabel(row, text=it.status or f"{it.info.size[1]}p   {clock(it.info.duration)}", font=self.font(13),
                             text_color={"done": ACCENT, "failed": BAD}.get(it.state, MUTED))
            b.grid(row=0, column=1, padx=10)
            it.label = b
            for w in (row, a, b):
                w.bind("<Button-1>", lambda e, it=it: self.select(it))
            if it.state != "working":
                ctk.CTkButton(row, text="Remove", width=64, height=26, font=self.font(12), fg_color="transparent", hover_color=LINE,
                              text_color=MUTED, command=lambda it=it: self.remove(it)).grid(row=0, column=2, padx=(0, 6))
        if self.items:
            ctk.CTkButton(self.list, text="Add more videos", width=130, height=28, font=self.font(13), fg_color="transparent",
                          hover_color=LINE, text_color=ACCENT, anchor="w", command=self.browse).grid(row=len(self.items), column=0, sticky="w", pady=4)
        else:
            ctk.CTkLabel(self.list, text="Videos you add will be listed here.", font=self.font(13), text_color=MUTED).grid(row=0, column=0, pady=34)

    # ---------- preview ----------
    def _at(self):
        return self.seek.get() * max(0.0, self.current.info.duration - 0.5) if self.current else 0

    def _time(self):
        self.when.configure(text=f"{clock(self._at())} / {clock(self.current.info.duration)}" if self.current else "0:00")

    def _seeking(self, _):
        self._time()

    def ask_preview(self):
        if not self.current:
            return
        if self.busy:
            return self.say("The preview is paused while a video converts.")
        self.token += 1
        self._blank("Working out the depth…")
        self.wants.put((self.token, self.current.info, self._at(), self.s["detail"]))

    def _preview_worker(self):
        model, key = None, None
        while True:
            job = self.wants.get()
            while not self.wants.empty():
                job = self.wants.get()
            if job is None:
                model, key = None, None        # give the memory back before a conversion
                continue
            token, info, at, detail = job
            try:
                im = video.grab(info, at, 720)
                h, w = im.shape[:2]
                size = depth_size(w, h, detail)
                if key != (size, detail):
                    model, key = None, None
                    model = DepthModel(w, h, detail)
                    key = (size, detail)
                    if model.note:
                        log("graphics card not used: " + model.note)
                depth = SteadyDepth()(*model.raw(im))
                self.calls.put(lambda t=token, i=im, d=depth, dev=model.device: self._previewed(t, i, d, dev))
            except Exception as e:
                log(traceback.format_exc())
                self.calls.put(lambda t=token, e=e: t == self.token and self._blank(str(e)[:220]))

    def _previewed(self, token, im, depth, device):
        if token != self.token:
            return
        self.preview = (im, depth)
        self.device = device
        if device == "processor":
            self.say("Using the processor, which is slow. Updating your graphics driver usually fixes this.", ACCENT)
        self._redo()

    def _redo(self):
        if not self.preview:
            return
        im, depth = self.preview
        h, w = im.shape[:2]
        self.pair = make_sbs(im, disparity(depth, w, h, self.s["strength"], self.s["popout"]))
        self._draw()

    def _blank(self, text):
        self.preview = None
        self.screen.configure(image=self._image(np.zeros((2, 2, 3), np.uint8) + np.uint8([17, 14, 12])), text=text)

    def _image(self, bgr):
        k = self._get_window_scaling()
        h, w = bgr.shape[:2]
        self.picture = ctk.CTkImage(Image.fromarray(bgr[:, :, ::-1]), size=(max(1, w / k), max(1, h / k)))
        return self.picture

    def _draw(self):
        if not self.preview:
            return
        im, depth = self.preview
        h, w = im.shape[:2]
        view = self.views.get()
        if view == "Original":
            p = im
        elif view == "Depth":
            p = cv2.applyColorMap((cv2.resize(depth, (w, h)) * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
        elif view == "Red-cyan":
            p = self.pair[:, w:].copy()
            p[:, :, 2] = self.pair[:, :w, 2]
        else:
            p = self.pair[:, :w] if self.wiggle else self.pair[:, w:]
        k = min((self.stage.winfo_width() - 4) / w, (self.stage.winfo_height() - 4) / h)
        if k <= 0.02:
            return
        p = cv2.resize(p, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
        self.screen.configure(image=self._image(p), text="")

    def _tick(self):
        self.wiggle ^= 1
        if self.preview and self.views.get() == VIEWS[0]:
            self._draw()
        self.after(170, self._tick)

    # ---------- converting ----------
    def start(self, test):
        if self.busy:
            self.cancel.set()
            self.say("Stopping…")
            return
        jobs = [self.current] if test else [i for i in self.items if i.state != "done"] or list(self.items)
        if not jobs or not jobs[0]:
            return
        try:
            os.makedirs(self.s["folder"], exist_ok=True)
        except OSError:
            return self.say("That save folder cannot be used. Choose another one.", BAD)
        self.save()
        self.busy = True
        self.cancel = threading.Event()
        self.token += 1
        self.wants.put(None)
        at = self._at()
        opts = dict(strength=self.s["strength"], popout=self.s["popout"], detail=self.s["detail"],
                    layout=video.LAYOUT[self.s["layout"]], max_h=video.MAX_HEIGHT[self.s["height"]])
        for i in jobs:
            i.state, i.status = "waiting", "Waiting" if len(jobs) > 1 else ""
        self._rows()
        self._buttons()
        self.say("Starting…")
        threading.Thread(target=self._work, args=(jobs, test, at, opts, self.s["folder"], self.cancel), daemon=True).start()

    def _work(self, jobs, test, at, opts, folder, cancel):
        if WIN:
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)       # keep the PC awake
        last, failed = None, 0
        for it in jobs:
            if cancel.is_set():
                break
            self.calls.put(lambda it=it: self._state(it, "working", "Converting"))
            try:
                start = min(at, max(0, it.info.duration - 30)) if test else 0
                dst = video.output_path(it.info.path, folder, opts["layout"], test)
                latest = [0]

                def progress(n, total, fps, left, dev, it=it):
                    if time.time() - latest[0] > 0.25 or n >= total:
                        latest[0] = time.time()
                        self.calls.put(lambda: self._progress(it, n, total, fps, left, dev))
                last = video.convert(it.info.path, dst, start=start, length=30 if test else None, progress=progress, cancel=cancel, **opts)
                log(f"done {last}")
                self.calls.put(lambda it=it, r=last: self._finished(it, r, test))
            except video.Cancelled:
                self.calls.put(lambda it=it: self._state(it, "waiting", "Stopped"))
            except Exception as e:
                failed += 1
                log(traceback.format_exc())
                text = str(e) if isinstance(e, video.VideoError) else f"Something went wrong: {e}"
                self.calls.put(lambda it=it, t=text: (self._state(it, "failed", "Failed"), self.say(t[:300], BAD)))
        if WIN:
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        self.calls.put(lambda: self._over(cancel.is_set(), failed))

    def _state(self, it, state, status):
        it.state, it.status = state, status
        self._rows()

    def _progress(self, it, n, total, fps, left, dev):
        self.bar.set(n / total)
        if not self.cancel.is_set():
            self.say(f"{n / total:.0%} done, {span(left)} left.  {fps:.1f} frames a second on the {dev}.")
        if it.label.winfo_exists():
            it.label.configure(text=f"{n / total:.0%}")

    def _finished(self, it, r, test):
        self.made.insert(0, r["path"])
        self._state(it, "waiting" if test else "done", "Test ready" if test else "Done")
        if r["warning"]:
            return self.say(r["warning"], ACCENT)
        if test:
            whole = it.info.frames / max(r["fps"], 1e-3)
            self.say(f"Test ready. The whole video would take about {span(whole)}.", TEXT)
        else:
            self.say(f"Saved {os.path.basename(r['path'])}", TEXT)

    def _over(self, stopped, failed):
        self.busy = False
        self.bar.set(0 if stopped or failed else 1)
        if stopped:
            self.say("Stopped. Nothing was left behind.")
        self._rows()
        self._buttons()
        if self.closing:
            self.quit_now()

    # ---------- small things ----------
    def _buttons(self):
        on = "normal" if self.items else "disabled"
        n = len([i for i in self.items if i.state != "done"]) or len(self.items)
        self.b_test.configure(state="disabled" if self.busy else on)
        self.b_go.configure(state=on, text="Stop" if self.busy else
                            f"Convert {n} videos to 3D" if n > 1 else "Convert to 3D")

    def say(self, text, color=MUTED):
        self.msg.configure(text=text, text_color=color)

    def pick_folder(self):
        d = filedialog.askdirectory(title="Save 3D videos to")
        if d:
            self.s["folder"] = os.path.normpath(d)
            self._show_folder()
            self.save()

    def _show_folder(self):
        f = self.s["folder"]
        self.where.configure(text=f if len(f) < 28 else "…" + f[-26:])

    def open_folder(self):
        os.makedirs(self.s["folder"], exist_ok=True)
        os.startfile(self.s["folder"]) if WIN else subprocess.Popen(["xdg-open", self.s["folder"]])

    def toggle_share(self):
        if self.share:
            self.share.stop()
            self.share = None
            self.b_share.configure(text="Send to Quest", fg_color=RAISED)
            return self.say("Sharing is off.")
        folder = self.s["folder"]

        def files():
            old = []
            if os.path.isdir(folder):
                old = [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".mp4") and "_3D_" in f]
            return sorted(set(old) | set(self.made), key=lambda f: -os.path.getmtime(f) if os.path.exists(f) else 0)
        try:
            self.share = Share(files)
        except OSError as e:
            log(repr(e))
            return self.say("Sharing could not start. Another program may be blocking it.", BAD)
        self.b_share.configure(text="Stop sharing", fg_color=LINE)
        self.say(f"In the Quest browser, open  {self.share.url}   (same Wi-Fi; allow it if Windows asks)", TEXT)

    def save(self):
        try:
            os.makedirs(DATA, exist_ok=True)
            with open(os.path.join(DATA, "settings.json"), "w", encoding="utf-8") as f:
                json.dump(self.s, f, indent=1)
        except OSError as e:
            log(repr(e))

    def _pump(self):
        try:
            while True:
                self.calls.get_nowait()()
        except queue.Empty:
            pass
        except Exception:
            log(traceback.format_exc())
        self.after(40, self._pump)

    def close(self):
        if self.busy:
            from tkinter import messagebox
            if not messagebox.askyesno("Depth Cinema", "A video is still converting. Stop it and close?"):
                return
            self.closing = True
            self.cancel.set()
            return self.say("Stopping…")
        self.quit_now()

    def quit_now(self):
        self.save()
        if self.share:
            self.share.stop()
        self.destroy()


def main():
    ctk.set_appearance_mode("dark")
    App(sys.argv[1:]).mainloop()


if __name__ == "__main__":
    main()
