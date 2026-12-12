"""ID-card attributes (height, hair colour, eye colour) and a cautious check against what the camera sees.

The face match decides who someone is. These attributes are only a second opinion shown to the human reviewer:
  * hair colour is estimated from the camera frame (rough, lighting dependent) -> match / differs / unknown
  * height and eye colour cannot be measured reliably at gate-camera distance -> shown as "not measured"
A mismatch never suppresses an alert; it adds a "check carefully" note.
"""
from __future__ import annotations

import cv2
import numpy as np

HAIR_CHOICES = ("black", "brown", "blonde", "red", "grey", "white", "bald", "other")
EYE_CHOICES = ("brown", "blue", "green", "hazel", "grey", "other")
HEIGHT_RANGE = (50, 250)  # cm, sanity bounds for the form

# Colours that are easy to confuse under indoor light count as compatible, so we only flag clear contradictions.
_COMPATIBLE = {frozenset(p) for p in (
    ("black", "brown"), ("brown", "blonde"), ("brown", "red"), ("blonde", "red"),
    ("grey", "white"), ("black", "grey"), ("blonde", "white"), ("blonde", "grey"),
)}


def clean_attrs(height_cm: str | int | None, hair: str | None, eyes: str | None) -> dict:
    """Validate form input. Empty values are dropped. Raises ValueError with a readable message."""
    out: dict = {}
    if height_cm not in (None, ""):
        try:
            h = int(str(height_cm).strip())
        except ValueError:
            raise ValueError("height must be a whole number of centimetres")
        if not HEIGHT_RANGE[0] <= h <= HEIGHT_RANGE[1]:
            raise ValueError(f"height must be between {HEIGHT_RANGE[0]} and {HEIGHT_RANGE[1]} cm")
        out["height_cm"] = h
    for key, val, choices in (("hair", hair, HAIR_CHOICES), ("eyes", eyes, EYE_CHOICES)):
        val = (val or "").strip().lower()
        if val:
            if val not in choices:
                raise ValueError(f"{key} must be one of: {', '.join(choices)}")
            out[key] = val
    return out


def estimate_hair(frame: np.ndarray, bbox: tuple[int, int, int, int]) -> str | None:
    """Rough hair colour from the band around the top of the face box. None when it cannot be judged."""
    x1, y1, x2, y2 = bbox
    w, h = x2 - x1, y2 - y1
    if w < 24 or h < 24:
        return None
    fh, fw = frame.shape[:2]
    top, bot = max(int(y1 - 0.35 * h), 0), min(int(y1 + 0.12 * h), fh)
    left, right = max(int(x1 + 0.12 * w), 0), min(int(x2 - 0.12 * w), fw)
    if bot - top < 4 or right - left < 4:
        return None
    band = frame[top:bot, left:right]
    # skin reference from the middle of the face, then drop band pixels that look like skin
    cheek = frame[int(y1 + 0.45 * h):int(y1 + 0.75 * h), int(x1 + 0.25 * w):int(x2 - 0.25 * w)]
    if cheek.size == 0:
        return None
    lab_band = cv2.cvtColor(band, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    skin = np.median(cv2.cvtColor(cheek, cv2.COLOR_BGR2LAB).reshape(-1, 3), axis=0)
    not_skin = np.linalg.norm(lab_band - skin, axis=1) > 22
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float32)[not_skin]
    if len(hsv) < 30:
        return None
    hsv = hsv[hsv[:, 2] <= np.percentile(hsv[:, 2], 40)]  # hair is usually darker than the wall behind it
    hue, sat, val = np.median(hsv, axis=0)
    hue, sat, val = hue * 2.0, sat / 255.0, val / 255.0     # OpenCV hue 0-179 -> degrees, S/V -> 0-1
    if val < 0.22:
        return "black"
    if sat < 0.25:
        return "black" if val < 0.35 else ("grey" if val < 0.75 else "white")
    if hue < 20 or hue >= 340:
        return "red" if sat > 0.6 and val > 0.5 else "brown"  # copper/auburn is bright; dark reddish hair reads as brown
    if hue < 50:
        return "blonde" if val > 0.60 else "brown"
    return "brown"


def compare_hair(card: str | None, seen: str | None) -> str:
    """'match', 'differs' or 'unknown'."""
    if not card or card in ("bald", "other") or not seen:
        return "unknown"
    if card == seen or frozenset((card, seen)) in _COMPATIBLE:
        return "match"
    return "differs"


def check_against_card(attrs: dict, frame: np.ndarray, bbox: tuple[int, int, int, int]) -> dict:
    """What we can and cannot confirm about this sighting from the ID card. {} when the card has no attributes."""
    if not attrs:
        return {}
    out: dict = {}
    if attrs.get("hair"):
        seen = estimate_hair(frame, bbox)
        out["hair"] = {"card": attrs["hair"], "seen": seen, "status": compare_hair(attrs["hair"], seen)}
    if attrs.get("height_cm"):
        out["height"] = {"card": attrs["height_cm"], "status": "not_measured"}
    if attrs.get("eyes"):
        out["eyes"] = {"card": attrs["eyes"], "status": "not_measured"}
    out["flag"] = "differs" if any(v.get("status") == "differs" for v in out.values() if isinstance(v, dict)) else "ok"
    return out
