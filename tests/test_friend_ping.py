"""Friend ping: same-group only, consent per request, area names only, limits, mute, expiry, and public exposure."""
import time

import pytest
from fastapi.testclient import TestClient

import app.api as api
from app import friendping as fp
from app.config import Config
from app.service import Hub

TUNNEL = {"cf-connecting-ip": "203.0.113.9", "host": "demo.trycloudflare.com"}


class FakeEngine:
    def analyze(self, frame):
        return []


@pytest.fixture()
def world(tmp_path, monkeypatch):
    pushes = []
    import app.notify as notify
    monkeypatch.setattr(notify, "_webpush", lambda sub, title, body, url=None, tag=None: pushes.append((sub, title, body, url, tag)) or "sent")
    hub = Hub(Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "s")), engine=FakeEngine())
    api.app.state.hub = hub
    hub.db.create_group("g1", "Sunset Squad", [
        {"id": "a", "name": "Alex", "person_id": None, "token": "tok-a", "photo": None},
        {"id": "b", "name": "Sam", "person_id": None, "token": "tok-b", "photo": None}])
    hub.db.create_group("g2", "Other group", [{"id": "z", "name": "Zed", "person_id": None, "token": "tok-z", "photo": None}])
    hub.db.set_push_sub("tok-b", '{"endpoint": "https://push.example/b"}')
    hub.db.set_push_sub("tok-a", '{"endpoint": "https://push.example/a"}')
    with TestClient(api.app) as c:
        yield c, hub, pushes


def feed(c, tok):
    return c.get(f"/api/m/{tok}", headers=TUNNEL).json()


def test_full_flow_ping_buzz_answer_with_an_area_name_only(world):
    c, hub, pushes = world
    me = feed(c, "tok-a")
    assert [f["name"] for f in me["friends"]] == ["Sam"] and "token" not in str(me["friends"])       # mates by id, never tokens
    r = c.post("/api/m/tok-a/ping", json={"to": "b"}, headers=TUNNEL)
    assert r.status_code == 201 and r.json()["pushed"] == "sent"
    assert pushes[-1][1] == "Alex is looking for you" and pushes[-1][3].startswith("/m/tok-b?ping=")      # Sam's phone buzzes
    inc = feed(c, "tok-b")["incoming"]
    assert inc[0]["from"] == "Alex" and inc[0]["status"] == "sent"
    assert c.post(f"/api/m/tok-b/ping/{inc[0]['id']}/answer", json={"answer": "Beach bar"}, headers=TUNNEL).status_code == 200
    assert pushes[-1][1] == "Found your friend" and pushes[-1][2] == "Sam is near Beach bar."          # Alex hears back
    out = feed(c, "tok-a")["outgoing"][0]
    assert out["status"] == "answered" and out["text"] == "Sam is near Beach bar."
    assert "lat" not in str(out) and "gps" not in str(out).lower()                                      # an area name, nothing more


def test_only_group_mates_and_only_the_pinged_friend_can_answer(world):
    c, hub, _ = world
    assert c.post("/api/m/tok-a/ping", json={"to": "z"}, headers=TUNNEL).status_code == 404             # other group
    assert c.post("/api/m/tok-a/ping", json={"to": "a"}, headers=TUNNEL).status_code == 404             # yourself is not a mate
    assert c.post("/api/m/nope/ping", json={"to": "b"}, headers=TUNNEL).status_code == 404
    pid = c.post("/api/m/tok-a/ping", json={"to": "b"}, headers=TUNNEL).json()["id"]
    assert c.post(f"/api/m/tok-a/ping/{pid}/answer", json={"answer": "Main stage"}, headers=TUNNEL).status_code == 404   # the asker cannot answer
    assert c.post(f"/api/m/tok-z/ping/{pid}/answer", json={"answer": "Main stage"}, headers=TUNNEL).status_code == 404   # a stranger cannot
    assert c.post(f"/api/m/tok-b/ping/{pid}/answer", json={"answer": "somewhere secret"}, headers=TUNNEL).status_code == 422  # fixed list only
    assert c.post(f"/api/m/tok-b/ping/{pid}/answer", json={"answer": "cant_now"}, headers=TUNNEL).status_code == 200
    assert feed(c, "tok-a")["outgoing"][0]["text"] == "Sam is not able to talk right now."


def test_cooldown_cap_and_mute_protect_against_harassment(world):
    c, hub, _ = world
    assert c.post("/api/m/tok-a/ping", json={"to": "b"}, headers=TUNNEL).status_code == 201
    assert c.post("/api/m/tok-a/ping", json={"to": "b"}, headers=TUNNEL).status_code == 429            # pair cooldown
    cfg = {"pair_cooldown_s": 0, "person_max": 2, "person_window_s": 600}
    hub.db.add_ping("p2", "g1", "a", "b")
    assert "lot of pings" in fp.check_limits(hub.db, cfg, "a", "b")                                    # per-person cap
    assert fp.check_limits(hub.db, cfg, "b", "a") is None                                              # the other direction is free
    assert c.post("/api/m/tok-b/mute-pings", json={"mute": True}, headers=TUNNEL).json()["mute_pings"] is True
    hub.db.purge_pings(time.time() + 1)
    r = c.post("/api/m/tok-a/ping", json={"to": "b"}, headers=TUNNEL)
    assert r.status_code == 409 and "not taking pings" in r.json()["detail"]


def test_pings_expire_and_the_friend_pages_are_reachable_through_the_tunnel_only(world):
    c, hub, _ = world
    cfg = api.ANALYTICS["friend_ping"]
    hub.db.add_ping("old", "g1", "a", "b")
    hub.db._q("UPDATE pings SET ts=? WHERE id='old'", (time.time() - cfg["expire_s"] - 5,))
    assert feed(c, "tok-b")["incoming"] == []                                                          # expired: not shown
    assert c.post("/api/m/tok-b/ping/old/answer", json={"answer": "Main stage"}, headers=TUNNEL).status_code == 404
    assert hub.db.purge_pings(time.time()) == 1
    assert c.get("/m/tok-a", headers=TUNNEL).status_code == 200
    assert c.get("/api/persons", headers=TUNNEL).status_code == 404                                    # the rest stays closed
