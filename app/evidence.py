"""Evidence recorder: keeps a short rolling buffer per camera and, when a watcher raises a dangerous event, saves a
clip (some seconds before, some after) together with a manifest that makes later tampering visible.

The manifest holds the SHA-256 of the video file plus when, where and why it was recorded. If HS_EVIDENCE_KEY is set
the manifest is also signed with HMAC-SHA256, so editing the video AND rewriting its manifest is detected too.
Evidence is NOT deleted by the 24 h retention janitor: it stays until a person removes it.
Frames are stored as JPEG in memory to keep the rolling buffer small (about 5 MB per camera for 10 s).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

MANIFEST_VERSION = 1


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="milliseconds")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical(manifest: dict) -> bytes:
    body = {k: v for k, v in manifest.items() if k != "hmac_sha256"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def sign(manifest: dict, key: str | None) -> dict:
    if key:
        manifest["hmac_sha256"] = hmac.new(key.encode(), _canonical(manifest), hashlib.sha256).hexdigest()
    return manifest


def verify(manifest_path: str | Path, key: str | None = None) -> dict:
    """Recompute the hash of the video and (if the manifest is signed) its signature."""
    mp = Path(manifest_path)
    try:
        m = json.loads(mp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "file_ok": False, "signature": "unreadable manifest", "detail": "manifest missing or damaged"}
    video = mp.parent / m.get("file", "")
    if not video.is_file():
        return {"ok": False, "file_ok": False, "signature": "n/a", "detail": "video file is missing"}
    file_ok = hmac.compare_digest(sha256_file(video), m.get("sha256", ""))
    if "hmac_sha256" in m:
        if not key:
            sig = "signed, but no key is configured here to check it"
        else:
            good = hmac.new(key.encode(), _canonical(m), hashlib.sha256).hexdigest()
            sig = "valid" if hmac.compare_digest(good, m["hmac_sha256"]) else "INVALID"
    else:
        sig = "not signed"
    ok = file_ok and sig in ("valid", "not signed")
    detail = "unchanged since it was recorded" if ok else ("video differs from the recorded hash" if not file_ok else "manifest was altered")
    return {"ok": ok, "file_ok": file_ok, "signature": sig, "detail": detail, "sha256": m.get("sha256")}


class _Session:
    def __init__(self, evidence_id: str, trigger_ts: float, end_ts: float, frames: list, reason: str, event_id: str):
        self.id, self.trigger_ts, self.end_ts, self.reason = evidence_id, trigger_ts, end_ts, reason
        self.events = [event_id]
        self.frames = frames          # list of (ts, jpeg bytes)


class EvidenceRecorder:
    """One per camera. `push` every frame; `trigger` when something dangerous is seen."""

    def __init__(self, camera_id: str, out_dir: str | Path, before_s: float = 10, after_s: float = 20, max_width: int = 960,
                 jpeg_quality: int = 80, burn_in: bool = True, key: str | None = None, on_saved=None):
        self.camera_id, self.dir = camera_id, Path(out_dir)
        self.before_s, self.after_s, self.max_width = before_s, after_s, max_width
        self.q, self.burn_in, self.key, self.on_saved = jpeg_quality, burn_in, key, on_saved
        self._buf: deque = deque()
        self._session: _Session | None = None
        self._lock = threading.Lock()
        self._n = 0
        self.saved: list[str] = []

    # ---- frames in ----
    def _encode(self, frame, ts: float) -> bytes:
        h, w = frame.shape[:2]
        if w > self.max_width:
            frame = cv2.resize(frame, (self.max_width, int(h * self.max_width / w)), interpolation=cv2.INTER_AREA)
        else:
            frame = frame.copy()
        if self.burn_in:
            label = f"{self.camera_id}  {_iso(ts)[:23]}Z"
            cv2.rectangle(frame, (0, 0), (min(frame.shape[1], 12 + 9 * len(label)), 22), (0, 0, 0), -1)
            cv2.putText(frame, label, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.q])
        return buf.tobytes() if ok else b""

    def push(self, frame, ts: float | None = None) -> None:
        ts = time.time() if ts is None else ts
        jpg = self._encode(frame, ts)
        if not jpg:
            return
        finish = None
        with self._lock:
            self._buf.append((ts, jpg))
            while self._buf and ts - self._buf[0][0] > self.before_s:
                self._buf.popleft()
            s = self._session
            if s:
                s.frames.append((ts, jpg))
                if ts >= s.end_ts:
                    finish, self._session = s, None
        if finish:
            threading.Thread(target=self._write, args=(finish,), daemon=True, name=f"evidence-{finish.id}").start()

    # ---- trigger ----
    def trigger(self, event_id: str, reason: str, now: float | None = None) -> str:
        """Start (or extend) a recording. Returns the evidence id the clip will be saved under."""
        now = time.time() if now is None else now
        with self._lock:
            if self._session:                       # same incident still going: keep recording, remember the event
                self._session.end_ts = max(self._session.end_ts, now + self.after_s)
                self._session.events.append(event_id)
                return self._session.id
            self._n += 1
            eid = f"ev-{self.camera_id}-{datetime.fromtimestamp(now, timezone.utc):%Y%m%dT%H%M%S}-{self._n:03d}"
            self._session = _Session(eid, now, now + self.after_s, list(self._buf), reason, event_id)
            return eid

    def flush(self) -> None:
        """Save whatever is being recorded right now (used when a camera is removed or the app stops)."""
        with self._lock:
            s, self._session = self._session, None
        if s:
            self._write(s)

    # ---- writing ----
    def _write(self, s: _Session) -> None:
        if not s.frames:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        first = cv2.imdecode(np.frombuffer(s.frames[0][1], np.uint8), cv2.IMREAD_COLOR)
        h, w = first.shape[:2]
        span = max(s.frames[-1][0] - s.frames[0][0], 0.001)
        fps = max(1.0, min(30.0, (len(s.frames) - 1) / span)) if len(s.frames) > 1 else 5.0
        path = self.dir / f"{s.id}.mp4"
        codec = None
        for code in ("avc1", "mp4v"):               # H.264 plays in browsers; mp4v is the fallback many OpenCV builds have
            vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*code), fps, (w, h))
            if vw.isOpened():
                codec = code
                break
            vw.release()
        if codec is None:
            return
        for _, jpg in s.frames:
            img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
            if img is not None and img.shape[:2] == (h, w):
                vw.write(img)
        vw.release()
        manifest = sign({
            "version": MANIFEST_VERSION, "evidence_id": s.id, "camera_id": self.camera_id, "event_ids": s.events,
            "reason": s.reason, "trigger_utc": _iso(s.trigger_ts), "started_utc": _iso(s.frames[0][0]),
            "ended_utc": _iso(s.frames[-1][0]), "frames": len(s.frames), "fps": round(fps, 2), "width": w, "height": h,
            "codec": codec, "file": path.name, "sha256": sha256_file(path), "bytes": path.stat().st_size,
            "created_utc": _iso(time.time()), "people_blurred": False,
        }, self.key)
        (self.dir / f"{s.id}.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        self.saved.append(s.id)
        if self.on_saved:
            self.on_saved(manifest)


def list_manifests(out_dir: str | Path) -> list[dict]:
    d = Path(out_dir)
    if not d.is_dir():
        return []
    rows = []
    for p in d.glob("*.json"):
        try:
            rows.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(rows, key=lambda m: m.get("trigger_utc", ""), reverse=True)
