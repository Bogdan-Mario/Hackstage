"""Unattended-bag watcher on synthetic boxes (no model, no video). Keep it short: one case per rule."""
from app.analytics.bags import BagWatch
from app.analytics.config import load_config
from app.analytics.objects import Det

BAG = (400, 300, 40, 30)          # x, y, w, h


def bag(box=BAG, score=0.8):
    return Det(28, score, box)


def person(x, h=150):
    return Det(0, 0.9, (x, 200, h / 3, h))      # feet at y = 200 + h


def run(watch, seconds, people_at=lambda t: [], bag_at=lambda t: [bag()], step=0.5, start=0.0):
    events, t = [], start
    while t < start + seconds:
        events += watch.update(t, people_at(t), bag_at(t))
        t += step
    return events


def watcher(unattended_s=20):
    return BagWatch(load_config(), "cam", unattended_s)


def types(events):
    return [e["type"] for e in events]


def test_bag_left_alone_raises_one_alert():
    ev = run(watcher(), 40)
    assert types(ev) == ["unattended_bag"]
    assert 19 <= ev[0]["duration_s"] <= 21 and ev[0]["object"] == "suitcase"


def test_owner_who_stays_close_means_no_alert():
    near = lambda t: [person(380)]
    assert run(watcher(), 60, people_at=near) == []


def test_someone_just_walking_past_does_not_count_as_attending():
    walker = lambda t: [person(100 + 25 * t)] if t < 24 else []        # crosses the bag area in a few seconds
    assert "unattended_bag" in types(run(watcher(), 60, people_at=walker))


def test_picking_the_bag_up_clears_the_alert():
    w = watcher()
    ev = run(w, 30)
    ev += run(w, 12, bag_at=lambda t: [], start=30)
    assert types(ev) == ["unattended_bag", "cleared"]
    assert ev[1]["clears"] == ev[0]["event_id"]


def test_owner_returning_clears_the_alert():
    w = watcher()
    ev = run(w, 30)
    ev += run(w, 12, people_at=lambda t: [person(380)], start=30)
    assert types(ev) == ["unattended_bag", "cleared"]


def test_a_bag_that_keeps_moving_is_being_carried():
    moving = lambda t: [bag((400 + 20 * t, 300, 40, 30))]
    assert run(watcher(), 60, bag_at=moving) == []


def test_low_confidence_boxes_are_ignored():
    assert run(watcher(), 60, bag_at=lambda t: [bag(score=0.1)]) == []
