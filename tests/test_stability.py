"""Long-shift stability: no frozen event loop, no races between threads, cameras that come back, bounded storage."""
import threading
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.api as api
import app.service as service
from app.analytics import events as ev_mod
from app.analytics.config import load_config
from app.config import Config
from app.search import SearchBusy, SearchManager
from app.service import Hub

CFG = load_config()


class FakeEngine:
    def analyze(self, frame):
        return []


def raw_event(eid, t, track=1, **kw):
    return {"event_id": eid, "type": "person_down_still", "camera_id": "cam-1", "zone": "walkway-north",
            "zone_type": "walkway", "ts_start": t - 8, "ts_alert": t, "duration_s": 8.0, "confidence": 0.8,
            "track_id": track, "bbox": [10 + track * 100, 20, 30, 40], **kw}


@pytest.fixture()
def hub(tmp_path):
    return Hub(Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "snaps")), engine=FakeEngine())


@pytest.fixture()
def client(hub):
    api.app.state.hub = hub
    with TestClient(api.app) as c:
        yield c


def write_clip(path, frames=10):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for i in range(frames):
        w.write(np.full((48, 64, 3), i * 20, np.uint8))
    w.release()


def test_density_endpoint_survives_workers_changing_the_readings(client, hub):
    stop = threading.Event()

    def churn():
        i = 0
        while not stop.is_set():
            hub.density[("cam", f"z{i % 50}")] = {"zone": f"z{i}", "wall_ts": time.time()}
            hub.density.pop(("cam", f"z{(i + 25) % 50}"), None)
            hub.attention[f"c{i % 20}"] = {"wall_ts": time.time()}
            hub.attention.pop(f"c{(i + 10) % 20}", None)
            i += 1
            if i % 50 == 0:
                time.sleep(0)   # let the request threads run too

    t = threading.Thread(target=churn)
    t.start()
    try:
        for _ in range(100):
            for url in ("/api/density", "/api/attention", "/api/camera-health", "/api/stats"):
                assert client.get(url).status_code == 200
    finally:
        stop.set()
        t.join()


def test_two_people_dispatching_at_once_send_one_webhook(hub, monkeypatch):
    ev_mod.ingest(hub.db, CFG, raw_event("e1", time.time()))
    sent = []
    monkeypatch.setenv("HS_DISPATCH_WEBHOOK", "http://example.invalid/hook")
    monkeypatch.setattr(ev_mod, "post_webhook", lambda url, payload: sent.append(payload) or "sent")
    results, barrier = [], threading.Barrier(8)

    def go(i):
        barrier.wait()
        try:
            api._do_event_action(hub, "e1", "dispatch", f"op{i}", api.ActionIn())
            results.append("ok")
        except api.HTTPException as e:
            results.append(e.status_code)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 1 and results.count(409) == 7
    assert len(sent) == 1


def test_a_repeat_sighting_race_makes_one_card(hub):
    row = dict(ts=time.time(), camera="gate", person_id="p1", name="X", category="missing", case_id="C",
               score=0.7, confidence="high", snapshot="s.jpg", status="pending")
    barrier, stored = threading.Barrier(8), []

    def go(i):
        barrier.wait()
        stored.append(hub.db.add_alert_unless_pending({**row, "id": f"a{i}"}))

    threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert stored.count(True) == 1 and len(hub.db.list_alerts()) == 1


def test_housekeeping_removes_old_events_files_and_logs_but_keeps_recent_audit(hub, tmp_path):
    now = time.time()
    old_snap = tmp_path / "old.jpg"
    old_snap.write_bytes(b"x")
    ev_mod.ingest(hub.db, CFG, raw_event("old", now - 100 * 3600, snapshot=str(old_snap)))
    ev_mod.ingest(hub.db, CFG, raw_event("new", now, track=2))
    hub.db.add_phone_alert("d1", "old", "t", "b", "sent")
    hub.db._q("UPDATE phone_alerts SET ts=?", (now - 100 * 3600,))
    hub.db.audit("op", "recent_action", "kept")
    hub.db._q("INSERT INTO audit(ts,actor,action,detail) VALUES(?,?,?,?)", (now - 1000 * 3600, "op", "ancient", ""))
    out = api.housekeeping(hub, now)
    assert out["event_files"] == 1 and not old_snap.exists()
    assert [e["id"] for e in hub.db.list_events()] == ["new"]
    assert hub.db.list_phone_alerts("d1") == []
    actions = [a["action"] for a in hub.db.list_audit()]
    assert "recent_action" in actions and "ancient" not in actions


def test_a_camera_missing_at_start_retries_and_comes_up(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "RETRY_S", 0.1)
    clip = tmp_path / "late.avi"
    cam = hub.add_camera("late", str(clip))
    try:
        deadline = time.time() + 3
        while cam.status != "reconnecting" and time.time() < deadline:
            time.sleep(0.05)
        assert cam.status == "reconnecting" and cam.is_alive()
        write_clip(clip)
        deadline = time.time() + 5
        while cam.status != "running" and time.time() < deadline:
            time.sleep(0.05)
        assert cam.status == "running"
        assert any(a["action"] == "camera_status" and "late reconnecting" in a["detail"] for a in hub.db.list_audit())
    finally:
        assert hub.remove_camera("late")
    assert not cam.is_alive()   # removal waits for the thread to let go of the source


def test_an_empty_video_does_not_spin(hub, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "RETRY_S", 0.2)
    clip = tmp_path / "empty.avi"
    write_clip(clip, frames=0)
    clip.write_bytes(clip.read_bytes() or b"\0" * 16)
    cam = hub.add_camera("empty", str(clip))
    try:
        time.sleep(0.6)
        assert cam.status != "running"
        t0 = time.process_time()
        time.sleep(0.5)
        assert time.process_time() - t0 < 0.4   # waiting between attempts, not a busy loop
    finally:
        hub.remove_camera("empty")


def test_search_slots_and_owner_replacement(monkeypatch):
    import app.search as search
    release = threading.Event()

    def slow(engine, lock, query, video, threshold, cancel, **kw):
        while not release.is_set() and not cancel.is_set():
            time.sleep(0.01)
        return []

    monkeypatch.setattr(search, "search_video", slow)
    m = SearchManager(FakeEngine(), threading.Lock(), max_running=2)
    a = m.start([], "v.mp4", 0.5, owner="ana")
    b = m.start([], "v.mp4", 0.5, owner="bob")
    with pytest.raises(SearchBusy):
        m.start([], "v.mp4", 0.5, owner="cy")
    a2 = m.start([], "v.mp4", 0.5, owner="ana")    # ana searching again replaces her own search, bob's keeps going
    assert a.cancel.is_set() and not b.cancel.is_set() and a2.status == "running"
    release.set()
    deadline = time.time() + 2
    while any(j.status == "running" for j in (a2, b)) and time.time() < deadline:
        time.sleep(0.01)
    assert b.status == "done" and m.get(b.id) is b


def test_enrolment_waiting_for_the_model_does_not_freeze_the_server(client, hub):
    photo = cv2.imencode(".jpg", np.full((120, 120, 3), 128, np.uint8))[1].tobytes()
    hub.engine_lock.acquire()           # the face model is busy (as with several live cameras)
    done = []
    t = threading.Thread(target=lambda: done.append(client.post(
        "/api/persons", data={"name": "x", "category": "missing"}, files=[("files", ("p.jpg", photo, "image/jpeg"))])))
    try:
        t.start()
        time.sleep(0.3)
        t0 = time.time()
        assert client.get("/api/health").status_code == 200
        assert time.time() - t0 < 0.5
        assert not done                 # the enrolment is still waiting for the model
    finally:
        hub.engine_lock.release()
        t.join(10)
    assert done and done[0].status_code == 422   # FakeEngine finds no face: a proper answer, not a hang


def test_new_safety_events_are_pushed_over_the_websocket(client, hub):
    with client.websocket_connect("/ws") as ws:
        ev_mod.ingest(hub.db, CFG, raw_event("pushed", time.time()))
        msg = ws.receive_json()
    assert msg["kind"] == "event" and msg["id"] == "pushed" and msg["type"] == "person_down_still"
