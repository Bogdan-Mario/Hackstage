"""Per-camera processing: detect -> track -> match against watchlist -> debounce -> alert.

Privacy: embeddings of non-matching faces are never stored; only a confirmed-candidate alert keeps
a cropped snapshot. A human operator confirms or dismisses every alert.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from typing import Callable

import cv2
import numpy as np

from app.attributes import check_against_card
from app.config import CONFIG, Config
from app.engine import Face
from app.matcher import Category, Confidence, Match, Watchlist


@dataclass
class Alert:
    id: str
    ts: float
    camera: str
    match: Match
    bbox: tuple[int, int, int, int]
    snapshot_jpg: bytes
    frame_time: float = 0.0  # position in the video, seconds (for offline scoring)
    attr_check: dict = field(default_factory=dict)  # sighting vs ID-card hair/height/eyes, shown to the reviewer


@dataclass
class Track:
    id: int
    bbox: tuple[int, int, int, int]
    last_seen: int
    votes: list[Match] = field(default_factory=list)
    alerted: bool = False


@dataclass(frozen=True)
class Detection:
    """What the UI draws for each face in the frame."""
    bbox: tuple[int, int, int, int]
    track_id: int
    match: Match | None


def iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


class CameraPipeline:
    HIGH_VOTES = 2      # consistent strong matches needed before alerting
    LOW_VOTES = 4       # weak matches need more evidence
    MAX_AGE = 25        # frames a track survives without a detection
    COOLDOWN_S = 30.0   # don't re-alert the same person on the same camera

    def __init__(self, camera: str, watchlist: Watchlist,
                 on_alert: Callable[[Alert], None] | None = None, config: Config = CONFIG):
        self.camera, self.watchlist, self.on_alert, self.config = camera, watchlist, on_alert, config
        self._tracks: dict[int, Track] = {}
        self._ids = itertools.count(1)
        self._alert_ids = itertools.count(1)
        self._run = format(int(time.time()) % 36 ** 4, "x")   # keeps ids unique across restarts on the same database
        self._frame_no = 0
        self._last_alert: dict[str, float] = {}

    def _assign(self, faces: list[Face]) -> list[tuple[Face, Track]]:
        pairs, used = [], set()
        scored = sorted(
            ((iou(f.bbox, t.bbox), i, t.id) for i, f in enumerate(faces) for t in self._tracks.values()),
            reverse=True)
        taken = set()
        for s, i, tid in scored:
            if s < 0.2 or i in used or tid in taken:
                continue
            used.add(i); taken.add(tid)
            t = self._tracks[tid]
            t.bbox, t.last_seen = faces[i].bbox, self._frame_no
            pairs.append((faces[i], t))
        for i, f in enumerate(faces):
            if i not in used:
                t = Track(next(self._ids), f.bbox, self._frame_no)
                self._tracks[t.id] = t
                pairs.append((f, t))
        for tid in [k for k, t in self._tracks.items() if self._frame_no - t.last_seen > self.MAX_AGE]:
            del self._tracks[tid]
        return pairs

    def process(self, frame: np.ndarray, faces: list[Face], frame_time: float = 0.0) -> list[Detection]:
        """Feed one frame (and the faces the engine found in it). Returns drawable detections."""
        self._frame_no += 1
        dets: list[Detection] = []
        for face, track in self._assign(faces):
            m = self.watchlist.match(face.embedding)
            if m:
                track.votes.append(m)
                track.votes = track.votes[-8:]
            dets.append(Detection(face.bbox, track.id, m))
            if m and not track.alerted:
                self._maybe_alert(frame, face, track, frame_time)
        return dets

    def _maybe_alert(self, frame, face: Face, track: Track, frame_time: float) -> None:
        by_person: dict[str, list[Match]] = {}
        for v in track.votes:
            by_person.setdefault(v.person_id, []).append(v)
        pid, votes = max(by_person.items(), key=lambda kv: len(kv[1]))
        strong = [v for v in votes if v.confidence is Confidence.HIGH]
        if len(strong) < self.HIGH_VOTES and len(votes) < self.LOW_VOTES:
            return
        now = time.time()
        if now - self._last_alert.get(pid, 0.0) < self.COOLDOWN_S:
            track.alerted = True
            return
        best = max(votes, key=lambda v: v.score)
        conf = Confidence.HIGH if len(strong) >= self.HIGH_VOTES else Confidence.LOW
        best = Match(best.person_id, best.name, best.category, best.case_id, best.score, conf)
        x1, y1, x2, y2 = face.bbox
        pad = int(0.25 * (x2 - x1))
        h, w = frame.shape[:2]
        crop = frame[max(y1 - pad, 0):min(y2 + pad, h), max(x1 - pad, 0):min(x2 + pad, w)]
        ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
        track.alerted = True
        self._last_alert[pid] = now
        person = self.watchlist.get(pid)
        alert = Alert(f"{self.camera}-{self._run}-{next(self._alert_ids)}", now, self.camera, best,
                      face.bbox, buf.tobytes() if ok else b"", frame_time,
                      check_against_card(person.attrs, frame, face.bbox) if person else {})
        if self.on_alert:
            self.on_alert(alert)
