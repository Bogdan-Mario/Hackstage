"""Pages, phone-app files and settings the UI depends on."""
import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.api as api
from app.config import Config
from app.service import Hub


class FakeEngine:
    def analyze(self, frame):
        return []


@pytest.fixture()
def client(tmp_path):
    api.app.state.hub = Hub(Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "s")), engine=FakeEngine())
    with TestClient(api.app) as c:
        yield c


def test_health_tells_the_pages_the_festival_name(client, monkeypatch):
    assert client.get("/api/health").json()["festival"] == api.FESTIVAL
    monkeypatch.setattr(api, "FESTIVAL", "Sea Sound")
    assert client.get("/api/health").json()["festival"] == "Sea Sound"


def test_manifest_and_icons_for_add_to_home_screen(client):
    r = client.get("/static/manifest.webmanifest")
    assert r.status_code == 200
    m = json.loads(r.text)
    assert m["short_name"] == "V.A.L.I." and m["display"] == "standalone"
    assert "start_url" not in m      # a staff phone must open its own /s/<token> page, not the console
    for icon in m["icons"]:
        assert client.get(icon["src"]).status_code == 200
    for page in ("staff.html", "phone.html"):
        html = Path("static", page).read_text()
        assert 'rel="manifest"' in html and 'rel="apple-touch-icon"' in html


def test_service_worker_opens_the_link_of_the_message():
    sw = Path("static/sw.js").read_text()
    assert "navigate(url)" in sw and "Festival friends" not in sw


def test_missing_optional_demo_clip_is_skipped_with_a_note(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("HS_DEMO", "1")
    monkeypatch.setenv("HS_DEMO_WATCHLIST", "data/does-not-exist")
    monkeypatch.setenv("HS_DEMO_VIDEO", "data/does-not-exist.mp4")
    monkeypatch.setenv("HS_DEMO_EXTRA", "bag-x=data/bags/none.avi")
    hub = Hub(Config(db_path=str(tmp_path / "t.db"), snapshot_dir=str(tmp_path / "s")), engine=FakeEngine())
    api.app.state.hub = hub
    with caplog.at_level(logging.INFO, logger="vali"), TestClient(api.app):
        assert "bag-x" not in hub.cameras
    assert any("bag-x skipped" in r.getMessage() for r in caplog.records)


def test_venues_page_sends_the_console_token():
    html = Path("static/venues.html").read_text()
    assert "x-token" in html and "hs_token" in html and "capacity > 0" in html
