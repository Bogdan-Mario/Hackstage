"""Runtime hub: shared engine + watchlist, camera worker threads, alert fan-out."""
from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path

import cv2

from app.config import CONFIG, Config
from app.db import Database
from app.engine import FaceEngine
from app.matcher import Watchlist
from app.pipeline import Alert, CameraPipeline, Detection
from app.search import SearchManager


STREAM_MAX_W = 800


def draw(frame, dets: list[Detection]) -> None:
    for d in dets:
        if d.match is None:  # bystander: neutral box, no label, nothing stored
            cv2.rectangle(frame, d.bbox[:2], d.bbox[2:], (90, 160, 90), 1)
            continue
        col = (60, 60, 255) if d.match.category.value == "suspect" else (0, 165, 255)
        cv2.rectangle(frame, d.bbox[:2], d.bbox[2:], col, 3)
        cv2.putText(frame, f"{d.match.name} {d.match.score:.2f}", (d.bbox[0], max(d.bbox[1] - 8, 14)),
                    cv2.FONT_HERSHEY_SIMPLEX, .7, col, 2)


class CameraWorker(threading.Thread):
    def __init__(self, cam_id: str, source: str, hub: "Hub", stride: int = 3):
        super().__init__(daemon=True, name=f"cam-{cam_id}")
        self.cam_id, self.source, self.hub, self.stride = cam_id, source, hub, stride
        self.stop_event = threading.Event()
        self.pipeline = CameraPipeline(cam_id, hub.watchlist, hub.on_alert, hub.config)
        self._jpg: bytes = b""
        self._seq = 0
        self.fps = 0.0
        self.status = "starting"
        self.last_frame_ts = 0.0   # wall clock of the last decoded frame (health panel, offline detection)
        self.reconnects = 0        # how many times a dropped live stream was re-opened
        self.latency_ms = 0.0      # time spent analysing the last analysed frame
        self._raw: tuple = (None, 0)   # latest undrawn frame and a counter, for the fall watcher
        # HS_FACE_CAMS="gate-1,door-crowd": only these cameras run face matching (empty = all). Cameras that exist for
        # falls, bags, tampering or panic have no use for it, and face analysis is the heaviest thing the app does.
        face_cams = [c for c in os.environ.get("HS_FACE_CAMS", "").split(",") if c]
        self.faces_on = not face_cams or cam_id in face_cams

    def raw_frame(self):
        return self._raw

    def latest(self) -> tuple[int, bytes]:
        return self._seq, self._jpg

    def _open(self):
        src = int(self.source) if self.source.isdigit() else self.source
        return cv2.VideoCapture(src), isinstance(src, str) and Path(src).is_file()

    def run(self) -> None:
        cap, is_file = self._open()
        if not cap.isOpened():
            self.status = "error: cannot open source"
            return
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        i, dets, t_fps, n = 0, [], time.time(), 0
        self.status = "running"
        while not self.stop_event.is_set():
            t0 = time.time()
            ok, frame = cap.read()
            if not ok:
                if is_file:  # loop demo files
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                # a live stream dropped: keep trying (and count it for the health panel) instead of giving up
                self.status = "reconnecting"
                cap.release()
                while not self.stop_event.wait(2.0):
                    cap, _ = self._open()
                    if cap.isOpened():
                        self.reconnects += 1
                        self.status = "running"
                        break
                if self.stop_event.is_set():
                    break
                continue
            self.last_frame_ts = time.time()
            self._raw = (frame.copy() if self.cam_id in self.hub.fall_workers or self.cam_id in self.hub.density_workers or self.cam_id in self.hub.bag_workers or self.cam_id in self.hub.guard_workers else None, self._raw[1] + 1)
            if self.faces_on and i % self.stride == 0 and self.hub.engine_lock.acquire(blocking=False):
                # Never wait for the shared face engine: if another camera is using it, skip this frame so the video
                # keeps moving (the face check simply runs a little less often on a busy machine).
                t_a = time.time()
                try:
                    faces = self.hub.engine.analyze(frame)
                finally:
                    self.hub.engine_lock.release()
                self.hub.faces_checked += len(faces)
                dets = self.pipeline.process(frame, faces, i / src_fps)
                self.latency_ms = (time.time() - t_a) * 1000
            draw(frame, dets)
            fh, fw = frame.shape[:2]
            if fw > STREAM_MAX_W:  # keep the browser stream light; detection ran on the full frame
                frame = cv2.resize(frame, (STREAM_MAX_W, int(fh * STREAM_MAX_W / fw)), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 60])
            if ok:
                self._jpg, self._seq = buf.tobytes(), self._seq + 1
            i += 1
            n += 1
            if time.time() - t_fps >= 2:
                self.fps, n, t_fps = n / (time.time() - t_fps), 0, time.time()
            if is_file:  # pace files at real time
                time.sleep(max(0.0, 1 / src_fps - (time.time() - t0)))
        cap.release()


class Hub:
    def __init__(self, config: Config = CONFIG, engine: FaceEngine | None = None):
        self.config = config
        self.db = Database(config.db_path)
        self.engine = engine or FaceEngine(config)
        self.engine_lock = threading.Lock()
        self.watchlist = Watchlist(config)
        for p in self.db.load_persons():
            self.watchlist.add(p)
        self.search = SearchManager(self.engine, self.engine_lock)
        self.cameras: dict[str, CameraWorker] = {}
        self.falls_on = os.environ.get("HS_FALLS") == "1"   # opt-in fall watcher (needs the pose model)
        self.fall_workers: dict = {}
        self.density_workers: dict = {}
        self.bag_workers: dict = {}     # opt-in unattended-bag watchers (HS_BAGS=1)
        self.guard_workers: dict = {}   # opt-in evidence recording + fight / dangerous-object watchers (HS_EVIDENCE=1)
        self.evidence_dir = Path(os.environ.get("HS_EVIDENCE_DIR", "data/evidence"))
        self._objects = None
        self.density: dict = {}   # (camera, zone) -> latest reading
        self.attention: dict = {}  # camera -> heightened-watch state while a zone there is amber/red
        self._pose = None
        self.faces_checked = 0  # counter only: faces are compared in memory and then discarded
        self.started = time.time()
        self._listeners: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        Path(config.snapshot_dir).mkdir(parents=True, exist_ok=True)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._listeners.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._listeners.discard(q)

    def on_alert(self, a: Alert) -> None:  # runs on a camera thread
        snap = Path(self.config.snapshot_dir) / f"{a.id}.jpg"
        snap.write_bytes(a.snapshot_jpg)
        row = dict(id=a.id, ts=a.ts, camera=a.camera, person_id=a.match.person_id, name=a.match.name,
                   category=a.match.category.value, case_id=a.match.case_id, score=round(a.match.score, 3),
                   confidence=a.match.confidence.value, snapshot=str(snap), status="pending",
                   attr_check=a.attr_check or None)
        self.db.save_alert(row)
        self.db.audit("system", "alert", f"{a.id} {a.match.name} {a.match.score:.2f}")
        if self._loop:
            for q in list(self._listeners):
                self._loop.call_soon_threadsafe(self._offer, q, row)

    @staticmethod
    def _offer(q: asyncio.Queue, row: dict) -> None:
        try:
            q.put_nowait(row)
        except asyncio.QueueFull:
            pass

    def add_camera(self, cam_id: str, source: str, stride: int = 3) -> CameraWorker:
        if cam_id in self.cameras:
            raise ValueError(f"camera {cam_id!r} already exists")
        w = CameraWorker(cam_id, source, self, stride)
        self.cameras[cam_id] = w
        w.start()
        fall_cams = [c for c in os.environ.get("HS_FALL_CAMS", "").split(",") if c]   # empty = every camera
        if self.falls_on and (not fall_cams or cam_id in fall_cams):
            from app.analytics.pose import PoseBackend
            from app.analytics.worker import FallWorker
            self._pose = self._pose or PoseBackend()   # one model shared by all cameras
            fw = FallWorker(w, self, os.environ.get("HS_FALL_ZONE", "walkway"), self._pose)
            self.fall_workers[cam_id] = fw
            fw.start()
        if os.environ.get("HS_DENSITY") == "1":      # opt-in: needs the pose model; only cameras that have zones
            from app.analytics.zones import load_zones
            if cam_id in load_zones():
                from app.analytics.pose import PoseBackend
                from app.analytics.worker import DensityWorker
                self._pose = self._pose or PoseBackend()
                dw = DensityWorker(w, self, self._pose)
                self.density_workers[cam_id] = dw
                dw.start()
        bag_cams = [c for c in os.environ.get("HS_BAG_CAMS", "").split(",") if c]    # empty = every camera
        watchers = []
        if os.environ.get("HS_BAGS") == "1" and (not bag_cams or cam_id in bag_cams):
            from app.analytics.bags import BagWatch
            from app.analytics.config import load_config as _lc
            override = os.environ.get("HS_BAG_UNATTENDED_S")      # a shorter time is for short demo clips only
            watchers.append(BagWatch(_lc(), cam_id, float(override) if override else None))
        if os.environ.get("HS_INTRUSION") == "1":                  # only cameras that have areas in restricted.yaml
            from app.analytics.config import load_config as _lc
            from app.analytics.intrusion import IntrusionWatch
            from app.analytics.zones import load_restricted
            areas = load_restricted().get(cam_id)
            if areas:
                watchers.append(IntrusionWatch(_lc(), cam_id, areas))
        tamper_cams = [c for c in os.environ.get("HS_TAMPER_CAMS", "").split(",") if c]
        if os.environ.get("HS_TAMPER") == "1" and (not tamper_cams or cam_id in tamper_cams):
            from app.analytics.config import load_config as _lc
            from app.analytics.tamper import TamperWatch
            watchers.append(TamperWatch(_lc(), cam_id))
        if os.environ.get("HS_TAILGATE") == "1":                   # only cameras that have doors in doors.yaml
            from app.analytics.config import load_config as _lc
            from app.analytics.tailgate import TailgateWatch
            from app.analytics.zones import load_doors
            for door in load_doors().get(cam_id, []):
                watchers.append(TailgateWatch(_lc(), cam_id, door))
        panic_cams = [c for c in os.environ.get("HS_PANIC_CAMS", "").split(",") if c]
        if os.environ.get("HS_PANIC") == "1" and (not panic_cams or cam_id in panic_cams):
            from app.analytics.config import load_config as _lc
            from app.analytics.panic import PanicWatch
            watchers.append(PanicWatch(_lc(), cam_id))
        if watchers:
            from app.analytics.objects import ObjectBackend
            from app.analytics.worker import SceneWorker
            self._objects = self._objects or (ObjectBackend() if any(w.needs_detection for w in watchers) else None)   # one detector for all cameras
            bw = SceneWorker(w, self, self._objects, watchers)
            self.bag_workers[cam_id] = bw
            bw.start()
        guard_cams = [c for c in os.environ.get("HS_EVIDENCE_CAMS", "").split(",") if c]    # empty = every camera
        if os.environ.get("HS_EVIDENCE") == "1" and (not guard_cams or cam_id in guard_cams):
            from app.analytics.config import load_config as _lc
            from app.analytics.objects import ObjectBackend
            from app.analytics.pose import PoseBackend
            from app.analytics.threat import ViolenceWatch, WeaponWatch
            from app.analytics.worker import GuardWorker
            from app.evidence import EvidenceRecorder
            cfg = _lc()
            ecfg = cfg["evidence"]
            fights = os.environ.get("HS_VIOLENCE", "1") == "1"
            blades = os.environ.get("HS_WEAPON", "1") == "1"
            self._pose = self._pose or (PoseBackend() if fights else None)
            self._objects = self._objects or (ObjectBackend() if blades else None)
            rec = EvidenceRecorder(
                cam_id, self.evidence_dir, ecfg["before_s"], ecfg["after_s"], ecfg["max_width"], burn_in=ecfg["burn_in"],
                key=os.environ.get("HS_EVIDENCE_KEY") or None,
                on_saved=lambda m: self.db.audit("system", "evidence_saved", f"{m['evidence_id']} sha256={m['sha256']}"))
            gw = GuardWorker(w, self, rec, self._pose, self._objects,
                             ViolenceWatch(cfg, cam_id) if fights else None, WeaponWatch(cfg, cam_id) if blades else None)
            self.guard_workers[cam_id] = gw
            gw.start()
        return w

    def remove_camera(self, cam_id: str) -> bool:
        w = self.cameras.pop(cam_id, None)
        fw = self.fall_workers.pop(cam_id, None)
        if fw:
            fw.stop_event.set()
        gw = self.guard_workers.pop(cam_id, None)
        if gw:
            gw.stop_event.set()
        bw = self.bag_workers.pop(cam_id, None)
        if bw:
            bw.stop_event.set()
        dw = self.density_workers.pop(cam_id, None)
        if dw:
            dw.stop_event.set()
            self.density = {k: v for k, v in self.density.items() if k[0] != cam_id}
            self.attention.pop(cam_id, None)
        if w:
            w.stop_event.set()
        return w is not None

    def purge_expired(self) -> int:
        cutoff = time.time() - self.config.snapshot_retention_hours * 3600
        paths = self.db.purge_alerts_older_than(cutoff)
        for p in paths:
            Path(p).unlink(missing_ok=True)
        if paths:
            self.db.audit("system", "retention_purge", f"{len(paths)} alerts")
        return len(paths)

    def shutdown(self) -> None:
        for w in self.cameras.values():
            w.stop_event.set()
