"""Enrol watchlist persons from photos."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import cv2
import numpy as np

from app.engine import FaceEngine
from app.matcher import Category, Person, Watchlist


class EnrolError(ValueError):
    pass


def _single_face(engine: FaceEngine, img: np.ndarray):
    faces = engine.analyze(img)
    if not faces:
        # Tight crops (ID/LFW style) can fail detection: retry with context padding.
        img = cv2.copyMakeBorder(img, 80, 80, 80, 80, cv2.BORDER_REPLICATE)
        faces = engine.analyze(img)
    if not faces:
        raise EnrolError("no usable face found in photo (too small, blurry or none)")
    if len(faces) > 1:
        raise EnrolError(f"{len(faces)} faces found; reference photo must contain exactly one person")
    return faces[0], img


def embedding_from_image(engine: FaceEngine, img: np.ndarray) -> np.ndarray:
    return _single_face(engine, img)[0].embedding


def face_thumbnail(face, img: np.ndarray, size: int = 160) -> bytes:
    x1, y1, x2, y2 = face.bbox
    pad = int(0.25 * (x2 - x1))
    h, w = img.shape[:2]
    crop = img[max(y1 - pad, 0):min(y2 + pad, h), max(x1 - pad, 0):min(x2 + pad, w)]
    crop = cv2.resize(crop, (size, int(size * crop.shape[0] / max(crop.shape[1], 1))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else b""


def enrol(engine: FaceEngine, watchlist: Watchlist, name: str, category: Category,
          images: list[np.ndarray], case_id: str = "", person_id: str | None = None,
          attrs: dict | None = None) -> Person:
    found = [_single_face(engine, im) for im in images]
    embs = [f.embedding for f, _ in found]
    p = Person(person_id or uuid.uuid4().hex[:8], name, category, case_id, embs,
               thumb=face_thumbnail(*found[0]), attrs=dict(attrs or {}))
    watchlist.add(p)
    return p


def enrol_folder(engine: FaceEngine, watchlist: Watchlist, root: Path) -> list[Person]:
    """root/<category>/<Name>.jpg  or  root/<category>/<Name>/*.jpg (several photos per person).

    category = missing | suspect. More reference photos -> more robust matching.
    """
    out = []
    for cat_dir in sorted(p for p in Path(root).iterdir() if p.is_dir()):
        cat = Category(cat_dir.name)
        for entry in sorted(cat_dir.iterdir()):
            paths = sorted(entry.glob("*.jpg")) if entry.is_dir() else [entry]
            if not paths or (entry.is_file() and entry.suffix.lower() != ".jpg"):
                continue
            imgs = [cv2.imread(str(x)) for x in paths]
            card = entry / "attrs.json"  # optional ID-card fields: {"height_cm": 180, "hair": "black", "eyes": "brown"}
            attrs = json.loads(card.read_text(encoding="utf-8")) if entry.is_dir() and card.exists() else None
            out.append(enrol(engine, watchlist, entry.stem, cat, imgs, case_id=entry.stem, attrs=attrs))
    return out
