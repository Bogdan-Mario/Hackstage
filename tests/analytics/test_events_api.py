"""Safety-event queue: ingest, duplicate suppression, operator actions, roles, webhook, retention, camera health."""
import time

import pytest
from fastapi.testclient import TestClient

import app.api as api
from app.analytics import events as ev_mod
from app.analytics.config import load_config
from app.config import Config
from app.db import Database
from app.service import Hub

CFG = load_config()


class FakeEngine:
    def analyze(self, frame):
        return []


def raw(eid="evt-1", etype="person_down_still", cam="cam-1", track=7, t=1000.0):
    return {"event_id": eid, "type": etype, "camera_id": cam, "zone": "walkway-north", "zone_type": "walkway",
            "ts_start": t - 8, "ts_alert": t, "duration_s": 8.0, "confidence": 0.8, "track_id": track,
            "bbox": [10, 20, 30, 40]}


@pytest.fixture()
def db(tmp_path):
    return Database(str(tmp_path / "e.db"))


def test_ingest_stores_and_suppresses_duplicates_for_the_same_track(db):
    assert ev_mod.ingest(db, CFG, raw("a"))["status"] == "new"
    assert ev_mod.ingest(db, CFG, raw("a")) is None                                  # same id
    assert ev_mod.ingest(db, CFG, raw("b", t=1030.0)) is None                        # same track inside 60 s
    assert ev_mod.ingest(db, CFG, raw("c", t=1100.0)) is not None                    # later: a new event
    assert ev_mod.ingest(db, CFG, raw("e", track=9, t=1002.0)) is None               # new track id, same spot
    assert ev_mod.ingest(db, CFG, {**raw("d", track=8, t=1001.0), "bbox": [500, 500, 40, 40]}) is not None  # elsewhere
    assert len(db.list_events()) == 3


def test_cleared_closes_an_unhandled_event_but_only_annotates_a_handled_one(db):
    ev_mod.ingest(db, CFG, raw("a"))
    ev_mod.ingest(db, CFG, {**raw("b", track=8), "bbox": [500, 500, 40, 40]})
    ev_mod.act(db, "b", "acknowledge", "op1")
    for eid in ("a", "b"):
        ev_mod.ingest(db, CFG, {**raw(eid), "event_id": f"{eid}-cleared", "type": "cleared", "clears": eid, "reason": "got up"})
    assert db.get_event("a")["status"] == "auto_cleared"
    assert db.get_event("b")["status"] == "acknowledged" and "got up" in db.get_event("b")["note"]


def test_actions_follow_the_workflow_and_are_audited(db):
    ev_mod.ingest(db, CFG, raw("a"))
    assert ev_mod.act(db, "a", "acknowledge", "op1")["status"] == "acknowledged"
    assert ev_mod.act(db, "a", "dispatch", "op1")["status"] == "dispatched"
    with pytest.raises(ev_mod.EventError) as e:
        ev_mod.act(db, "a", "acknowledge", "op1")
    assert e.value.status == 409
    assert ev_mod.act(db, "a", "resolve", "op1")["status"] == "resolved"
    with pytest.raises(ev_mod.EventError):
        ev_mod.act(db, "a", "resolve", "op1")
    assert any("event_resolve" in str(a) for a in db.list_audit(50))


def test_false_alarm_needs_a_known_reason_and_keeps_it(db):
    ev_mod.ingest(db, CFG, raw("a"))
    with pytest.raises(ev_mod.EventError) as e:
        ev_mod.act(db, "a", "false_alarm", "op1")
    assert e.value.status == 422
    row = ev_mod.act(db, "a", "false_alarm", "op1", reason="sitting_group")
    assert row["status"] == "false_alarm" and row["reason"] == "sitting_group"


def test_spec_format_has_the_design_doc_fields_and_dispatch_text_has_no_identity(db):
    row = ev_mod.ingest(db, CFG, raw("a"))
    spec = ev_mod.to_spec(row)
    assert set(spec) == {"event_id", "type", "camera_id", "zone", "ts_start", "ts_alert", "duration_s", "confidence",
                         "track_id", "bbox", "snapshot", "clip"}
    assert spec["ts_alert"].endswith("Z") and spec["bbox"] == [10, 20, 30, 40]
    p = ev_mod.dispatch_payload(row, "op1")
    assert "medic" in p["message"] and "bbox" not in p and "snapshot" not in p


def test_webhook_failure_is_reported_not_raised():
    assert ev_mod.post_webhook("http://127.0.0.1:9/none", {"x": 1}, timeout=0.5).startswith("failed")


def test_retention_deletes_old_events_and_returns_their_files(db):
    ev_mod.ingest(db, CFG, {**raw("old", t=100.0), "snapshot": "s.jpg", "clip": "c.mp4"})
    ev_mod.ingest(db, CFG, raw("new", track=9, t=time.time()))
    assert sorted(db.purge_events_older_than(time.time() - 3600)) == ["c.mp4", "s.jpg"]
    assert [e["id"] for e in db.list_events()] == ["new"]


# ---- over HTTP, with roles ---------------------------------------------------------------------------------------
@pytest.fixture()
def client(tmp_path, monkeypatch):
    cfg = Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "snaps"))
    api.app.state.hub = Hub(cfg, engine=FakeEngine())
    with TestClient(api.app) as c:
        yield c


def test_http_workflow_without_tokens_everyone_is_admin(client):
    assert client.get("/api/me").json()["role"] == "admin"
    eid = client.post("/api/events/simulate", json={}).json()["id"]
    assert [e["id"] for e in client.get("/api/events").json()] == [eid]
    assert client.post(f"/api/events/{eid}/acknowledge").json()["status"] == "acknowledged"
    r = client.post(f"/api/events/{eid}/dispatch").json()
    assert r["status"] == "dispatched" and r["webhook"] == "no webhook configured"
    assert client.post(f"/api/events/{eid}/resolve").json()["status"] == "resolved"
    assert client.post(f"/api/events/{eid}/resolve").status_code == 409
    assert client.post(f"/api/events/{eid}/explode").status_code == 404
    assert client.get("/api/events/nope").status_code == 404
    assert client.get(f"/api/events/{eid}").json()["spec"]["event_id"] == eid
    assert client.get(f"/api/events/{eid}/clip.mp4").status_code == 404


def test_http_roles_viewer_cannot_act_operator_cannot_simulate(client, monkeypatch):
    monkeypatch.setitem(api.ROLE_TOKENS, "viewer", "v")
    monkeypatch.setitem(api.ROLE_TOKENS, "operator", "o")
    monkeypatch.setitem(api.ROLE_TOKENS, "admin", "a")
    eid = client.post("/api/events/simulate", json={}, headers={"x-token": "a"}).json()["id"]
    assert client.get("/api/events").status_code == 401
    assert client.get("/api/events", headers={"x-token": "v"}).status_code == 200
    assert client.post(f"/api/events/{eid}/acknowledge", headers={"x-token": "v"}).status_code == 403
    assert client.post(f"/api/events/{eid}/acknowledge", headers={"x-token": "o"}).status_code == 200
    assert client.post("/api/events/simulate", json={}, headers={"x-token": "o"}).status_code == 403
    assert client.get("/api/me", headers={"x-token": "wrong"}).status_code == 401


def test_camera_health_reports_offline_cameras(client):
    import threading

    class Cam:
        cam_id, status, fps, last_frame_ts, reconnects, latency_ms = "c1", "running", 7.9, 0.0, 2, 41.0
        stop_event = threading.Event()
    client.app.state.hub.cameras["c1"] = Cam()
    h = client.get("/api/camera-health").json()[0]
    assert h["id"] == "c1" and h["offline"] is True and h["reconnects"] == 2
    Cam.last_frame_ts = time.time()
    assert client.get("/api/camera-health").json()[0]["offline"] is False
