from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

import app.api as api
from app.attributes import check_against_card, clean_attrs, compare_hair, estimate_hair
from app.config import Config
from app.db import Database
from app.matcher import Category, Person
from app.service import Hub

REF = next(Path("data/demo/watchlist/missing").glob("*/0.jpg"), None)  # demo photos, built locally
BBOX = (100, 100, 200, 200)  # a 100 px face box inside a 400x400 frame


def frame_with_hair(bgr):
    """Plain wall, a skin-coloured face, and a band of hair colour just above and across the top of the face."""
    f = np.full((400, 400, 3), (205, 215, 215), np.uint8)       # light wall
    f[100:200, 100:200] = (120, 150, 200)                        # skin (BGR)
    f[60:112, 105:195] = bgr                                     # hair
    return f


@pytest.mark.parametrize("bgr,expected", [((20, 20, 25), "black"), ((70, 150, 215), "blonde"), ((40, 60, 120), "brown")])
def test_estimate_hair_colours(bgr, expected):
    assert estimate_hair(frame_with_hair(bgr), BBOX) == expected


def test_estimate_hair_unknown_for_tiny_face():
    assert estimate_hair(frame_with_hair((20, 20, 25)), (100, 100, 110, 110)) is None


def test_compare_hair_only_flags_clear_contradictions():
    assert compare_hair("black", "black") == "match"
    assert compare_hair("black", "brown") == "match"      # easy to confuse indoors, so not flagged
    assert compare_hair("black", "blonde") == "differs"
    assert compare_hair("grey", "brown") == "differs"
    assert compare_hair("bald", "black") == "unknown"
    assert compare_hair("black", None) == "unknown"


def test_check_against_card_flags_and_marks_unmeasured():
    chk = check_against_card({"hair": "blonde", "height_cm": 180, "eyes": "blue"}, frame_with_hair((20, 20, 25)), BBOX)
    assert chk["hair"] == {"card": "blonde", "seen": "black", "status": "differs"}
    assert chk["height"]["status"] == "not_measured" and chk["eyes"]["status"] == "not_measured"
    assert chk["flag"] == "differs"
    ok = check_against_card({"hair": "black"}, frame_with_hair((20, 20, 25)), BBOX)
    assert ok["flag"] == "ok"
    assert check_against_card({}, frame_with_hair((20, 20, 25)), BBOX) == {}


def test_clean_attrs_validates():
    assert clean_attrs("182", "Black", "") == {"height_cm": 182, "hair": "black"}
    assert clean_attrs("", "", "") == {}
    for bad in (("abc", "", ""), ("20", "", ""), ("", "purple", ""), ("", "", "pink")):
        with pytest.raises(ValueError):
            clean_attrs(*bad)


def test_db_roundtrip_attrs_and_migration(tmp_path):
    import sqlite3
    old = tmp_path / "old.db"                                   # a database made before attrs existed
    c = sqlite3.connect(old)
    c.executescript("CREATE TABLE persons(id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, case_id TEXT NOT NULL,"
                    " embeddings BLOB NOT NULL, n_emb INTEGER NOT NULL, created REAL NOT NULL, thumb BLOB);"
                    "CREATE TABLE alerts(id TEXT PRIMARY KEY, ts REAL NOT NULL, camera TEXT NOT NULL, person_id TEXT NOT NULL,"
                    " name TEXT NOT NULL, category TEXT NOT NULL, case_id TEXT NOT NULL, score REAL NOT NULL,"
                    " confidence TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', snapshot TEXT, reviewed_by TEXT, reviewed_ts REAL);")
    c.commit(); c.close()
    db = Database(str(old))
    emb = np.ones(512, np.float32) / np.sqrt(512)
    db.save_person(Person("p1", "A", Category.MISSING, "C1", [emb], attrs={"hair": "black", "height_cm": 170}))
    db.save_person(Person("p2", "B", Category.SUSPECT, "C2", [emb]))
    got = {p.id: p.attrs for p in db.load_persons()}
    assert got == {"p1": {"hair": "black", "height_cm": 170}, "p2": {}}
    db.save_alert(dict(id="a1", ts=1.0, camera="c", person_id="p1", name="A", category="missing", case_id="C1",
                       score=0.6, confidence="high", snapshot="", attr_check={"hair": {"status": "differs"}, "flag": "differs"}))
    db.save_alert(dict(id="a2", ts=2.0, camera="c", person_id="p2", name="B", category="suspect", case_id="C2",
                       score=0.6, confidence="high", snapshot=""))
    alerts = {a["id"]: a["attr_check"] for a in db.list_alerts()}
    assert alerts["a1"]["flag"] == "differs" and alerts["a2"] is None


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


def test_api_enrol_with_card_fields(client):
    files = [("files", ("p.jpg", REF.read_bytes(), "image/jpeg"))]
    r = client.post("/api/persons", data={"name": "CARD-1", "category": "missing", "height_cm": "182",
                                          "hair": "black", "eyes": "brown"}, files=files)
    assert r.status_code == 201, r.text
    assert r.json()["attrs"] == {"height_cm": 182, "hair": "black", "eyes": "brown"}
    listed = client.get("/api/persons").json()
    assert listed[0]["attrs"]["hair"] == "black"


def test_api_enrol_rejects_bad_card_fields(client):
    files = [("files", ("p.jpg", REF.read_bytes(), "image/jpeg"))]
    for bad in ({"height_cm": "5"}, {"hair": "purple"}, {"eyes": "pink"}, {"height_cm": "tall"}):
        r = client.post("/api/persons", data={"name": "x", "category": "missing", **bad}, files=files)
        assert r.status_code == 422, bad
