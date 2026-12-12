"""Search recorded footage for a person: scan a video, return a timeline of sightings.

Used for "find this lost person": results are *candidates* for a human to review. Nothing is persisted;
jobs and thumbnails live in memory only and are dropped when the server restarts.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

import cv2
import numpy as np

from app.engine import FaceEngine

MERGE_GAP_S = 3.0  # hits closer than this belong to the same sighting


@dataclass
class Sighting:
    start: float
    end: float
    best_score: float
    best_time: float
    thumb_jpg: bytes = field(repr=False, default=b"")


def _thumb(frame: np.ndarray, bbox) -> bytes:
    x1, y1, x2, y2 = bbox
    pad = int(0.3 * (x2 - x1))
    h, w = frame.shape[:2]
    crop = frame[max(y1 - pad, 0):min(y2 + pad, h), max(x1 - pad, 0):min(x2 + pad, w)]
    ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else b""


def search_video(engine: FaceEngine, lock: threading.Lock, query: list[np.ndarray], path: str,
                 threshold: float = 0.45, sample_s: float = 0.4, start_s: float = 0.0,
                 end_s: float | None = None, progress: Callable[[float], None] | None = None,
                 cancel: threading.Event | None = None) -> list[Sighting]:
    """Sample a frame every `sample_s` seconds, compare every face to the query embeddings."""
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise ValueError("cannot open video")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    last_frame = min(total, int(end_s * fps)) if end_s else total
    step = max(1, round(sample_s * fps))
    Q = np.stack(query).astype(np.float32)
    sightings: list[Sighting] = []
    i = int(start_s * fps)
    if i:
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
    try:
        while i < last_frame and not (cancel and cancel.is_set()):
            if not cap.grab():
                break
            if (i - int(start_s * fps)) % step == 0:
                ok, frame = cap.retrieve()
                if ok:
                    with lock:
                        faces = engine.analyze(frame)
                    best, best_face = 0.0, None
                    for f in faces:
                        s = float((Q @ f.embedding).max())
                        if s > best:
                            best, best_face = s, f
                    if best_face is not None and best >= threshold:
                        t = i / fps
                        cur = sightings[-1] if sightings else None
                        if cur and t - cur.end <= MERGE_GAP_S:
                            cur.end = t
                            if best > cur.best_score:
                                cur.best_score, cur.best_time = best, t
                                cur.thumb_jpg = _thumb(frame, best_face.bbox)
                        else:
                            sightings.append(Sighting(t, t, best, t, _thumb(frame, best_face.bbox)))
                    if progress and total:
                        progress(min(i / last_frame, 1.0))
            i += 1
    finally:
        cap.release()
    return sightings


@dataclass
class SearchJob:
    id: str
    video: str
    status: str = "running"  # running | done | error | cancelled
    progress: float = 0.0
    error: str = ""
    sightings: list[Sighting] = field(default_factory=list)
    started: float = field(default_factory=time.time)
    cancel: threading.Event = field(default_factory=threading.Event)

    def public(self) -> dict:
        ranked = sorted(self.sightings, key=lambda s: s.start)
        return {
            "id": self.id, "video": self.video, "status": self.status, "error": self.error,
            "progress": round(self.progress, 3),
            "last_seen": max((s.end for s in self.sightings), default=None),
            "sightings": [{"index": i, "start": round(s.start, 1), "end": round(s.end, 1),
                           "best_score": round(s.best_score, 3), "best_time": round(s.best_time, 1)}
                          for i, s in enumerate(ranked)],
        }


class SearchManager:
    MAX_JOBS = 20

    def __init__(self, engine: FaceEngine, lock: threading.Lock):
        self.engine, self.lock = engine, lock
        self.jobs: dict[str, SearchJob] = {}

    def start(self, query: list[np.ndarray], video: str, threshold: float,
              start_s: float = 0.0, end_s: float | None = None) -> SearchJob:
        job = SearchJob(uuid.uuid4().hex[:8], video)
        for old in sorted(self.jobs.values(), key=lambda j: j.started)[:-self.MAX_JOBS + 1]:
            old.cancel.set()
            self.jobs.pop(old.id, None)
        self.jobs[job.id] = job

        def run():
            try:
                res = search_video(self.engine, self.lock, query, video, threshold, start_s=start_s,
                                   end_s=end_s, progress=lambda p: setattr(job, "progress", p), cancel=job.cancel)
                job.sightings = res
                job.status = "cancelled" if job.cancel.is_set() else "done"
                job.progress = 1.0 if job.status == "done" else job.progress
            except Exception as e:  # surface to the UI instead of dying silently
                job.status, job.error = "error", str(e)

        threading.Thread(target=run, daemon=True, name=f"search-{job.id}").start()
        return job

    def thumb(self, job_id: str, index: int) -> bytes | None:
        job = self.jobs.get(job_id)
        if not job:
            return None
        ranked = sorted(job.sightings, key=lambda s: s.start)
        return ranked[index].thumb_jpg if 0 <= index < len(ranked) else None
