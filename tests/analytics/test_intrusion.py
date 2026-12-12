"""Restricted-area watcher on synthetic person boxes. One case per rule."""
from datetime import datetime

from app.analytics.config import load_config
from app.analytics.intrusion import IntrusionWatch, active_now
from app.analytics.objects import Det

W, H = 1000, 800
AREA = {"name": "backstage", "polygon": [[0.5, 0.5], [1.0, 0.5], [1.0, 1.0], [0.5, 1.0]]}   # lower-right quarter


def person(feet_x, feet_y, score=0.9):
    return Det(0, score, (feet_x - 30, feet_y - 150, 60, 150))


def watch(**area):
    return IntrusionWatch(load_config(), "cam", [{**AREA, **area}])


def run(w, path, step=0.25, now=None):
    ev, t = [], 0.0
    for p in path:
        ev += w.update(t, [p] if p else [], [], (W, H), now)
        t += step
    return ev


def types(ev):
    return [e["type"] for e in ev]


def test_person_inside_the_area_raises_one_alert():
    ev = run(watch(), [person(750, 700)] * 12)
    assert types(ev) == ["restricted_area_entry"] and ev[0]["zone"] == "backstage"


def test_person_outside_the_area_raises_nothing():
    assert run(watch(), [person(200, 700)] * 20) == []


def test_clipping_the_corner_for_a_moment_is_ignored():
    path = [person(200, 700)] * 4 + [person(520, 520)] * 2 + [person(200, 700)] * 8
    assert run(watch(), path) == []


def test_leaving_clears_the_alert():
    path = [person(750, 700)] * 10 + [person(200, 700)] * 14
    assert types(run(watch(), path)) == ["restricted_area_entry", "cleared"]


def test_disappearing_from_view_clears_the_alert():
    path = [person(750, 700)] * 10 + [None] * 16
    assert types(run(watch(), path)) == ["restricted_area_entry", "cleared"]


def test_area_with_hours_is_quiet_outside_them():
    w = watch(hours="22:00-06:00")
    assert run(w, [person(750, 700)] * 12, now=datetime(2026, 12, 12, 15, 0)) == []
    assert types(run(watch(hours="22:00-06:00"), [person(750, 700)] * 12, now=datetime(2026, 12, 12, 23, 30))) == ["restricted_area_entry"]


def test_hours_wrap_past_midnight():
    assert active_now("22:00-06:00", datetime(2026, 1, 1, 2, 0)) and not active_now("22:00-06:00", datetime(2026, 1, 1, 12, 0))
    assert active_now(None, datetime(2026, 1, 1, 12, 0))
