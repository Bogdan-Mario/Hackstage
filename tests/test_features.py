"""Last-seen trail, shift handover report, and dispatch to the nearest free steward."""
import json
import time

import pytest
from fastapi.testclient import TestClient

import app.api as api
import app.notify as notify
from app import site as site_mod
from app.analytics import events as ev_mod
from app.analytics.config import load_config
from app.config import Config
from app.handover import build_handover, percentile
from app.matcher import Category, Person
from app.service import Hub

CFG = load_config()
SITE = site_mod.load_site()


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


def add_person(hub, pid="p1", name="MISSING-01"):
    import numpy as np
    hub.watchlist.add(Person(pid, name, Category.MISSING, "C7", [np.ones(512, np.float32) / np.sqrt(512)]))


def sighting(hub, aid, ts, camera, status="pending", pid="p1"):
    hub.db.save_alert(dict(id=aid, ts=ts, camera=camera, person_id=pid, name="MISSING-01", category="missing",
                           case_id="C7", score=0.7, confidence="high", snapshot=None))
    if status != "pending":
        hub.db.review_alert(aid, status, "op1")


def event(hub, eid, etype="person_down_still", cam="room-1", t=None, track=1, zone="walkway"):
    t = t or time.time()
    return ev_mod.ingest(hub.db, CFG, {"event_id": eid, "type": etype, "camera_id": cam, "zone": zone, "zone_type": "walkway",
                                       "ts_start": t - 8, "ts_alert": t, "duration_s": 8.0, "confidence": 0.8,
                                       "track_id": track, "bbox": [10 + 200 * track, 20, 30, 40]})


# ---------------------------------------------------------------- trail

def test_trail_orders_sightings_places_them_and_leaves_out_dismissed_ones(client, hub):
    add_person(hub)
    now = time.time()
    sighting(hub, "a1", now - 600, "gate-1", "confirmed")
    sighting(hub, "a2", now - 300, "panic-1", "dismissed")          # "not them": not part of the trail
    sighting(hub, "a3", now - 120, "door-crowd")
    sighting(hub, "a4", now - 60, "unknown-cam")                    # no place on the map, still listed
    sighting(hub, "old", now - 10 * 3600, "gate-1")                 # outside the window
    t = client.get("/api/cases/p1/trail?hours=6").json()
    assert [s["id"] for s in t["sightings"]] == ["a1", "a3", "a4"]
    first, second, third = t["sightings"]
    assert (first["x"], first["y"], first["label"]) == (40, 130, "Main gate")
    assert second["label"] == "Toilets north door" and third["x"] is None and third["label"] == "unknown-cam"
    assert t["map"]["width_m"] == 400 and any(c["id"] == "gate-1" for c in t["cameras"])
    assert any(a["action"] == "view_trail" for a in hub.db.list_audit())
    assert client.get("/api/cases/nobody/trail").status_code == 404


# ---------------------------------------------------------------- handover

def test_percentile():
    assert percentile([], 50) is None
    assert percentile([10], 90) == 10
    assert percentile([10, 20, 30, 40], 50) == 25
    assert percentile([0, 100], 90) == 90


def test_handover_response_times_reasons_open_items_and_outages(hub):
    t0 = time.time() - 3600
    event(hub, "e1", t=t0, track=1)
    hub.db.add_event_action("e1", "acknowledge", "op1", ts=t0 + 30)
    hub.db.add_event_action("e1", "resolve", "op1", ts=t0 + 120)
    hub.db.update_event("e1", status="resolved")
    event(hub, "e2", t=t0 + 10, track=2)
    hub.db.add_event_action("e2", "acknowledge", "phone:Ana", ts=t0 + 70)
    hub.db.add_event_action("e2", "false_alarm", "phone:Ana", reason="dancing", ts=t0 + 130)
    hub.db.update_event("e2", status="false_alarm", reason="dancing")
    event(hub, "e3", etype="unattended_bag", cam="bag-1", t=t0 + 20, track=3)   # still open: handed over
    hub.db.audit("system", "camera_status", "gate-1 reconnecting")
    sighting(hub, "a1", t0 + 5, "gate-1", "confirmed")
    r = build_handover(hub.db, {"p1": {"name": "MISSING-01"}}, t0 - 1, time.time() + 1)
    falls = next(x for x in r["events_by_type"] if x["type"] == "person_down_still")
    assert falls["total"] == 2 and falls["statuses"] == {"resolved": 1, "false_alarm": 1}
    assert falls["time_to_first_response"]["median_s"] == 45.0      # 30 s and 60 s
    assert falls["time_to_close"]["median_s"] == 120.0             # 120 s and 120 s
    assert r["false_alarm_reasons"] == {"dancing": 1}
    assert [o["id"] for o in r["open_items"]] == ["e3"] and r["totals"]["open"] == 1
    assert r["camera_outages"] == [{"ts": pytest.approx(time.time(), abs=60), "camera": "gate-1", "status": "reconnecting"}]
    assert r["cases"][0]["name"] == "MISSING-01" and r["cases"][0]["confirmed"] == 1 and r["cases"][0]["reviewed_by"] == ["op1"]
    assert {s["actor"]: s["via"] for s in r["staff"]} == {"op1": "console", "phone:Ana": "phone"}


def test_handover_endpoint_and_page(client, hub):
    event(hub, "e1")
    r = client.get("/api/handover?hours=2")
    assert r.status_code == 200 and r.json()["totals"]["events"] == 1 and r.json()["festival"] == api.FESTIVAL
    page = client.get("/handover?hours=2")
    assert page.status_code == 200 and "Shift handover" in page.text
    assert any(a["action"] == "handover_report" for a in hub.db.list_audit())


def test_an_event_still_open_from_before_the_window_is_handed_over(hub):
    event(hub, "old", t=time.time() - 20 * 3600)
    r = build_handover(hub.db, {}, time.time() - 3600, time.time())
    assert [o["id"] for o in r["open_items"]] == ["old"]


# ---------------------------------------------------------------- dispatch by location

def staff(hub, did, name, post=None, status="available", sub=None):
    hub.db.add_staff_device(did, name, f"tok-{did}")
    if post:
        hub.db.set_staff_post(did, post)
    hub.db.set_staff_status(did, status)
    if sub:
        hub.db.set_staff_sub(f"tok-{did}", json.dumps(sub))


def test_suggestions_put_the_nearest_free_steward_first():
    ev = {"camera_id": "room-1", "zone": "x"}                     # first aid tent (300, 205)
    devices = [{"id": "a", "name": "Ana", "post": "post-gate", "status": "available"},
               {"id": "b", "name": "Bo", "post": "post-medic", "status": "busy"},
               {"id": "c", "name": "Cy", "post": "post-food", "status": "available"},
               {"id": "d", "name": "Di", "post": None, "status": "available"}]
    out = site_mod.suggest_staff(SITE, ev, devices)
    assert [s["name"] for s in out] == ["Cy", "Ana", "Di", "Bo"]   # free by distance, then unknown post, then busy
    assert out[0]["distance_m"] == 135   # (300,205) to (165,215) and out[2]["distance_m"] is None


def test_guest_reports_are_placed_by_their_area():
    place = site_mod.place_of_event(SITE, {"camera_id": "phone-report", "zone": "Food court"})
    assert place == {"x": 180, "y": 200, "label": "Food court"}


def test_dispatch_to_a_phone_assigns_pushes_only_it_and_frees_it_on_resolve(client, hub, monkeypatch):
    staff(hub, "d1", "Ana", "post-medic", sub={"endpoint": "https://push.example/ana"})
    staff(hub, "d2", "Bo", "post-gate", sub={"endpoint": "https://push.example/bo"})
    sent = []
    monkeypatch.setattr(notify, "_webpush", lambda sub, title, body, url=None, tag=None: sent.append((json.loads(sub)["endpoint"], title, url)) or "sent")
    event(hub, "e1", cam="room-1")
    listed = client.get("/api/events?status=open").json()[0]
    assert [s["name"] for s in listed["staff"]][:2] == ["Ana", "Bo"]
    assert client.get("/api/events/e1/suggest").json()["staff"][0]["id"] == "d1"
    r = client.post("/api/events/e1/dispatch", json={"device_id": "d1"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "dispatched" and out["assigned_to"] == "d1" and out["assigned"] == {"id": "d1", "name": "Ana", "push": "sent"}
    assert sent == [("https://push.example/ana", "Assigned to you: Person down and not moving", "/s/tok-d1?e=e1")]
    assert hub.db.staff_by_id("d1")["status"] == "busy"
    assert [a["device_id"] for a in hub.db.event_actions(["e1"]) if a["action"] == "dispatch"] == ["d1"]
    assert client.get("/api/events?status=open").json()[0]["assigned_name"] == "Ana"
    # the phone sees it as its own, accepts, and resolves: the steward is free again
    feed = client.get("/api/s/tok-d1/events").json()["events"]
    assert feed[0]["id"] == "e1" and feed[0]["mine"] and not feed[0]["accepted"]
    assert client.get("/api/s/tok-d2/events").json()["events"][0]["assigned_to"] == "another steward"
    assert client.post("/api/s/tok-d2/events/e1/accept").status_code == 404      # not sent to Bo
    assert client.post("/api/s/tok-d1/events/e1/accept").json() == {"ok": True}
    assert client.get("/api/s/tok-d1/events").json()["events"][0]["accepted"]
    assert client.post("/api/s/tok-d1/events/e1/resolve", json={}).status_code == 200
    assert hub.db.staff_by_id("d1")["status"] == "available"
    acts = [a["action"] for a in hub.db.event_actions(["e1"])]
    assert acts == ["dispatch", "accepted", "resolve"]


def test_dispatch_without_a_phone_still_works_and_unknown_phones_are_refused(client, hub):
    event(hub, "e1")
    assert client.post("/api/events/e1/dispatch", json={"device_id": "nope"}).status_code == 404
    out = client.post("/api/events/e1/dispatch", json={}).json()
    assert out["status"] == "dispatched" and out.get("assigned_to") is None


def test_a_phone_cannot_send_an_event_to_another_phone(client, hub, monkeypatch):
    staff(hub, "d1", "Ana")
    staff(hub, "d2", "Bo")
    monkeypatch.setattr(notify, "_webpush", lambda *a, **k: "sent")
    event(hub, "e1")
    out = client.post("/api/s/tok-d1/events/e1/dispatch", json={"device_id": "d2"}).json()
    assert out["status"] == "dispatched" and out["assigned_to"] is None


def test_staff_phone_sets_its_post_and_status(client, hub):
    staff(hub, "d1", "Ana")
    me = client.get("/api/s/tok-d1").json()
    assert me["post"] is None and me["status"] == "available" and {"id": "post-gate", "label": "Gate A post"} in me["posts"]
    assert client.post("/api/s/tok-d1/post", json={"post": "post-gate"}).status_code == 200
    assert client.post("/api/s/tok-d1/post", json={"post": "nowhere"}).status_code == 422
    assert client.post("/api/s/tok-d1/status", json={"status": "busy"}).status_code == 200
    assert client.post("/api/s/tok-d1/status", json={"status": "asleep"}).status_code == 422
    me = client.get("/api/s/tok-d1").json()
    assert me["post"] == "post-gate" and me["status"] == "busy"
    assert client.post("/api/s/bad/post", json={"post": "post-gate"}).status_code == 404


def test_phone_app_files_pass_the_tunnel_guard(client):
    h = {"cf-connecting-ip": "1.2.3.4"}
    assert client.get("/static/manifest.webmanifest", headers=h).status_code == 200
    assert client.get("/static/vali-icon-192.png", headers=h).status_code == 200
    assert client.get("/static/index.html", headers=h).status_code == 404
    assert client.get("/handover", headers=h).status_code == 404
