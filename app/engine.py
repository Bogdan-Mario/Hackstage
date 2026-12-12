"""Face detection + embedding. Wraps InsightFace (SCRFD detector + ArcFace embedder)."""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

import onnxruntime as ort

from app import accel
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


def _static_detector_factory(device: str):
    """Session factory for insightface's fixed-size face-detector sessions.

    insightface builds one exact-shape detector session per input size (NPUs only run fixed shapes), but it copies the
    providers without their options, so an OpenVINO session would silently land on OpenVINO's default device (the CPU).
    This factory builds those sessions on the device we chose instead.
    """
    def factory(model_file, input_size, reference_session):
        if model_file is None:
            return reference_session
        from insightface.model_zoo.scrfd import _static_scrfd_model   # insightface's own exact-shape model builder
        src = _static_scrfd_model(model_file, input_size, reference_session.get_inputs()[0].name)
        return ort.InferenceSession(src, **accel.session_kwargs(device, "face"))
    return factory


class FaceEngine:
    def __init__(self, config: Config = CONFIG, use_gpu: bool = True):
        from insightface.app import FaceAnalysis

        self.config = config
        devices = accel.candidates("face") if use_gpu else ["cpu"]
        last: Exception | None = None
        for dev in devices:   # an accelerator that refuses a model falls back to the next device
            try:
                # Only load the two models we need (detection + recognition).
                self._app = FaceAnalysis(name=config.model_name, allowed_modules=["detection", "recognition"],
                                         resolution_session_factory=_static_detector_factory(dev),
                                         **accel.session_kwargs(dev, "face"))
                # insightface switches every model back to the CPU when ctx_id < 0
                self._app.prepare(ctx_id=-1 if dev == "cpu" else 0, det_size=(config.det_size, config.det_size))
                # compile now (first frame would otherwise stall a camera) and prove the device really works
                self._app.get(np.zeros((config.det_size, config.det_size, 3), np.uint8))
                self._app.models["recognition"].get_feat(np.zeros((112, 112, 3), np.uint8))
                accel.note("face", dev)
                self.device = dev
                break
            except Exception as e:
                last = e
                print(f"[accel] face models failed on {dev}: {str(e).splitlines()[0]}", flush=True)
        else:
            raise RuntimeError("face models could not be loaded on any device") from last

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
