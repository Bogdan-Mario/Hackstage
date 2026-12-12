"""Fight and dangerous-object watchers on synthetic poses and boxes."""
import numpy as np

from app.analytics.config import load_config
from app.analytics.fall import Obs
from app.analytics.objects import Det
from app.analytics.threat import ViolenceWatch, WeaponWatch

CFG = load_config()


def person(tid, x, wrist_dx=0.0, wrist_dy=0.0, h=300.0):
    """A standing person at x; the right wrist is offset from the shoulder by (wrist_dx, wrist_dy) pixels."""
    kp = np.zeros((17, 3))
    kp[:, 2] = 0.9
    kp[:, 0], kp[:, 1] = x, 140.0                       # every keypoint travels with the body unless set below
    kp[5] = (x - 20, 100, 0.9); kp[6] = (x + 20, 100, 0.9)
    kp[11] = (x - 15, 190, 0.9); kp[12] = (x + 15, 190, 0.9)
    kp[9] = (x - 30, 150, 0.9)
    kp[10] = (x + 30 + wrist_dx, 150 + wrist_dy, 0.9)
    return Obs(tid, 0.0, (x - 40, 60, 80, h), kp)


def run_fight(punch_per_s, steps=24, gap=90):
    w, events, t = ViolenceWatch(CFG, "cam"), [], 0.0
    for k in range(steps):
        t = k * 0.25
        out = (k % 2) * 90 if punch_per_s else 0           # wrist jumps toward the other person every other step
        a = person(1, 100, wrist_dx=out)
        b = person(2, 100 + gap)
        events += w.update(t, [a, b])
    return events


def test_repeated_fast_strikes_toward_a_nearby_person_raise_one_event():
    ev = run_fight(True)
    assert len(ev) == 1 and ev[0]["type"] == "violence_suspected"


def test_standing_close_together_is_quiet():
    assert run_fight(False) == []


def test_fast_arms_far_from_anyone_are_quiet():
    assert run_fight(True, gap=900) == []


def test_knife_next_to_a_person_alerts_after_confirm_time():
    w, ev = WeaponWatch(CFG, "cam"), []
    p = Det(0, 0.9, (100, 50, 80, 300))
    k = Det(43, 0.8, (150, 200, 30, 12))
    for i in range(20):
        ev += w.update(i * 0.25, [p, k], [p])
    assert len(ev) == 1 and ev[0]["object"] == "knife"


def test_knife_alone_or_a_brief_flicker_is_ignored():
    w, ev = WeaponWatch(CFG, "cam"), []
    k = Det(43, 0.8, (150, 200, 30, 12))
    for i in range(20):
        ev += w.update(i * 0.25, [k], [])
    p = Det(0, 0.9, (100, 50, 80, 300))
    w2 = WeaponWatch(CFG, "cam")
    ev += w2.update(0.0, [p, k], [p]) + w2.update(0.25, [p], [p])
    assert ev == []


def test_two_people_walking_fast_together_are_not_a_fight():
    """Whole-body movement moves the wrists too; only arm motion relative to the body counts."""
    w, events = ViolenceWatch(CFG, "cam"), []
    for k in range(24):
        x = 100 + k * 40                       # 160 px per second: the whole body, wrists included, moves toward the other
        events += w.update(k * 0.25, [person(1, x), person(2, x + 90)])
    assert events == []
