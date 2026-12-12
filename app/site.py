"""The festival site as one flat map (configs/site.yaml): where cameras, steward posts and report areas are.

Used for the "last seen" trail of a case and for suggesting the nearest free steward when dispatching an event.
Positions are metres on the site plan; distances are straight lines (good enough to pick between posts).
"""
from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path

import yaml

DEFAULT = Path(__file__).resolve().parents[1] / "configs" / "site.yaml"
REPORT_CAMERA = "phone-report"     # guest reports have no camera; their zone gives the place (app/analytics/reports.py)


@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    p = Path(path)
    raw = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    m = raw.get("map") or {}
    return {"map": {"name": m.get("name", "Site"), "width_m": float(m.get("width_m", 100)), "height_m": float(m.get("height_m", 100))},
            "cameras": raw.get("cameras") or {}, "posts": raw.get("posts") or {}, "zones": raw.get("zones") or {}}


def load_site(path: str | None = None) -> dict:
    return _load(str(path or os.environ.get("HS_SITE_CONFIG") or DEFAULT))


def place_of_camera(site: dict, cam_id: str) -> dict | None:
    c = site["cameras"].get(cam_id)
    return {"x": c["x"], "y": c["y"], "label": c.get("label", cam_id)} if c else None


def place_of_event(site: dict, ev: dict) -> dict | None:
    """Where an event happened: its camera's position, or for a guest report the position of the area it names."""
    if ev.get("camera_id") == REPORT_CAMERA:
        z = site["zones"].get(ev.get("zone") or "")
        return {"x": z["x"], "y": z["y"], "label": ev["zone"]} if z else None
    return place_of_camera(site, ev.get("camera_id", ""))


def distance(a: dict, b: dict) -> float:
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


def suggest_staff(site: dict, ev: dict, devices: list[dict]) -> list[dict]:
    """Staff phones for an event, best first: available ones by distance from the event to their post, then available
    ones whose post is unknown, then busy ones. Each entry: id, name, post, post_label, status, distance_m (or None)."""
    here = place_of_event(site, ev)
    out = []
    for d in devices:
        post = site["posts"].get(d.get("post") or "")
        dist = round(distance(here, post)) if here and post else None
        out.append({"id": d["id"], "name": d["name"], "post": d.get("post"), "post_label": post.get("label") if post else None,
                    "status": d.get("status") or "available", "distance_m": dist, "push": bool(d.get("push_sub"))})
    rank = lambda s: (s["status"] != "available", s["distance_m"] is None, s["distance_m"] or 0, s["name"])
    return sorted(out, key=rank)
