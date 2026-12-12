import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.api as api
from app.config import Config
from app.matcher import Category, Confidence, Match
from app.pipeline import Alert
from app.service import Hub

from tests.conftest import FACE_PHOTO as REF, GATE_VIDEO


@pytest.fixture(scope="module")
def engine(face_engine):
    return face_engine


@pytest.fixture()
def client(engine, tmp_path):
    cfg = Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "snaps"))
    api.app.state.hub = Hub(cfg, engine=engine)
    with TestClient(api.app) as c:
        yield c


def jpg(path=REF):
    return ("p.jpg", path.read_bytes(), "image/jpeg")


def test_enrol_list_delete(client):
    r = client.post("/api/persons", data={"name": "MISSING-X", "category": "missing", "case_id": "C9"},
                    files=[("files", jpg())])
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert [p["name"] for p in client.get("/api/persons").json()] == ["MISSING-X"]
    assert client.get("/api/health").json()["watchlist"] == 1
    assert client.delete(f"/api/persons/{pid}").status_code == 200
    assert client.delete(f"/api/persons/{pid}").status_code == 404


def test_enrol_rejects_non_face_and_garbage(client):
    blank = cv2.imencode(".jpg", np.full((300, 300, 3), 120, np.uint8))[1].tobytes()
    r = client.post("/api/persons", data={"name": "x", "category": "suspect"}, files=[("files", ("b.jpg", blank, "image/jpeg"))])
    assert r.status_code == 422
    r = client.post("/api/persons", data={"name": "x", "category": "suspect"}, files=[("files", ("b.jpg", b"notimage", "image/jpeg"))])
    assert r.status_code == 422
    assert client.post("/api/persons", data={"name": "x", "category": "bogus"}, files=[("files", jpg())]).status_code == 422


def test_alert_review_and_audit(client):
    hub = api.app.state.hub
    m = Match("p1", "SUSPECT-01", Category.SUSPECT, "C1", 0.7, Confidence.HIGH)
    jp = cv2.imencode(".jpg", np.zeros((50, 50, 3), np.uint8))[1].tobytes()
    hub.on_alert(Alert("cam-1", time.time(), "cam", m, (0, 0, 10, 10), jp))
    (a,) = client.get("/api/alerts").json()
    assert a["status"] == "pending"
    assert client.get(f"/api/alerts/{a['id']}/snapshot.jpg").status_code == 200
    r = client.post(f"/api/alerts/{a['id']}/confirm", headers={"x-operator": "alice"})
    assert r.json()["status"] == "confirmed" and r.json()["reviewed_by"] == "alice"
    assert client.post("/api/alerts/zzz/dismiss").status_code == 404
    assert client.post(f"/api/alerts/{a['id']}/explode").status_code == 404
    actions = [e["action"] for e in client.get("/api/audit").json()]
    assert {"alert", "confirm", "view_snapshot"} <= set(actions)


def test_token_required_when_set(client, monkeypatch):
    monkeypatch.setattr(api, "TOKEN", "s3cret")
    assert client.get("/api/persons").status_code == 401
    assert client.get("/api/persons", headers={"x-token": "s3cret"}).status_code == 200


def test_unknown_camera_stream_404(client):
    assert client.get("/stream/nope.mjpg").status_code == 404


def test_camera_source_validation(client):
    for bad in ("C:/Windows/System32/config/SAM", "../../etc/passwd", "file:///etc/passwd", "99", ""):
        assert client.post("/api/cameras", json={"id": "c", "source": bad}).status_code == 422, bad
    assert api.valid_source("rtsp://10.0.0.5/stream") and api.valid_source("0")
    assert api.valid_source(str(GATE_VIDEO))


def _wait_job(client, job, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(f"/api/search/{job}").json()
        if r["status"] != "running":
            return r
        time.sleep(1)
    raise AssertionError("search timed out")


def test_video_name_validation(client):
    for bad in ("../app/api.py", "a/b.mp4", "x.txt", "_hidden.mp4", "missing.mp4"):
        r = client.get(f"/api/videos/{bad}/file")
        assert r.status_code in (404, 422), bad
    assert GATE_VIDEO.name in [v["name"] for v in client.get("/api/videos").json()]


def test_search_rejects_bad_input(client):
    ref = REF
    f = [("files", ("p.jpg", ref.read_bytes(), "image/jpeg"))]
    assert client.post("/api/search", data={"video": "../x.mp4"}, files=f).status_code == 422
    assert client.post("/api/search", data={"video": GATE_VIDEO.name, "threshold": "0.01"}, files=f).status_code == 422
    blank = cv2.imencode(".jpg", np.full((300, 300, 3), 120, np.uint8))[1].tobytes()
    assert client.post("/api/search", data={"video": GATE_VIDEO.name},
                       files=[("files", ("b.jpg", blank, "image/jpeg"))]).status_code == 422
    assert client.get("/api/search/nope").status_code == 404


def test_search_starts_and_reports_status(client):
    r = client.post("/api/search", data={"video": GATE_VIDEO.name}, files=[("files", jpg())])
    assert r.status_code == 202, r.text
    job = client.get(f"/api/search/{r.json()['job']}").json()
    assert job["video"] == GATE_VIDEO.name and job["status"] in ("running", "done")
    api.app.state.hub.search.cancel_all(join_s=10)


def test_stats_cases_and_thumb(client):
    hub = api.app.state.hub
    r = client.post("/api/persons", data={"name": "MISSING-X", "category": "missing", "case_id": "C9"},
                    files=[("files", jpg())])
    pid = r.json()["id"]
    th = client.get(f"/api/persons/{pid}/thumb.jpg")
    assert th.status_code == 200 and th.content[:2] == b"\xff\xd8"
    assert client.get("/api/persons/nope/thumb.jpg").status_code == 404
    m = Match(pid, "MISSING-X", Category.MISSING, "C9", 0.7, Confidence.HIGH)
    jp = cv2.imencode(".jpg", np.zeros((50, 50, 3), np.uint8))[1].tobytes()
    hub.on_alert(Alert("cam-1", time.time(), "cam", m, (0, 0, 10, 10), jp))
    st = client.get("/api/stats").json()
    assert st["watchlist"] == 1 and st["missing"] == 1 and st["alerts_pending"] == 1
    (case,) = client.get("/api/cases").json()
    assert case["name"] == "MISSING-X" and case["sightings"] == 1 and case["last_camera"] == "cam"
    # thumbnails survive a restart (persisted)
    assert hub.db.load_persons()[0].thumb[:2] == b"\xff\xd8"


def test_camera_id_must_be_simple(client):
    for bad in ("a b", "../x", "<script>", "x" * 40, ""):
        assert client.post("/api/cameras", json={"id": bad, "source": "0"}).status_code == 422, bad


def test_alert_review_can_be_undone(client):
    hub = api.app.state.hub
    m = Match("p1", "SUSPECT-01", Category.SUSPECT, "C1", 0.7, Confidence.HIGH)
    jp = cv2.imencode(".jpg", np.zeros((50, 50, 3), np.uint8))[1].tobytes()
    hub.on_alert(Alert("cam-9", time.time(), "cam", m, (0, 0, 10, 10), jp))
    assert client.post("/api/alerts/cam-9/confirm").json()["status"] == "confirmed"
    assert client.post("/api/alerts/cam-9/reopen").json()["status"] == "pending"
    assert client.get("/api/stats").json()["alerts_pending"] == 1
    assert "reopen" in [e["action"] for e in client.get("/api/audit").json()]


def test_repeat_sightings_wait_behind_the_pending_card(client):
    hub = api.app.state.hub
    m = Match("p1", "MISSING-01", Category.MISSING, "C1", 0.7, Confidence.HIGH)
    jp = cv2.imencode(".jpg", np.zeros((50, 50, 3), np.uint8))[1].tobytes()
    sight = lambda aid, cam: hub.on_alert(Alert(aid, time.time(), cam, m, (0, 0, 10, 10), jp))  # noqa: E731
    sight("a1", "gate")
    sight("a2", "gate")          # same person, same camera, first card not decided yet: held back
    assert [a["id"] for a in client.get("/api/alerts").json()] == ["a1"] and hub.repeats_held == 1
    sight("a3", "door")          # another camera is new information: a new card
    client.post("/api/alerts/a1/dismiss")
    sight("a4", "gate")          # decided: the next sighting is a new card again
    assert {a["id"] for a in client.get("/api/alerts").json()} == {"a1", "a3", "a4"}

def test_camera_vision_mode(client):
    hub = api.app.state.hub
    assert client.put("/api/cameras/nope/vision", json={"mode": "night"}).status_code == 404
    hub.add_camera("cam-v", "data/video/synthetic_gate.mp4")
    try:
        assert client.put("/api/cameras/cam-v/vision", json={"mode": "x-ray"}).status_code == 422
        assert client.put("/api/cameras/cam-v/vision", json={"mode": "night"}).json()["vision"] == "night"
        assert {c["id"]: c["vision"] for c in client.get("/api/cameras").json()}["cam-v"] == "night"
        assert client.put("/api/cameras/cam-v/vision", json={"mode": "smoke"}).json()["vision"] == "smoke"
        assert "camera_vision" in [e["action"] for e in client.get("/api/audit").json()]
    finally:
        hub.remove_camera("cam-v")


def test_server_can_accept_websockets():
    # uvicorn refuses every /ws connection when neither library is installed (the console then shows "reconnecting…");
    # the TestClient does not need them, so the other tests cannot catch it
    import importlib.util
    assert importlib.util.find_spec("websockets") or importlib.util.find_spec("wsproto")
