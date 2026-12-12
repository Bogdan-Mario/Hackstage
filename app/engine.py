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


def _face_model_dir(name: str, det_size: int) -> str:
    """A folder holding only the two models we use from an insightface pack, as fixed-shape copies.

    * FaceAnalysis creates a session for every .onnx file in the pack (buffalo_l has five) and only then drops the ones
      not in allowed_modules: on an NPU / GPU that means compiling three unused models at every start.
    * Fixed shapes (detector at det_size, embedder at batch 1: faces are embedded one at a time) let an NPU / GPU
      compile each model once at load. With the pack's dynamic shapes the embedder alone held 646 MB on the NPU instead
      of 350 MB, and the detector needed a second, dynamic session next to the fixed-size one.
    Models are picked by the rules insightface routes with: a detector has 5+ outputs; 192 px inputs are landmark
    models, 96 px attribute models; a recognizer has another square input of 112+ px.
    """
    import glob
    from pathlib import Path

    import onnx
    from insightface.model_zoo.scrfd import _static_scrfd_model
    from insightface.utils.storage import ensure_available

    src = Path(ensure_available("models", name, root="~/.insightface"))
    dst = Path.home() / ".cache" / "hackstage" / "face-models" / f"{name}-{det_size}"
    if len(list(dst.glob("*.onnx"))) == 2:
        return str(dst)           # made on an earlier start (reading the models takes seconds)
    det = rec = None
    for f in sorted(glob.glob(str(src / "*.onnx"))):
        g = onnx.load(f, load_external_data=False).graph
        dims = [d.dim_value for d in g.input[0].type.tensor_type.shape.dim]
        if len(g.output) >= 5:
            det = (f, g.input[0].name)
        elif len(dims) == 4 and dims[2] == dims[3] and dims[2] not in (192, 96) and dims[2] >= 112 and dims[2] % 16 == 0:
            rec = f
    if not det or not rec:        # an unusual pack: let insightface load it as it is
        return str(src)
    dst.mkdir(parents=True, exist_ok=True)
    tmp = dst / "partial"
    tmp.mkdir(exist_ok=True)
    (tmp / Path(det[0]).name).write_bytes(_static_scrfd_model(det[0], (det_size, det_size), det[1]))
    m = onnx.load(rec)
    for v in (m.graph.input[0], *m.graph.output):
        d0 = v.type.tensor_type.shape.dim[0]
        d0.ClearField("dim_param")
        d0.dim_value = 1
    onnx.save(m, str(tmp / Path(rec).name))
    for f in tmp.iterdir():       # move into place only when both are complete
        f.replace(dst / f.name)
    tmp.rmdir()
    return str(dst)


class FaceEngine:
    def __init__(self, config: Config = CONFIG, use_gpu: bool = True):
        from insightface.app import FaceAnalysis

        self.config = config
        devices = accel.candidates("face") if use_gpu else ["cpu"]
        model_dir = _face_model_dir(config.model_name, config.det_size)
        last: Exception | None = None
        for dev in devices:   # an accelerator that refuses a model falls back to the next device
            try:
                # Only load the two models we need (detection + recognition).
                self._app = FaceAnalysis(name=model_dir, allowed_modules=["detection", "recognition"],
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
