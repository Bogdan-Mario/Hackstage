"""Paths that had no direct test: the alert WebSocket, an MJPEG frame, venues, member photos, Web Push, the scene worker."""
import json
import sys
import time
import types

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.api as api
import app.notify as notify
from app.analytics.worker import SceneWorker
from app.config import Config
from app.matcher import Category, Confidence, Match
from app.pipeline import Alert
from app.service import Hub


class FakeEngine:
    def analyze(self, frame):
        return []


@pytest.fixture()
def hub(tmp_path):
    return Hub(Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "snaps")), engine=FakeEngine())


@pytest.fixture()
def client(hub):
    api.app.state.hub = hub
    with TestClient(api.app) as c:
        yield c


def jpeg(shade=0):
    return cv2.imencode(".jpg", np.full((40, 40, 3), shade, np.uint8))[1].tobytes()


def test_a_face_alert_reaches_the_console_over_the_websocket(client, hub):
    m = Match("p1", "MISSING-01", Category.MISSING, "C1", 0.71, Confidence.HIGH)
    with client.websocket_connect("/ws") as ws:
        hub.on_alert(Alert("a-ws", time.time(), "gate-1", m, (0, 0, 10, 10), jpeg()))
        msg = ws.receive_json()
    assert msg["id"] == "a-ws" and msg["name"] == "MISSING-01" and msg["camera"] == "gate-1" and "kind" not in msg


def test_the_stream_sends_jpeg_frames(client, hub, tmp_path):
    clip = tmp_path / "c.avi"
    w = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for i in range(20):
        w.write(np.full((48, 64, 3), i * 10, np.uint8))
    w.release()
    hub.add_camera("clip", str(clip))
    try:
        buf = b""
        with client.stream("GET", "/stream/clip.mjpg") as r:
            assert r.headers["content-type"].startswith("multipart/x-mixed-replace")
            for chunk in r.iter_bytes():
                buf += chunk
                if b"\xff\xd9" in buf:     # a whole JPEG arrived
                    break
        assert b"Content-Type: image/jpeg" in buf and b"\xff\xd8" in buf
    finally:
        hub.remove_camera("clip")


def test_venues_rank_places_and_suggest_where_to_send_people(client, hub):
    now = time.time()
    hub.density[("a", "toilets A")] = {"camera": "a", "zone": "toilets A", "zone_type": "toilets", "count": 6, "status": "amber", "wall_ts": now}
    hub.density[("b", "toilets B")] = {"camera": "b", "zone": "toilets B", "zone_type": "toilets", "count": 0, "status": "green", "wall_ts": now}
    hub.density[("c", "old")] = {"camera": "c", "zone": "old", "zone_type": "toilets", "count": 9, "status": "red", "wall_ts": now - 600}
    (toilets,) = client.get("/api/venues").json()
    assert [p["zone"] for p in toilets["places"]] == ["toilets B", "toilets A"]    # stale readings are left out
    assert "toilets A" in toilets["suggestion"] and "toilets B" in toilets["suggestion"]


def test_member_photo_is_served_only_when_there_is_one(client, hub):
    hub.db.create_group("g1", "Crew", [{"id": "m1", "name": "Ana", "token": "t1", "photo": jpeg(200)},
                                       {"id": "m2", "name": "Bo", "token": "t2"}])
    r = client.get("/api/members/m1/photo.jpg")
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"
    assert client.get("/api/members/m2/photo.jpg").status_code == 404


@pytest.fixture()
def fake_pywebpush(monkeypatch):
    calls, mod = [], types.ModuleType("pywebpush")

    def webpush(sub, data, vapid_private_key, vapid_claims):
        calls.append({"sub": sub, "data": json.loads(data), "key": vapid_private_key, "claims": vapid_claims})
        if sub.get("endpoint", "").endswith("/gone"):
            err = Exception("gone")
            err.response = types.SimpleNamespace(status_code=410)
            raise err
        if sub.get("endpoint", "").endswith("/down"):
            raise ConnectionError("offline")

    mod.webpush = webpush
    monkeypatch.setitem(sys.modules, "pywebpush", mod)
    monkeypatch.setenv("HS_VAPID_PRIVATE_KEY", "k")
    monkeypatch.setenv("HS_VAPID_SUBJECT", "mailto:ops@festival.test")
    return calls


def test_webpush_payload_claims_and_statuses(fake_pywebpush):
    sub = json.dumps({"endpoint": "https://push.example/ok", "keys": {}})
    assert notify._webpush(sub, "Title", "Body", url="/s/x", tag="t") == "sent"
    (c,) = fake_pywebpush
    assert c["data"] == {"title": "Title", "body": "Body", "url": "/s/x", "tag": "t"}
    assert c["key"] == "k" and c["claims"] == {"sub": "mailto:ops@festival.test"}
    assert notify._webpush(json.dumps({"endpoint": "https://push.example/gone"}), "t", "b") == "expired"
    assert notify._webpush(json.dumps({"endpoint": "https://push.example/down"}), "t", "b") == "failed"


def test_webpush_without_keys_is_unconfigured(monkeypatch):
    monkeypatch.delenv("HS_VAPID_PRIVATE_KEY", raising=False)
    assert notify._webpush("{}", "t", "b") == "unconfigured"


def test_an_expired_friend_subscription_is_forgotten(hub, fake_pywebpush):
    hub.db.create_group("g1", "Crew", [{"id": "m1", "name": "Ana", "token": "t1", "person_id": "p1"},
                                       {"id": "m2", "name": "Bo", "token": "t2"}])
    hub.db.set_push_sub("t2", json.dumps({"endpoint": "https://push.example/gone"}))
    alert = {"id": "a1", "category": "missing", "person_id": "p1", "camera": "gate-1", "ts": time.time()}
    assert notify.on_confirmed(hub.db, alert) == 1
    assert hub.db.member_by_token("t2")["push_sub"] is None      # no more pushes to a dead subscription
    channels = {(n["channel"], n["status"]) for n in hub.db.list_notifications(10, "m2")}
    assert ("inbox", "delivered") in channels and ("webpush", "expired") in channels


class OneShotWatcher:
    fps, needs_detection = 20.0, False

    def __init__(self):
        self.done = False

    def update(self, t, people, bags, wh, now, frame):
        if self.done:
            return []
        self.done = True
        return [{"event_id": "scene-1", "type": "camera_tamper", "camera_id": "cam", "zone": "cam", "zone_type": None,
                 "duration_s": 3.0, "confidence": 0.9, "track_id": 0, "bbox": None, "kind": "covered"}]


class StillCamera:
    cam_id = "cam"

    def raw_frame(self):
        return np.full((48, 64, 3), 90, np.uint8), 1


def test_scene_worker_stores_a_watcher_event_with_a_snapshot(hub):
    w = SceneWorker(StillCamera(), hub, None, [OneShotWatcher()])
    w.start()
    try:
        deadline = time.time() + 3
        while not hub.db.get_event("scene-1") and time.time() < deadline:
            time.sleep(0.05)
    finally:
        w.stop_event.set()
        w.join(2)
    ev = hub.db.get_event("scene-1")
    assert ev and ev["status"] == "new" and ev["note"] == "The camera looks covered."
    assert ev["snapshot"] and cv2.imread(ev["snapshot"]) is not None
