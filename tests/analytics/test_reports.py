"""Problem reports from phones: categories, merging, abuse limits, public exposure, phone alert tiers."""
import pytest
from fastapi.testclient import TestClient

import app.api as api
from app.analytics.config import load_config
from app.analytics.phone import PhonePolicy
from app.analytics.reports import ReportLimiter, clean_note, count_in
from app.config import Config
from app.service import Hub

CFG = load_config()
TUNNEL = {"cf-connecting-ip": "203.0.113.9", "host": "demo.trycloudflare.com"}


class FakeEngine:
    def analyze(self, frame):
        return []


@pytest.fixture()
def client(tmp_path):
    api.app.state.hub = Hub(Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "s")), engine=FakeEngine())
    api._LIMITER.by_client.clear(); api._LIMITER.all.clear()
    with TestClient(api.app) as c:
        yield c


def post(client, ip="203.0.113.9", **kw):
    body = {"category": "medical", "zone": "Main stage", "note": "near the left speaker", **kw}
    return client.post("/api/report", json=body, headers={"cf-connecting-ip": ip, "host": "demo.trycloudflare.com"})


def test_report_creates_one_event_with_the_right_type_zone_and_cleaned_note(client):
    r = post(client, note="  help <b>now</b>\x00 ")
    assert r.status_code == 201 and r.json()["merged"] is False
    e = client.get("/api/events").json()[0]
    assert e["type"] == "report_medical" and e["zone"] == "Main stage" and e["camera_id"] == "phone-report"
    assert e["title"].startswith("Medical help requested") and "<" not in e["note"] and "\x00" not in e["note"]
    assert e["dispatch_label"] == "Dispatch medic" and e["snapshot"] is None


def test_same_report_in_the_same_zone_is_counted_not_repeated(client):
    post(client, ip="1.1.1.1"); post(client, ip="2.2.2.2"); r = post(client, ip="3.3.3.3")
    assert r.json() == {"ok": True, "merged": True, "reports": 3}
    events = client.get("/api/events").json()
    assert len(events) == 1 and events[0]["note"].startswith("3 reports from guests.") and "left speaker" in events[0]["note"]
    assert len(client.get("/api/events", params={"status": "open"}).json()) == 1
    post(client, zone="Gate A")                                                              # another zone: a new event
    assert len(client.get("/api/events").json()) == 2


def test_unknown_category_or_zone_and_the_honeypot_store_nothing(client):
    assert post(client, category="hack").status_code == 422 and post(client, zone="Moon").status_code == 422
    assert post(client, website="http://spam.example").json() == {"ok": True, "merged": False}
    assert client.get("/api/events").json() == []


def test_rate_limit_per_phone_and_overall(client):
    assert [post(client, zone=z).status_code for z in ("Main stage", "Gate A", "Camping", "Info Point")] == [201, 201, 201, 429]
    assert post(client, ip="9.9.9.9", zone="Beach bar").status_code == 201                  # another phone is unaffected
    lim = ReportLimiter(3, 600, 4)
    assert [lim.allow(f"ip{i}", now=0.0) for i in range(5)] == [True, True, True, True, False]   # overall cap
    assert lim.allow("ip0", now=700.0) is True                                              # the window slides


def test_only_the_report_page_and_its_endpoints_are_public_through_the_tunnel(client):
    assert client.get("/report", headers=TUNNEL).status_code == 200
    assert client.get("/api/report/options", headers=TUNNEL).json()["categories"][0]["id"] == "medical"
    for url in ("/api/events", "/api/persons", "/", "/api/audit"):
        assert client.get(url, headers=TUNNEL).status_code == 404


def test_reports_can_buzz_a_phone_by_the_agreed_tiers_but_only_if_nobody_took_them():
    p = PhonePolicy({**CFG["phone_alerts"], "console_first_s": 0})
    ev = lambda i, t: {"id": f"r{i}", "type": t, "camera_id": "phone-report", "zone": "Main stage", "ts_alert": 1990.0, "status": "new", "note": None}
    assert [m["kind"] for m in p.tick([ev(1, "report_medical"), ev(2, "report_fire"), ev(3, "report_lost_child")], 2000.0)] == ["alert"] * 3
    assert count_in("3 reports from guests.") == 3 and clean_note("a\nb" + "x" * 300, 120).startswith("a b") and len(clean_note("x" * 300, 120)) == 120
