"""Central, immutable configuration. Override via environment variables."""
import os
from dataclasses import dataclass


def _f(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


@dataclass(frozen=True)
class Config:
    # Cosine similarity thresholds (ArcFace/buffalo_l). Tuned by scripts/eval_threshold.py.
    alert_threshold: float = _f("HS_ALERT_T", 0.50)    # >= : strong match -> alert
    review_threshold: float = _f("HS_REVIEW_T", 0.38)  # >= : weak match -> flagged "low confidence"
    # Face quality gates: below these we do not attempt recognition at all.
    min_det_score: float = _f("HS_MIN_DET", 0.50)
    min_face_px: int = int(_f("HS_MIN_FACE_PX", 40))
    min_sharpness: float = _f("HS_MIN_SHARP", 20.0)
    det_size: int = int(_f("HS_DET_SIZE", 480))
    model_name: str = os.environ.get("HS_MODEL", "buffalo_l")
    db_path: str = os.environ.get("HS_DB", "data/hackstage.db")
    snapshot_dir: str = os.environ.get("HS_SNAPSHOTS", "data/snapshots")
    snapshot_retention_hours: float = _f("HS_RETENTION_H", 24.0)


CONFIG = Config()
