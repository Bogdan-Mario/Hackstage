import numpy as np

from app.config import Config
from app.engine import Face
from app.matcher import Category, Person, Watchlist
from app.pipeline import CameraPipeline


def unit(seed):
    v = np.random.default_rng(seed).normal(size=512).astype(np.float32)
    return v / np.linalg.norm(v)


def face(emb, x=100):
    return Face((x, 100, x + 80, 180), 0.9, 100.0, emb)


FRAME = np.zeros((400, 400, 3), np.uint8)


def setup():
    wl = Watchlist(Config())
    wl.add(Person("p1", "SUSPECT-01", Category.SUSPECT, "C1", [unit(1)]))
    alerts = []
    return CameraPipeline("cam", wl, alerts.append, Config()), alerts


def test_single_sighting_does_not_alert():
    pipe, alerts = setup()
    pipe.process(FRAME, [face(unit(1))])
    assert alerts == []


def test_consistent_sightings_alert_once():
    pipe, alerts = setup()
    for i in range(6):
        pipe.process(FRAME, [face(unit(1), x=100 + i * 3)])
    assert len(alerts) == 1
    assert alerts[0].match.name == "SUSPECT-01" and alerts[0].snapshot_jpg


def test_bystander_never_alerts():
    pipe, alerts = setup()
    for i in range(20):
        pipe.process(FRAME, [face(unit(500))])
    assert alerts == []


def test_cooldown_blocks_repeat_for_new_track():
    pipe, alerts = setup()
    for i in range(4):
        pipe.process(FRAME, [face(unit(1))])
    for _ in range(40):          # person leaves: track expires
        pipe.process(FRAME, [])
    for i in range(4):           # returns as a new track within cooldown
        pipe.process(FRAME, [face(unit(1))])
    assert len(alerts) == 1
