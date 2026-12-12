"""Runtime hub: shared engine + watchlist, camera worker threads, alert fan-out."""
from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path

# Network cameras: TCP (no smeared frames on a lossy Wi-Fi) and a 5 s timeout, so a dead RTSP source cannot hang a
# camera thread (and with it stop/remove) forever. Must be set before OpenCV opens the first stream.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|timeout;5000000")

import cv2  # noqa: E402

from app.config import CONFIG, Config
from app.db import Database
from app.engine import FaceEngine
from app.matcher import Watchlist
from app.pipeline import Alert, CameraPipeline, Detection
from app.search import SearchManager
from app.vision import MODES as VISION_MODES, enhance, tint_for_display


STREAM_MAX_W = 800
STREAM_FPS = float(os.environ.get("HS_STREAM_FPS", 15))   # frames per second sent to a browser tile
VIEWER_TIMEOUT_S = 3.0          # stop encoding JPEGs this long after the last browser asked for one
RETRY_S = 2.0                   # wait between attempts to (re)open a camera source
# OpenCV parallelises every resize/encode over all cores; with many camera and watcher threads doing that at once the
# pools fight each other. A couple of threads per call is plenty for 800 px frames.
cv2.setNumThreads(int(os.environ.get("HS_CV_THREADS", 2)))


def draw(frame, dets: list[Detection], scale: float = 1.0) -> None:
    for d in dets:
        x1, y1, x2, y2 = (int(v * scale) for v in d.bbox)
        if d.match is None:  # bystander: neutral box, no label, nothing stored
            cv2.rectangle(frame, (x1, y1), (x2, y2), (90, 160, 90), 1)
            continue
        col = (60, 60, 255) if d.match.category.value == "suspect" else (0, 165, 255)
        cv2.rectangle(frame, (x1, y1), (x2, y2), col, 3)
        cv2.putText(frame, f"{d.match.name} {d.match.score:.2f}", (x1, max(y1 - 8, 14)),
                    cv2.FONT_HERSHEY_SIMPLEX, .7, col, 2)


class CameraWorker(threading.Thread):
    """Reads one camera at its own pace. Heavy work never runs on this thread, so the video never stalls:

    * face matching runs on a companion thread (`_face_loop`) that always takes the newest frame;
    * the fall / density / scene watchers read `raw_frame()` from their own threads;
    * a JPEG for the browser is only encoded while someone is watching, at STREAM_FPS.
    """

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
        self._raw: tuple = (None, 0)   # latest frame (never drawn on) and a counter, for the watchers
        self._dets: list[Detection] = []   # latest face results, drawn on the stream
        self._face_slot: tuple | None = None   # (frame, video time) waiting for the face thread
        self._face_ready = threading.Event()
        self._want_until = 0.0     # a browser asked for frames until this time
        self._last_enc = 0.0
        self.face_thread: threading.Thread | None = None
        # HS_FACE_CAMS="gate-1,door-crowd": only these cameras run face matching (empty = all). Cameras that exist for
        # falls, bags, tampering or panic have no use for it, and face analysis is the heaviest thing the app does.
        face_cams = [c for c in os.environ.get("HS_FACE_CAMS", "").split(",") if c]
        self.faces_on = not face_cams or cam_id in face_cams
        # picture enhancement for dark or smoky scenes (app/vision.py); HS_NIGHT_CAMS / HS_SMOKE_CAMS set it at start
        self.vision = "off"
        for mode, var in (("night", "HS_NIGHT_CAMS"), ("smoke", "HS_SMOKE_CAMS")):
            if cam_id in os.environ.get(var, "").split(","):
                self.vision = mode

    def set_vision(self, mode: str) -> None:
        if mode not in VISION_MODES:
            raise ValueError(f"vision mode must be one of {', '.join(VISION_MODES)}")
        self.vision = mode

    def raw_frame(self):
        return self._raw

    def latest(self) -> tuple[int, bytes]:
        self._want_until = time.time() + VIEWER_TIMEOUT_S   # someone is watching: keep the JPEGs coming
        return self._seq, self._jpg

    def _open(self):
        src = int(self.source) if self.source.isdigit() else self.source
        return cv2.VideoCapture(src), isinstance(src, str) and Path(src).is_file()

    def _encode(self, frame) -> None:
        dets = self._dets
        fh, fw = frame.shape[:2]
        if fw > STREAM_MAX_W:  # keep the browser stream light; detection ran on the full frame
            scale = STREAM_MAX_W / fw
            img = cv2.resize(frame, (STREAM_MAX_W, int(fh * scale)), interpolation=cv2.INTER_AREA)
        else:
            scale, img = 1.0, frame
        mode = self.vision                      # picture filter for the viewer, applied after resizing (cheaper)
        img = tint_for_display(enhance(img, mode), mode)
        if img is frame and dets:
            img = frame.copy()                  # the raw frame is shared: never draw on it
        draw(img, dets, scale)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 60])
        if ok:
            self._jpg, self._seq = buf.tobytes(), self._seq + 1

    def _face_loop(self) -> None:
        while not self.stop_event.is_set():
            if not self._face_ready.wait(0.5):
                continue
            self._face_ready.clear()
            frame, t = self._face_slot
            frame = enhance(frame, self.vision)   # face matching sees the brightened or dehazed picture
            with self.hub.engine_lock:   # waiting here is fine: only this thread waits, the video keeps playing
                t_a = time.time()
                faces = self.hub.engine.analyze(frame)
                self.latency_ms = (time.time() - t_a) * 1000
            self.hub.count_faces(len(faces))
            self._dets = self.pipeline.process(frame, faces, t)

    def _set_status(self, status: str) -> None:
        """Status for the health panel; a camera going down or coming back is written to the audit log (handover report)."""
        if status != self.status:
            if not (self.status == "starting" and status == "running"):   # a normal start is not news
                self.hub.db.audit("system", "camera_status", f"{self.cam_id} {status}")
            self.status = status

    def _open_until_ready(self):
        """Open the source; if it is not there (yet), keep trying instead of giving up, like a dropped stream."""
        cap, is_file = self._open()
        while not cap.isOpened():
            cap.release()
            self._set_status("reconnecting")
            if self.stop_event.wait(RETRY_S):
                return None, is_file
            cap, is_file = self._open()
        return cap, is_file

    def run(self) -> None:
        cap, is_file = self._open_until_ready()
        if cap is None:
            return
        if self.faces_on:
            self.face_thread = threading.Thread(target=self._face_loop, daemon=True, name=f"face-{self.cam_id}")
            self.face_thread.start()
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        i, t_fps, n = 0, time.time(), 0
        empty_reads = 0   # reads in a row that gave no frame, even right after rewinding a file
        self._set_status("running")
        while not self.stop_event.is_set():
            t0 = time.time()
            ok, frame = cap.read()
            if not ok:
                empty_reads += 1
                if is_file and empty_reads < 3:  # loop demo files
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                # a live stream dropped, or a file gives no frames even from the start (empty, broken or replaced):
                # keep trying at a slow pace (and count it for the health panel) instead of giving up or spinning
                self._set_status("reconnecting" if not is_file else "error: video gives no frames")
                cap.release()
                cap = None
                while not self.stop_event.wait(RETRY_S):
                    cap, is_file = self._open()
                    if cap.isOpened():
                        self.reconnects += 1
                        empty_reads = 0
                        self._set_status("running")
                        break
                    cap.release()
                    cap = None
                if self.stop_event.is_set() or cap is None:
                    break
                continue
            empty_reads = 0
            self.last_frame_ts = t0
            # safety watchers get the original picture (a filter must not hide a covered lens from the tamper check);
            # cap.read() returns a fresh array, so sharing it needs no copy
            self._raw = (frame, self._raw[1] + 1)
            if self.faces_on and i % self.stride == 0:
                # hand the newest frame to the face thread; if it is still busy, this replaces the one it has not
                # started yet (the face check runs a little less often on a busy machine, the video does not slow down)
                self._face_slot = (frame, i / src_fps)
                self._face_ready.set()
            if t0 < self._want_until and t0 - self._last_enc >= 1 / STREAM_FPS:
                self._last_enc = t0
                self._encode(frame)
            i += 1
            n += 1
            if time.time() - t_fps >= 2:
                self.fps, n, t_fps = n / (time.time() - t_fps), 0, time.time()
            if is_file:  # pace files at real time
                time.sleep(max(0.0, 1 / src_fps - (time.time() - t0)))
        if cap is not None:
            cap.release()


class Hub:
    def __init__(self, config: Config = CONFIG, engine: FaceEngine | None = None):
        self.config = config
        self.db = Database(config.db_path)
        self.engine = engine or FaceEngine(config)
        self.engine_lock = threading.Lock()
        self.watchlist = Watchlist(config)
        self.repeats_held = 0   # repeat sightings not shown as new cards (see on_alert)
        for p in self.db.load_persons():
            self.watchlist.add(p)
        self.search = SearchManager(self.engine, self.engine_lock)
        self.cameras: dict[str, CameraWorker] = {}
        self.falls_on = os.environ.get("HS_FALLS") == "1"   # opt-in fall watcher (needs the pose model)
        self.fall_workers: dict = {}
        self.density_workers: dict = {}
        self.bag_workers: dict = {}     # opt-in unattended-bag watchers (HS_BAGS=1)
        self._objects = None
        self.density: dict = {}   # (camera, zone) -> latest reading
        self.attention: dict = {}  # camera -> heightened-watch state while a zone there is amber/red
        self._pose = None
        self.faces_checked = 0  # counter only: faces are compared in memory and then discarded
        self._stats_lock = threading.Lock()   # counters bumped from many camera / request threads
        self.cam_lock = threading.Lock()      # adding / removing cameras (the dicts below change together)
        self.report_seq = 0                   # guest reports so far (part of their event id)
        self.db.on_event = self._on_event
        self.started = time.time()
        self._listeners: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        Path(config.snapshot_dir).mkdir(parents=True, exist_ok=True)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def count_faces(self, n: int) -> None:
        with self._stats_lock:
            self.faces_checked += n

    def next_report_seq(self) -> int:
        with self._stats_lock:
            self.report_seq += 1
            return self.report_seq

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._listeners.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._listeners.discard(q)

    def on_alert(self, a: Alert) -> None:  # runs on a camera thread
        # One card per person per camera while it waits for a decision: repeats would bury the queue
        # (a looping demo clip made 286 cards in minutes). A new camera or a decided card lets the next one through.
        snap = Path(self.config.snapshot_dir) / f"{a.id}.jpg"
        row = dict(id=a.id, ts=a.ts, camera=a.camera, person_id=a.match.person_id, name=a.match.name,
                   category=a.match.category.value, case_id=a.match.case_id, score=round(a.match.score, 3),
                   confidence=a.match.confidence.value, snapshot=str(snap), status="pending",
                   attr_check=a.attr_check or None)
        if os.environ.get("HS_ALERT_REPEATS") == "1":
            self.db.save_alert(row)
        elif not self.db.add_alert_unless_pending(row):   # check and insert in one step (two face threads may race)
            with self._stats_lock:
                self.repeats_held += 1
            return
        snap.write_bytes(a.snapshot_jpg)   # only once the card exists: a held repeat leaves no orphaned file
        self.db.audit("system", "alert", f"{a.id} {a.match.name} {a.match.score:.2f}")
        self._broadcast(row)

    def _on_event(self, e: dict) -> None:
        """A safety event was stored (any thread): tell open consoles at once instead of at their next poll."""
        self._broadcast({"kind": "event", "id": e["id"], "type": e["type"], "camera_id": e["camera_id"],
                         "ts_alert": e["ts_alert"]})

    def _broadcast(self, msg: dict) -> None:
        loop = self._loop
        if loop and not loop.is_closed():
            for q in list(self._listeners):
                try:
                    loop.call_soon_threadsafe(self._offer, q, msg)
                except RuntimeError:   # the event loop closed between the check and the call (shutdown)
                    return

    @staticmethod
    def _offer(q: asyncio.Queue, row: dict) -> None:
        try:
            q.put_nowait(row)
        except asyncio.QueueFull:
            pass

    def add_camera(self, cam_id: str, source: str, stride: int = 3) -> CameraWorker:
        with self.cam_lock:
            return self._add_camera(cam_id, source, stride)

    def _add_camera(self, cam_id: str, source: str, stride: int) -> CameraWorker:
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
        return w

    def remove_camera(self, cam_id: str, join_s: float = 3.0) -> bool:
        """Stop a camera and its watchers, and wait (briefly) until they have let go of the source: a webcam can then be
        added again straight away, and a stopping watcher cannot write a reading for a camera that is gone."""
        with self.cam_lock:
            w = self.cameras.pop(cam_id, None)
            threads = [t for t in (self.fall_workers.pop(cam_id, None), self.bag_workers.pop(cam_id, None),
                                   self.density_workers.pop(cam_id, None), w) if t]
        for t in threads:
            t.stop_event.set()
        deadline = time.time() + join_s
        face = getattr(w, "face_thread", None)
        for t in threads + ([face] if face else []):
            if isinstance(t, threading.Thread) and t is not threading.current_thread() and t.is_alive():
                t.join(max(0.0, deadline - time.time()))
        self.density = {k: v for k, v in list(self.density.items()) if k[0] != cam_id}
        self.attention.pop(cam_id, None)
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
        """Stop every thread this hub started: cameras, their face threads and watchers, and footage searches."""
        for cid in list(self.cameras):
            self.remove_camera(cid, join_s=1.0)
        for group in (self.fall_workers, self.bag_workers, self.density_workers):
            for t in list(group.values()):
                t.stop_event.set()
        self.search.cancel_all(join_s=5.0)
        self._loop = None
