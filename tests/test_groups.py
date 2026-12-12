from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.api as api
from app.config import Config
from app.service import Hub

REF = next(Path("data/demo/watchlist/missing").glob("*/0.jpg"), None)  # demo photos, built locally


@pytest.fixture(scope="module")
def engine():
    if REF is None:
        pytest.skip('needs data/demo (built from LFW, see README "Run"); not in the repo, so CI skips it')
    from app.engine import FaceEngine
    return FaceEngine()


@pytest.fixture()
def client(engine, tmp_path):
    cfg = Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "snaps"))
    api.app.state.hub = Hub(cfg, engine=engine)
    with TestClient(api.app) as c:
        yield c


def enrol(client, name, category="missing"):
    r = client.post("/api/persons", data={"name": name, "category": category},
                    files=[("files", ("p.jpg", REF.read_bytes(), "image/jpeg"))])
    assert r.status_code == 201, r.text
    return r.json()["id"]


def add_alert(client, aid, person_id, name, category="missing"):
    client.app.state.hub.db.save_alert(dict(id=aid, ts=1_700_000_000.0, camera="gate-1", person_id=person_id, name=name,
                                            category=category, case_id="", score=0.7, confidence="high", snapshot=""))


def make_group(client, pid, name="Sunset Squad"):
    r = client.post("/api/groups", json={"name": name, "members": [
        {"name": "Ana", "person_id": pid}, {"name": "Bo"}, {"name": "Cy"}]})
    assert r.status_code == 201, r.text
    return r.json()


def test_group_create_list_delete(client):
    pid = enrol(client, "MISSING-A")
    g = make_group(client, pid)
    assert [m["name"] for m in g["members"]] == ["Ana", "Bo", "Cy"]
    listed = client.get("/api/groups").json()
    assert listed[0]["members"][0]["on_watchlist"] is True and listed[0]["members"][1]["on_watchlist"] is False
    assert client.delete(f"/api/groups/{g['id']}").status_code == 200
    assert client.delete(f"/api/groups/{g['id']}").status_code == 404


def test_group_validation(client):
    assert client.post("/api/groups", json={"name": "x", "members": [{"name": "solo"}]}).status_code == 422
    r = client.post("/api/groups", json={"name": "x", "members": [{"name": "a", "person_id": "nope"}, {"name": "b"}]})
    assert r.status_code == 422
    r = client.post("/api/groups", json={"name": "x", "members": [{"name": "a", "photo_b64": "bm90IGFuIGltYWdl"}, {"name": "b"}]})
    assert r.status_code == 422


def test_confirmed_sighting_tells_friends_only(client):
    pid = enrol(client, "MISSING-A")
    g = make_group(client, pid)
    add_alert(client, "gate-1-1", pid, "MISSING-A")
    assert client.get("/api/notifications").json() == []              # a raw alert tells nobody
    r = client.post("/api/alerts/gate-1-1/confirm")
    assert r.json()["friends_notified"] == 2
    notes = client.get("/api/notifications").json()
    assert sorted(n["member_name"] for n in notes) == ["Bo", "Cy"]     # not Ana herself
    assert all("Ana has been found" == n["title"] and "gate-1" in n["body"] for n in notes)
    assert all("snapshot" not in n["body"].lower() for n in notes)
    # undo + confirm again must not message twice
    client.post("/api/alerts/gate-1-1/reopen")
    assert client.post("/api/alerts/gate-1-1/confirm").json()["friends_notified"] == 0
    assert len(client.get("/api/notifications").json()) == 2
    # the friend's phone page shows it
    bo = next(m for m in g["members"] if m["name"] == "Bo")
    feed = client.get(f"/api/m/{bo['token']}").json()
    assert feed["name"] == "Bo" and feed["group"] == "Sunset Squad" and len(feed["messages"]) == 1


def test_dismissed_or_suspect_alerts_tell_nobody(client):
    pid = enrol(client, "MISSING-A")
    make_group(client, pid)
    add_alert(client, "gate-1-2", pid, "MISSING-A")
    client.post("/api/alerts/gate-1-2/dismiss")
    sus = enrol(client, "SUSPECT-A", "suspect")
    make_group(client, sus, "Other")
    add_alert(client, "gate-1-3", sus, "SUSPECT-A", category="suspect")
    assert client.post("/api/alerts/gate-1-3/confirm").json()["friends_notified"] == 0
    assert client.get("/api/notifications").json() == []


def test_phone_page_and_subscription(client):
    pid = enrol(client, "MISSING-A")
    g = make_group(client, pid)
    tok = g["members"][1]["token"]
    assert client.get(f"/m/{tok}").status_code == 200
    assert client.get("/api/m/not-a-token").status_code == 404
    assert client.post(f"/api/m/{tok}/subscribe", json={"endpoint": "http://insecure"}).status_code == 422
    sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "x", "auth": "y"}}
    assert client.post(f"/api/m/{tok}/subscribe", json=sub).status_code == 200
    assert client.get(f"/api/m/{tok}").json()["push"] is True
    assert client.get("/sw.js").headers["service-worker-allowed"] == "/"
