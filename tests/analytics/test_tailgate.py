"""Tailgating watcher on synthetic person boxes walking through a door line. One case per rule."""
from app.analytics.config import load_config
from app.analytics.objects import Det
from app.analytics.tailgate import TailgateWatch

W, H = 1000, 800
DOOR = {"name": "door", "line": [[0.0, 0.5], [1.0, 0.5]], "inside": [0.5, 0.95]}     # in = walking downward past y=400


def walker(x, feet_y):
    return Det(0, 0.9, (x - 30, feet_y - 150, 60, 150))


def run(entries, passes=None, seconds=20):
    """entries: list of (start_time, x). Each person walks down from y=300 to y=500 over 2 s. passes: times of accepted passes."""
    w, ev, t = TailgateWatch(load_config(), "cam", DOOR), [], 0.0
    if passes is not None:
        w.register_pass(-100.0)      # marks the feed as connected; far in the past so it matches nothing
    pending = sorted(passes or [])
    while t < seconds:
        while pending and pending[0] <= t:
            w.register_pass(pending.pop(0))
        people = [walker(x, 300 + 100 * (t - s)) for s, x in entries if s <= t < s + 2.0]
        ev += w.update(t, people, None, (W, H))
        t += 0.2
    return ev


def test_one_person_through_the_door_is_fine():
    assert run([(5.0, 300)]) == []


def test_two_people_together_without_pass_data_raise_one_alert():
    ev = run([(5.0, 300), (6.0, 400)])
    assert [e["type"] for e in ev] == ["tailgating_suspected"] and "together" in ev[0]["note"]


def test_two_people_far_apart_in_time_are_fine():
    assert run([(3.0, 300), (12.0, 400)]) == []


def test_two_entries_with_one_accepted_pass_is_tailgating():
    ev = run([(5.0, 300), (6.0, 400)], passes=[4.5])
    assert [e["type"] for e in ev] == ["tailgating_suspected"] and "1 pass" in ev[0]["note"]


def test_two_entries_with_two_accepted_passes_is_fine():
    assert run([(5.0, 300), (6.0, 400)], passes=[4.5, 5.8]) == []


def test_walking_out_is_not_an_entry():
    w, ev = TailgateWatch(load_config(), "cam", DOOR), []
    for i in range(12):
        t = i * 0.2
        ev += w.update(t, [walker(300, 500 - 100 * t), walker(400, 500 - 100 * t)], None, (W, H))
    assert ev == []
