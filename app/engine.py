"""Face detection + embedding. Wraps InsightFace (SCRFD detector + ArcFace embedder)."""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

import app.cuda_setup  # noqa: F401  (must precede onnxruntime import)
import onnxruntime as ort

from app.config import CONFIG, Config

ort.set_default_logger_severity(3)  # silence provider-fallback spam


@dataclass(frozen=True)
class Face:
    bbox: tuple[int, int, int, int]  # x1, y1, x2, y2
    det_score: float
    sharpness: float
    embedding: np.ndarray  # L2-normalised, shape (512,)

    @property
    def size(self) -> int:
        return min(self.bbox[2] - self.bbox[0], self.bbox[3] - self.bbox[1])


class FaceEngine:
    def __init__(self, config: Config = CONFIG, use_gpu: bool = True):
        from insightface.app import FaceAnalysis

        self.config = config
        providers = ["CPUExecutionProvider"]
        if use_gpu and "CUDAExecutionProvider" in ort.get_available_providers():
            providers.insert(0, "CUDAExecutionProvider")
        # Only load the two models we need (detection + recognition).
        self._app = FaceAnalysis(
            name=config.model_name, providers=providers,
            allowed_modules=["detection", "recognition"],
        )
        self._app.prepare(ctx_id=0 if providers[0].startswith("CUDA") else -1,
                          det_size=(config.det_size, config.det_size))

    def analyze(self, frame_bgr: np.ndarray) -> list[Face]:
        """Return faces that pass the quality gates. Low-quality faces are dropped, not matched."""
        cfg = self.config
        out: list[Face] = []
        h, w = frame_bgr.shape[:2]
        for f in self._app.get(frame_bgr):
            x1, y1, x2, y2 = (int(v) for v in f.bbox)
            x1, y1, x2, y2 = max(x1, 0), max(y1, 0), min(x2, w), min(y2, h)
            if x2 - x1 < 1 or y2 - y1 < 1:
                continue
            if f.det_score < cfg.min_det_score or min(x2 - x1, y2 - y1) < cfg.min_face_px:
                continue
            crop = cv2.cvtColor(frame_bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
            sharp = float(cv2.Laplacian(crop, cv2.CV_64F).var())
            if sharp < cfg.min_sharpness:
                continue
            out.append(Face((x1, y1, x2, y2), float(f.det_score), sharp,
                            np.asarray(f.normed_embedding, dtype=np.float32)))
        return out
