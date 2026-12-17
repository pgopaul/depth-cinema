"""Depth estimation, kept steady from frame to frame."""
import os
import cv2
import numpy as np
import onnxruntime as ort

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.path.join(ROOT, "models", "depth_anything_v2_small.onnx")
DETAIL = {"Fast": 392, "Balanced": 518, "Fine": 770}     # long side, multiples of 14
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def depth_size(w, h, detail):
    side = DETAIL[detail]
    if w >= h:
        return side, max(14, round(side * h / w / 14) * 14)
    return max(14, round(side * w / h / 14) * 14), side


class DepthModel:
    """Runs on the graphics card through DirectML, or on the processor if that fails."""

    def __init__(self, w, h, detail="Balanced", force_cpu=False):
        self.w, self.h = depth_size(w, h, detail)
        self.detail, self.note = detail, ""
        self.device = "processor"
        self.sess = None
        if not force_cpu and "DmlExecutionProvider" in ort.get_available_providers() and not DepthModel.card_failed:
            try:
                self._open(["DmlExecutionProvider", "CPUExecutionProvider"])
                if "DmlExecutionProvider" not in self.sess.get_providers():
                    raise RuntimeError("DirectML did not start; the graphics driver may be too old")
                self._check_card()
                self.device = "graphics card"
            except Exception as e:                    # driver or memory trouble
                self.note = DepthModel.card_failed = str(e)[:300]
                self.sess = None
        if self.sess is None:
            self.note = self.note or (DepthModel.card_failed if not force_cpu else "")
            self._open(["CPUExecutionProvider"])

    card_failed = ""
    card_checked = False

    def _check_card(self):
        """Once per run: the card must give the same depth as the processor does."""
        scene = np.zeros((self.h, self.w, 3), np.uint8)
        scene[:] = np.linspace(230, 60, self.h, dtype=np.uint8)[:, None, None]
        cv2.circle(scene, (self.w // 2, self.h // 2), self.h // 4, (40, 90, 200), -1)
        mine = self.raw(scene)[0]
        if DepthModel.card_checked:
            return
        theirs = DepthModel(self.w, self.h, self.detail, force_cpu=True).raw(scene)[0]
        if np.corrcoef(mine.ravel(), theirs.ravel())[0, 1] < 0.98:
            raise RuntimeError("The graphics card gave wrong depth results")
        DepthModel.card_checked = True

    def _open(self, providers):
        o = ort.SessionOptions()
        o.log_severity_level = 3
        o.add_free_dimension_override_by_name("batch_size", 1)
        o.add_free_dimension_override_by_name("height", self.h)
        o.add_free_dimension_override_by_name("width", self.w)
        if providers[0].startswith("Dml"):
            o.enable_mem_pattern = False
            o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self.sess = ort.InferenceSession(MODEL, o, providers=providers)
        self.inp = self.sess.get_inputs()[0].name

    def raw(self, bgr):
        s = cv2.resize(bgr, (self.w, self.h), interpolation=cv2.INTER_AREA)
        x = (s[:, :, ::-1].astype(np.float32) / 255.0 - MEAN) / STD
        d = self.sess.run(None, {self.inp: x.transpose(2, 0, 1)[None]})[0]
        d = np.asarray(d, np.float32).reshape(d.shape[-2], d.shape[-1])
        if not np.isfinite(d).all():
            raise RuntimeError("The depth model returned invalid numbers")
        return d, s


class SteadyDepth:
    """Turns raw depth into 0 (far) .. 1 (near) without flicker.

    The near/far range drifts slowly inside a shot and resets on a cut. Parts of the
    picture that are not moving lean on the previous depth; moving parts do not."""

    def __init__(self):
        self.lo = self.hi = None
        self.prev = self.prev_grey = None

    def __call__(self, raw, small):
        grey = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        tiny = cv2.resize(grey, (32, 18), interpolation=cv2.INTER_AREA).astype(np.float32)
        cut = True
        if self.prev is not None:
            hist = [cv2.calcHist([g], [0], None, [32], [0, 256]) for g in (grey, self.prev_grey)]
            for q in hist:
                cv2.normalize(q, q, 1, 0, cv2.NORM_L1)
            far_apart = cv2.compareHist(hist[0], hist[1], cv2.HISTCMP_BHATTACHARYYA)
            moved = float(np.abs(tiny - self.tiny).mean())
            cut = moved > 38 or (moved > 14 and far_apart > 0.35)
        lo, hi = np.percentile(raw[::2, ::2], (1, 99))
        if cut:
            self.lo, self.hi = float(lo), float(hi)
        else:
            self.lo += 0.08 * (float(lo) - self.lo)
            self.hi += 0.08 * (float(hi) - self.hi)
        d = np.clip((raw - self.lo) / max(self.hi - self.lo, 1e-3), 0, 1).astype(np.float32)
        if not cut:
            change = cv2.blur(cv2.absdiff(grey, self.prev_grey), (9, 9)).astype(np.float32)
            jump = np.abs(d - self.prev)
            keep = 0.75 * np.exp(-change / 5.0) * np.exp(-jump / 0.15)
            d = d * (1 - keep) + self.prev * keep
        self.prev, self.prev_grey, self.tiny = d, grey, tiny
        self.was_cut = cut
        return d
