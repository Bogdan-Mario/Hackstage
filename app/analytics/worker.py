"""Background fall watcher for one camera (proof of concept).

Takes the camera's latest raw frame a few times a second, finds body poses, runs the fall state machine and stores
events in the operator queue. Starts only when HS_FALLS=1. Body pose only: no faces, no identities.
Face blur in snapshots: the head region (from the nose/eye/ear keypoints) is blurred before the file is written.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from app.analytics import events as ev_mod
from app.analytics.config import load_config, zone_rule
from app.analytics.crowd import CrowdMonitor
from app.analytics.bags import BagWatch
from app.analytics.fall import FallDetector
from app.analytics.objects import BAG_CLASSES, PERSON, ObjectBackend
from app.analytics.threat import THREAT_CLASSES
from app.analytics.pose import IouTracker, PoseBackend
from app.analytics.zones import build_counters

HEAD_KP = (0, 1, 2, 3, 4)


def blur_heads(frame, observations) -> np.ndarray:
    out = frame.copy()
    for o in observations:
        pts = o.kp[list(HEAD_KP)]
        pts = pts[pts[:, 2] > 0.3][:, :2]
        if len(pts) == 0:
            continue
        c = pts.mean(axis=0)
        r = int(max(18, 1.6 * float(np.ptp(pts, axis=0).max()), 0.13 * o.bbox[3]))
        x0, y0 = max(int(c[0]) - r, 0), max(int(c[1]) - r, 0)
        x1, y1 = min(int(c[0]) + r, out.shape[1]), min(int(c[1]) + r, out.shape[0])
        if x1 > x0 and y1 > y0:
            out[y0:y1, x0:x1] = cv2.GaussianBlur(out[y0:y1, x0:x1], (0, 0), max(6, r // 2))
    return out


class FallWorker(threading.Thread):
    def __init__(self, camera, hub, zone_type: str = "walkway", backend: PoseBackend | None = None):
        super().__init__(daemon=True, name=f"fall-{camera.cam_id}")
        self.camera, self.hub, self.zone_type = camera, hub, zone_type
        self.cfg = load_config()
        self.rule = zone_rule(self.cfg, zone_type)
        self.backend = backend or PoseBackend()
        self.detector = FallDetector(self.cfg, camera.cam_id)
        self.tracker = IouTracker()
        self.stop_event = threading.Event()

    def run(self) -> None:
        period = 1.0 / self.cfg["analysis_fps"]
        t0 = time.time()
        last_seq = -1
        while not self.stop_event.wait(period):
            frame, seq = self.camera.raw_frame()
            if frame is None or seq == last_seq:
                continue
            last_seq = seq
            t = time.time() - t0
            obs = self.backend.detect(frame, t, self.tracker)
            for ev in self.detector.update(t, obs, lambda o: (self.camera.cam_id, self.zone_type, self.rule)):
                self._store(ev, frame, obs)

    def _store(self, ev: dict, frame, obs) -> None:
        now = time.time()
        # the detector clock is relative to the worker start; the queue uses wall-clock time
        ev = {**ev, "ts_start": now - ev["duration_s"], "ts_alert": now}
        if ev["type"] != "cleared":
            d = Path(self.hub.config.snapshot_dir)
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{ev['event_id']}.jpg"
            cv2.imwrite(str(path), blur_heads(frame, obs), [cv2.IMWRITE_JPEG_QUALITY, 80])
            ev["snapshot"] = str(path)
        ev_mod.ingest(self.hub.db, self.cfg, ev)


def foot_point(o) -> tuple[float, float]:
    """Where a person stands: the mean of the visible ankles, else the bottom centre of the body box."""
    a = o.kp[[15, 16]]
    a = a[a[:, 2] > 0.3][:, :2]
    if len(a):
        return float(a[:, 0].mean()), float(a[:, 1].mean())
    return o.bbox[0] + o.bbox[2] / 2, o.bbox[1] + o.bbox[3]


class DensityWorker(threading.Thread):
    """Counts people standing inside each configured zone of one camera and keeps the latest reading per zone."""

    def __init__(self, camera, hub, backend: PoseBackend):
        super().__init__(daemon=True, name=f"density-{camera.cam_id}")
        self.camera, self.hub, self.backend = camera, hub, backend
        self.cfg = load_config()
        self.tracker = IouTracker()
        self.counters = None
        self.monitor = CrowdMonitor(camera.cam_id, self.cfg["crowd"])
        self.stop_event = threading.Event()

    def run(self) -> None:
        t0, last_seq = time.time(), -1
        while not self.stop_event.wait(self.cfg["density"]["update_s"]):
            frame, seq = self.camera.raw_frame()
            if frame is None or seq == last_seq:
                continue
            last_seq = seq
            if self.counters is None:
                h, w = frame.shape[:2]
                self.counters = build_counters(self.camera.cam_id, w, h, self.cfg["density"])
            t = time.time() - t0
            obs = self.backend.detect(frame, t, self.tracker)
            feet = [foot_point(o) for o in obs]
            for zc in self.counters:
                r = zc.update(t, feet)
                if r:
                    self.hub.density[(self.camera.cam_id, zc.name)] = {
                        **r, "camera": self.camera.cam_id, "assumed": zc.assumed, "people_seen": len(feet),
                        "zone_type": zc.ztype, "wall_ts": time.time()}
                    for ev in self.monitor.update(t, zc.name, zc.ztype, r):
                        self._store(ev, frame, obs, zc)
            att = self.monitor.attention(t)       # heightened watch: the security watchers on this camera look more often
            if att:
                self.hub.attention[self.camera.cam_id] = {**att, "wall_ts": time.time()}
            else:
                self.hub.attention.pop(self.camera.cam_id, None)

    def _store(self, ev: dict, frame, obs, zc) -> None:
        if ev["type"] != "cleared":
            d = Path(self.hub.config.snapshot_dir)
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{ev['event_id']}.jpg"
            img = blur_people(frame, obs)
            cv2.polylines(img, [np.int32(zc.polygon).reshape(-1, 1, 2)], True, (0, 0, 255), 2)
            cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 80])
            ev["snapshot"] = str(path)
        ev_mod.ingest(self.hub.db, self.cfg, ev)


def blur_people(frame, people) -> np.ndarray:
    """Blur the top quarter of every person box (head and shoulders) before a snapshot is written."""
    out = frame.copy()
    for p in people:
        x, y, w, h = (int(v) for v in p.bbox)
        y1 = y + max(int(h * 0.25), 8)
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, out.shape[1]), min(y1, out.shape[0])
        if x1 > x0 and y1 > y0:
            out[y0:y1, x0:x1] = cv2.GaussianBlur(out[y0:y1, x0:x1], (0, 0), 9)
    return out


class SceneWorker(threading.Thread):
    """One detection pass per frame feeding the object-based watchers of a camera (unattended bags, restricted areas).

    Boxes only: no faces, no identities. Snapshots have every person's head and shoulders blurred.
    """

    def __init__(self, camera, hub, backend: ObjectBackend, watchers: list):
        super().__init__(daemon=True, name=f"scene-{camera.cam_id}")
        self.camera, self.hub, self.backend, self.watchers = camera, hub, backend, watchers
        self.cfg = load_config()
        self.period = 1.0 / max(w.fps for w in watchers)
        self.t0 = time.time()                           # the watchers' clock starts here
        self.stop_event = threading.Event()

    def now(self) -> float:
        return time.time() - self.t0

    def run(self) -> None:
        last_seq = -1
        boost = self.cfg["crowd"]["watch_boost"]
        while not self.stop_event.wait(self.period / (boost if self.hub.attention.get(self.camera.cam_id) else 1.0)):
            frame, seq = self.camera.raw_frame()
            if frame is None or seq == last_seq:
                continue
            last_seq = seq
            dets = self.backend.detect(frame, {PERSON, *BAG_CLASSES}) if any(w.needs_detection for w in self.watchers) else []
            people = [d for d in dets if d.cls == PERSON]
            bags = [d for d in dets if d.cls in BAG_CLASSES]
            wh = (frame.shape[1], frame.shape[0])
            for w in self.watchers:
                for ev in w.update(self.now(), people, bags, wh, datetime.now(), frame):
                    self._store(ev, frame, people)

    def _store(self, ev: dict, frame, people) -> None:
        now = time.time()
        ev = {**ev, "ts_start": now - ev.get("duration_s", 0.0), "ts_alert": now}
        if ev["type"] != "cleared":
            d = Path(self.hub.config.snapshot_dir)
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{ev['event_id']}.jpg"
            img = blur_people(frame, people)
            if ev.get("bbox"):                          # panic and tamper are about the whole picture: no box
                x, y, w, h = ev["bbox"]
                cv2.rectangle(img, (x, y), (x + w, y + h), (0, 0, 255), 2)
            cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 80])
            ev["snapshot"] = str(path)
        ev_mod.ingest(self.hub.db, self.cfg, ev)


class GuardWorker(threading.Thread):
    """Records every frame of one camera into a rolling buffer and runs the violence and dangerous-object watchers.

    When a watcher raises an event, the operator queue gets the alert and the recorder saves a clip of the moments
    before and after it as evidence (see app/evidence.py). Boxes and body pose only: no faces, no identities.
    """

    def __init__(self, camera, hub, recorder, pose=None, objects=None, violence=None, weapon=None):
        super().__init__(daemon=True, name=f"guard-{camera.cam_id}")
        self._latest = None
        self.camera, self.hub, self.recorder = camera, hub, recorder
        self.pose, self.objects, self.violence, self.weapon = pose, objects, violence, weapon
        self.cfg = load_config()
        self.tracker = IouTracker()
        self.t0 = time.time()
        self.stop_event = threading.Event()

    def run(self) -> None:
        """Recording runs here at a steady rate; detection runs on its own thread so a slow model never drops frames."""
        e = self.cfg["evidence"]
        threading.Thread(target=self._analysis_loop, daemon=True, name=f"guard-ai-{self.camera.cam_id}").start()
        last_seq = -1
        while not self.stop_event.wait(1.0 / e["fps"]):
            frame, seq = self.camera.raw_frame()
            if frame is None or seq == last_seq:
                continue
            last_seq = seq
            self.recorder.push(frame)
            self._latest = (frame, seq)
        self.recorder.flush()

    def _analysis_loop(self) -> None:
        done = -1
        while not self.stop_event.wait(0.05):
            latest = self._latest
            if latest is None or latest[1] == done:
                continue
            frame, done = latest
            try:
                self._analyse(time.time() - self.t0, frame)
            except Exception as exc:          # a detector hiccup must never stop the recording
                print(f"guard {self.camera.cam_id}: {exc}", flush=True)

    def _analyse(self, t: float, frame) -> None:
        if self.violence:
            obs = self.pose.detect(frame, t, self.tracker)
            for ev in self.violence.update(t, obs):
                self._store(ev, frame, obs)
        if self.weapon:
            dets = self.objects.detect(frame, {PERSON, *THREAT_CLASSES})
            people = [d for d in dets if d.cls == PERSON]
            for ev in self.weapon.update(t, dets, people):
                self._store(ev, frame, people)

    def _store(self, ev: dict, frame, people) -> None:
        now = time.time()
        ev = {**ev, "ts_start": now - ev.get("duration_s", 0.0), "ts_alert": now}
        d = Path(self.hub.config.snapshot_dir)
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{ev['event_id']}.jpg"
        img = blur_people(frame, people)
        x, y, w, h = ev["bbox"]
        cv2.rectangle(img, (x, y), (x + w, y + h), (0, 0, 255), 2)
        cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        ev["snapshot"] = str(path)
        row = ev_mod.ingest(self.hub.db, self.cfg, ev)
        if row:
            eid = self.recorder.trigger(row["id"], ev_mod.META.get(ev["type"], (ev["type"],))[0], now)
            self.hub.db.audit("system", "evidence_started", f"{eid} for {row['id']} on {self.camera.cam_id}")
