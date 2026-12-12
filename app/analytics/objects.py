"""COCO object detector (YOLOX-s, Apache-2.0) for people and bags. No faces, no identities: boxes and classes only.

The ONNX file is the official Megvii release (see docs/LICENCES.md). Pre/post-processing follows the upstream
`demo_onnx.py`: letterbox to 640x640 with grey padding, BGR 0-255 input, grid decode of the three stride levels.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

import app.cuda_setup  # noqa: F401  (registers the pip-installed CUDA DLLs; must precede onnxruntime)

DEVICE = os.environ.get("HS_DEVICE", "cuda")     # "cuda" falls back to the CPU by itself; HS_DEVICE=cpu forces the CPU
MODEL_PATH = Path(os.environ.get("HS_OBJECT_MODEL", Path(__file__).resolve().parents[2] / "models" / "yolox_s_coco.onnx"))
PERSON = 0
BAG_CLASSES = {24: "backpack", 26: "handbag", 28: "suitcase"}   # COCO ids
_SIZE = 640


@dataclass
class Det:
    cls: int
    score: float
    bbox: tuple[float, float, float, float]   # x, y, w, h in the original frame

    @property
    def label(self) -> str:
        from app.analytics.threat import THREAT_CLASSES
        return "person" if self.cls == PERSON else (BAG_CLASSES.get(self.cls) or THREAT_CLASSES.get(self.cls) or str(self.cls))


def _grids() -> tuple[np.ndarray, np.ndarray]:
    gs, ss = [], []
    for stride in (8, 16, 32):
        n = _SIZE // stride
        xv, yv = np.meshgrid(np.arange(n), np.arange(n))
        gs.append(np.stack((xv, yv), 2).reshape(-1, 2))
        ss.append(np.full((n * n, 1), stride))
    return np.concatenate(gs).astype(np.float32), np.concatenate(ss).astype(np.float32)


class ObjectBackend:
    def __init__(self, model_path: str | Path | None = None, device: str | None = None,
                 score_thr: float = 0.3, nms_thr: float = 0.45):
        import onnxruntime as ort
        p = Path(model_path or MODEL_PATH)
        if not p.exists():
            raise FileNotFoundError(f"{p} not found; download yolox_s.onnx from the YOLOX 0.1.1rc0 release (docs/SETUP.md)")
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if (device or DEVICE) == "cuda" else ["CPUExecutionProvider"]
        self._sess = ort.InferenceSession(str(p), providers=providers)
        self._in = self._sess.get_inputs()[0].name
        self._grid, self._stride = _grids()
        self.score_thr, self.nms_thr = score_thr, nms_thr
        self._lock = threading.Lock()

    def detect(self, frame, classes: set[int] | None = None) -> list[Det]:
        h, w = frame.shape[:2]
        r = min(_SIZE / h, _SIZE / w)
        img = np.full((_SIZE, _SIZE, 3), 114, np.uint8)
        img[: int(h * r), : int(w * r)] = cv2.resize(frame, (int(w * r), int(h * r)), interpolation=cv2.INTER_LINEAR)
        x = img.transpose(2, 0, 1)[None].astype(np.float32)
        with self._lock:
            out = self._sess.run(None, {self._in: x})[0][0]
        out = out.copy()
        out[:, :2] = (out[:, :2] + self._grid) * self._stride
        out[:, 2:4] = np.exp(out[:, 2:4]) * self._stride
        scores_all = out[:, 4:5] * out[:, 5:]
        cls = scores_all.argmax(1)
        score = scores_all[np.arange(len(cls)), cls]
        keep = score >= self.score_thr
        if classes is not None:
            keep &= np.isin(cls, list(classes))
        if not keep.any():
            return []
        b, cls, score = out[keep, :4], cls[keep], score[keep]
        xywh = np.stack([b[:, 0] - b[:, 2] / 2, b[:, 1] - b[:, 3] / 2, b[:, 2], b[:, 3]], 1) / r
        idx = cv2.dnn.NMSBoxes(xywh.tolist(), score.tolist(), self.score_thr, self.nms_thr)
        dets = []
        for i in np.array(idx).reshape(-1):
            x0, y0, bw, bh = xywh[i]
            x0, y0 = max(float(x0), 0.0), max(float(y0), 0.0)
            dets.append(Det(int(cls[i]), float(score[i]), (x0, y0, min(float(bw), w - x0), min(float(bh), h - y0))))
        return dets
