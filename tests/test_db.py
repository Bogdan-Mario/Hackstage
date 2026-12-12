import time

import numpy as np

from app.db import Database
from app.matcher import Category, Person


def test_person_roundtrip():
    db = Database(":memory:")
    e = np.random.default_rng(0).normal(size=(2, 512)).astype(np.float32)
    db.save_person(Person("a", "X", Category.MISSING, "C1", list(e)))
    (p,) = db.load_persons()
    assert p.id == "a" and p.category is Category.MISSING and len(p.embeddings) == 2
    assert np.allclose(p.embeddings[1], e[1])
    db.delete_person("a")
    assert db.load_persons() == []


def alert(i, ts):
    return dict(id=f"c-{i}", ts=ts, camera="c", person_id="a", name="X", category="missing",
                case_id="", score=.6, confidence="high", snapshot=f"s{i}.jpg")


def test_review_and_retention():
    db = Database(":memory:")
    db.save_alert(alert(1, time.time() - 1000))
    db.save_alert(alert(2, time.time()))
    r = db.review_alert("c-2", "confirmed", "op1")
    assert r["status"] == "confirmed" and r["reviewed_by"] == "op1"
    assert db.review_alert("nope", "confirmed", "op1") is None
    assert db.purge_alerts_older_than(time.time() - 500) == ["s1.jpg"]
    assert [a["id"] for a in db.list_alerts()] == ["c-2"]
