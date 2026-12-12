"""Staff phone endpoints and the tunnel guard: a tunnelled request reaches only the phone page and its push endpoints."""
import pytest
from fastapi.testclient import TestClient

import app.api as api
from app.config import Config
from app.service import Hub

TUNNEL = {"cf-connecting-ip": "203.0.113.9", "host": "demo.trycloudflare.com"}


class FakeEngine:
    def analyze(self, frame):
        return []


@pytest.fixture()
def client(tmp_path):
    api.app.state.hub = Hub(Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "s")), engine=FakeEngine())
    with TestClient(api.app) as c:
        yield c


def test_tunnel_reaches_only_the_phone_page_and_everything_else_is_not_found(client):
    path = client.post("/api/staff-devices", json={"name": "Team lead"}).json()["path"]      # local: allowed
    for url in ("/", "/api/events", "/api/persons", "/api/cameras", "/stream/gate-1.mjpg", "/api/staff-devices", "/venues"):
        assert client.get(url, headers=TUNNEL).status_code == 404
    assert client.post("/api/events/simulate", json={}, headers=TUNNEL).status_code == 404
    assert client.get(path, headers=TUNNEL).status_code == 200                               # the phone page
    assert client.get("/sw.js", headers=TUNNEL).status_code == 200
    assert client.get("/api/events").status_code == 200                                      # local use is unchanged


def test_device_link_feed_and_subscribe(client, monkeypatch):
    monkeypatch.setenv("HS_VAPID_PUBLIC_KEY", "PUBKEY")
    token = client.post("/api/staff-devices", json={"name": "Team lead"}).json()["path"].split("/")[-1]
    feed = client.get(f"/api/s/{token}", headers=TUNNEL).json()
    assert feed["name"] == "Team lead" and feed["push"] is False and feed["push_key"] == "PUBKEY" and feed["alerts"] == []
    assert client.get("/api/s/wrong-token", headers=TUNNEL).status_code == 404
    assert client.post(f"/api/s/{token}/subscribe", json={"endpoint": "http://not-https"}, headers=TUNNEL).status_code == 422
    sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "x", "auth": "y"}}
    assert client.post(f"/api/s/{token}/subscribe", json=sub, headers=TUNNEL).status_code == 200
    assert client.get(f"/api/s/{token}", headers=TUNNEL).json()["push"] is True
    listed = client.get("/api/staff-devices").json()                                         # the list never shows tokens
    assert listed[0]["subscribed"] is True and "token" not in listed[0] and "path" not in listed[0]
    assert client.delete(f"/api/staff-devices/{listed[0]['id']}").status_code == 204
    assert client.get(f"/api/s/{token}").status_code == 404


def test_vapid_key_in_the_environment_is_loadable():
    import os
    from py_vapid import Vapid
    key = os.environ.get("HS_VAPID_PRIVATE_KEY")
    if not key:
        pytest.skip("no HS_VAPID_PRIVATE_KEY in this environment")
    Vapid.from_string(key)


def _phone(client):
    return client.post("/api/staff-devices", json={"name": "Team lead"}).json()["path"].split("/")[-1]


def test_phone_lists_open_events_as_text_only_and_acts_with_the_operator_role(client, monkeypatch):
    sent = []
    monkeypatch.setattr(api.ev_mod, "post_webhook", lambda url, payload: sent.append(payload) or "sent")
    monkeypatch.setenv("HS_DISPATCH_WEBHOOK", "https://hooks.example/x")
    token = _phone(client)
    eid = client.post("/api/events/simulate", json={"type": "unattended_bag", "zone_type": "demo"}).json()["id"]

    events = client.get(f"/api/s/{token}/events", headers=TUNNEL).json()
    e = events["events"][0]
    assert e["id"] == eid and e["title"] == "Bag left alone" and e["dispatch_label"] == "Send security"
    assert not {"snapshot", "bbox", "track_id", "clip"} & set(e) and "other" in events["false_alarm_reasons"]

    assert client.post(f"/api/s/{token}/events/{eid}/acknowledge", headers=TUNNEL).json()["status"] == "acknowledged"
    out = client.post(f"/api/s/{token}/events/{eid}/dispatch", headers=TUNNEL).json()
    assert out["status"] == "dispatched" and out["handled_by"] == "phone:Team lead" and out["webhook"] == "sent"
    assert sent and "image" not in str(sent[0]).lower()                                       # the dispatch text carries no image
    assert client.post(f"/api/s/{token}/events/{eid}/resolve", headers=TUNNEL).json()["status"] == "resolved"
    assert client.get(f"/api/s/{token}/events", headers=TUNNEL).json()["events"] == []        # resolved: gone from the open list
    assert any(a["actor"] == "phone:Team lead" and a["action"] == "event_resolve" for a in client.get("/api/audit").json())


def test_phone_actions_are_limited_and_need_a_valid_link(client):
    token = _phone(client)
    eid = client.post("/api/events/simulate", json={}).json()["id"]
    for bad in ("configure", "delete", "view"):
        assert client.post(f"/api/s/{token}/events/{eid}/{bad}", headers=TUNNEL).status_code == 404
    assert client.post(f"/api/s/{token}/events/{eid}/false_alarm", json={"reason": "nonsense"}, headers=TUNNEL).status_code == 422
    assert client.post(f"/api/s/{token}/events/{eid}/false_alarm", json={"reason": "other"}, headers=TUNNEL).json()["status"] == "false_alarm"
    assert client.post(f"/api/s/{token}/events/{eid}/resolve", headers=TUNNEL).status_code == 409   # already closed
    assert client.post("/api/s/not-a-link/events/x/resolve", headers=TUNNEL).status_code == 404
    assert client.get("/api/s/not-a-link/events", headers=TUNNEL).status_code == 404
