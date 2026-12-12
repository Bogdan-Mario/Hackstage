"""Zone definitions per camera, loaded from configs/zones.yaml and scaled to the real frame size."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

from app.analytics.density import Calibration, ZoneCounter

DEFAULT = Path(__file__).resolve().parents[2] / "configs" / "zones.yaml"


def load_zones(path: str | None = None) -> dict:
    p = Path(path or os.environ.get("HS_ZONES_CONFIG") or DEFAULT)
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("cameras", {}) if p.exists() else {}


RESTRICTED = Path(__file__).resolve().parents[2] / "configs" / "restricted.yaml"


def load_restricted(path: str | None = None) -> dict:
    """camera id -> list of restricted areas ({name, polygon, hours?}); empty when the file is missing."""
    p = Path(path or os.environ.get("HS_RESTRICTED_CONFIG") or RESTRICTED)
    cams = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("cameras", {}) if p.exists() else {}
    return {cam: v.get("areas", []) for cam, v in cams.items()}


DOORS = Path(__file__).resolve().parents[2] / "configs" / "doors.yaml"


def load_doors(path: str | None = None) -> dict:
    """camera id -> list of controlled doors ({name, line, inside}); empty when the file is missing."""
    p = Path(path or os.environ.get("HS_DOORS_CONFIG") or DOORS)
    cams = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("cameras", {}) if p.exists() else {}
    return {cam: v.get("doors", []) for cam, v in cams.items()}


def build_counters(camera_id: str, frame_w: int, frame_h: int, density_cfg: dict, zones: dict | None = None) -> list[ZoneCounter]:
    """ZoneCounters for one camera at the given frame size (empty list if the camera has no zones)."""
    out = []
    for z in (zones if zones is not None else load_zones()).get(camera_id, {}).get("zones", []):
        px = lambda pts: [(x * frame_w, y * frame_h) for x, y in pts]
        cal = z.get("calibration")
        calib = Calibration(px(cal["image_pts"]), [tuple(g) for g in cal["ground_m"]]) if cal else None
        zc = ZoneCounter(z["name"], px(z["polygon"]), density_cfg, calib)
        zc.assumed = bool(cal and cal.get("assumed"))
        zc.ztype = z.get("type", "walkway")
        out.append(zc)
    return out
