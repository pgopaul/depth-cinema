"""Left and right views from a frame and its depth."""
import ctypes
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    _lib = ctypes.CDLL(os.path.join(ROOT, "native", "warp.dll" if sys.platform == "win32" else "warp.so"))
    _lib.dc_warp.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_float, ctypes.c_float, ctypes.c_void_p, ctypes.c_int64]
    _lib.dc_warp.restype = ctypes.c_int
except OSError:          # e.g. an antivirus removed it: use the slower method below
    _lib = None
WORKERS = max(2, min(12, (os.cpu_count() or 4) - 2))
_pool = ThreadPoolExecutor(WORKERS)
TEAR = 99.0          # stretch background beside near objects; tested cleaner than tearing it


def disparity(depth, w, h, strength, popout):
    """strength: total left/right separation as % of picture width.
    popout 0..1: how much of the scene sits in front of the screen."""
    d = cv2.dilate(depth, np.ones((5, 5), np.uint8))            # near objects keep their full edge
    d = cv2.resize(d, (w, h), interpolation=cv2.INTER_LINEAR)
    cv2.subtract(d, 1.0 - popout, d)
    return cv2.multiply(d, strength / 100.0 * w / 2.0)


def _warp_slow(bgr, disp, sign):
    """Same idea with OpenCV only: find, by repeated refinement, what lands on each pixel."""
    h, w = disp.shape
    x = np.tile(np.arange(w, dtype=np.float32), (h, 1))
    y = np.repeat(np.arange(h, dtype=np.float32)[:, None], w, 1)
    at = x - sign * disp
    for _ in range(4):
        at = x - sign * cv2.remap(disp, at, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.remap(bgr, at, y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT_101)


def make_sbs(bgr, disp, out=None):
    h, w = bgr.shape[:2]
    if out is None:
        out = np.empty((h, w * 2, 3), np.uint8)
    if _lib is None:
        for sign, eye in ((1.0, out[:, :w]), (-1.0, out[:, w:])):
            eye[:] = _warp_slow(bgr, disp, sign)
        return out
    bgr, disp = np.ascontiguousarray(bgr), np.ascontiguousarray(disp, np.float32)
    n = max(1, WORKERS // 2)
    edges = [h * i // n for i in range(n + 1)]
    jobs = [_pool.submit(_lib.dc_warp, bgr.ctypes.data, disp.ctypes.data, w, a, b, sign, TEAR,
                         out.ctypes.data + off, out.strides[0])
            for sign, off in ((1.0, 0), (-1.0, w * 3)) for a, b in zip(edges, edges[1:])]
    if any(j.result() for j in jobs):
        raise MemoryError("Not enough memory to build the 3D frame")
    return out
