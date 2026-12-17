"""Checks this PC: graphics card, video encoder and speed. Run "Check my PC.bat"."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from core import stereo, video
from core.depth import DepthModel, SteadyDepth

print("Depth Cinema check\n")
im = np.random.default_rng(1).integers(0, 255, (1080, 1920, 3), np.uint8)
m = DepthModel(1920, 1080, "Balanced")
print("Depth runs on the", m.device, "" if not m.note else "\n  reason: " + m.note)
m.raw(im)
t = time.time()
for _ in range(10):
    raw, small = m.raw(im)
d = (time.time() - t) / 10
depth = SteadyDepth()(raw, small)
t = time.time()
for _ in range(5):
    stereo.make_sbs(im, stereo.disparity(depth, 1920, 1080, 2.0, .5))
s = (time.time() - t) / 5
print("Video encoder:", {"hevc_nvenc": "graphics card (fast)"}.get(video.encoder(), "processor (slower)"))
print("3D builder:", "fast" if stereo._lib else "slower fallback (an antivirus may have blocked native\\warp.dll)")
print(f"Depth {d * 1000:.0f} ms, 3D {s * 1000:.0f} ms per 1080p frame")
fps = 1 / max(d, s / 2)
print(f"Expect very roughly {fps:.0f} frames a second at best: a 2-hour film in about {172800 / fps / 3600:.1f} hours")
