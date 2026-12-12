"""State-machine tests on synthetic keypoint sequences, including every false-positive scenario in the design doc."""
import numpy as np
import pytest

from app.analytics.config import load_config
from app.analytics.fall import FallDetector, Obs

CFG = load_config()
DT = 1 / 8          # 8 analysed frames per second
H = 160.0           # person height in pixels
RNG = np.random.default_rng(7)


def kp_for(pose: str, cx: float, foot: float, jitter: float = 1.0) -> tuple[np.ndarray, tuple]:
    """COCO-17 keypoints (x, y, conf) and bbox (x, y, w, h) for a person of height H standing/lying at (cx, foot)."""
    k = np.zeros((17, 3)); k[:, 2] = 0.9
    def put(idx, x, y):
        for i in idx:
            k[i, 0], k[i, 1] = x, y
    if pose == "upright":
        put([0, 1, 2, 3, 4], cx, foot - 0.93 * H); put([5, 6], cx, foot - 0.82 * H); put([11, 12], cx, foot - 0.52 * H)
        put([13, 14], cx, foot - 0.27 * H); put([15, 16], cx, foot)
        bbox = (cx - 0.15 * H, foot - H, 0.3 * H, H)
    elif pose == "bending":          # torso 80 degrees from vertical but hips still at standing height
        put([5, 6], cx + 0.30 * H, foot - 0.62 * H); put([11, 12], cx + 0.03 * H, foot - 0.52 * H)
        put([13, 14], cx, foot - 0.27 * H); put([15, 16], cx, foot); put([0, 1, 2, 3, 4], cx + 0.4 * H, foot - 0.55 * H)
        bbox = (cx - 0.1 * H, foot - 0.7 * H, 0.6 * H, 0.7 * H)
    elif pose == "sitting":          # sitting on the ground, legs forward
        put([5, 6], cx, foot - 0.45 * H); put([11, 12], cx, foot - 0.12 * H); put([13, 14], cx + 0.2 * H, foot - 0.1 * H)
        put([15, 16], cx + 0.4 * H, foot - 0.03 * H); put([0, 1, 2, 3, 4], cx, foot - 0.55 * H)
        bbox = (cx - 0.15 * H, foot - 0.6 * H, 0.7 * H, 0.6 * H)
    elif pose == "crouching":        # crouching, kneeling, tying shoes: torso upright, hips low, ankles under
        put([5, 6], cx, foot - 0.55 * H); put([11, 12], cx, foot - 0.27 * H); put([13, 14], cx + 0.1 * H, foot - 0.18 * H)
        put([15, 16], cx, foot); put([0, 1, 2, 3, 4], cx, foot - 0.65 * H)
        bbox = (cx - 0.15 * H, foot - 0.7 * H, 0.4 * H, 0.7 * H)
    elif pose == "down":
        put([5, 6], cx - 0.15 * H, foot - 0.08 * H); put([11, 12], cx + 0.15 * H, foot - 0.08 * H)
        put([13, 14], cx + 0.3 * H, foot - 0.08 * H); put([15, 16], cx + 0.45 * H, foot - 0.06 * H)
        put([0, 1, 2, 3, 4], cx - 0.3 * H, foot - 0.09 * H)
        bbox = (cx - 0.35 * H, foot - 0.2 * H, 0.9 * H, 0.2 * H)
    else:
        raise ValueError(pose)
    k[:, :2] += RNG.normal(0, jitter, (17, 2))
    return k, bbox


def person(tid, segments, x0=300.0, foot=400.0):
    """segments: list of (seconds, pose, vx pixels per second). Returns [(t, Obs)] at DT spacing."""
    out, t, x = [], 0.0, x0
    for dur, pose, vx in segments:
        for _ in range(int(round(dur / DT))):
            kp, bbox = kp_for(pose, x, foot)
            out.append((round(t, 4), Obs(tid, t, bbox, kp)))
            t += DT; x += vx * DT
    return out


def run(people, zone=("walkway-north", "walkway"), cfg=CFG):
    """Feed all people frame by frame; returns the list of emitted events."""
    zname, ztype = zone
    rule = cfg["zone_types"][ztype]
    det = FallDetector(cfg, "cam-test")
    frames: dict[float, list[Obs]] = {}
    for seq in people:
        for t, o in seq:
            frames.setdefault(t, []).append(o)
    events = []
    for t in sorted(frames):
        events += det.update(t, frames[t], lambda o: (zname, ztype, rule))
    return events


def kinds(events):
    return [e["type"] for e in events]


# ---- true positives ---------------------------------------------------------------------------------------------
def test_fall_then_still_on_walkway_raises_possible_fall_then_down_still():
    ev = run([person(1, [(3, "upright", 0), (14, "down", 0)])])
    assert kinds(ev) == ["possible_fall", "person_down_still"]
    down_start = 3.0
    assert 2.0 <= ev[0]["ts_alert"] - down_start <= 4.0                    # confirm_s plus smoothing lag
    assert 8.0 <= ev[1]["ts_alert"] - down_start <= 8.0 + 3.0 + 1.0       # T = 8 s, alert within T + 3 s of going still
    assert ev[1]["camera_id"] == "cam-test" and ev[1]["zone"] == "walkway-north" and ev[1]["track_id"] == 1
    assert 0.0 < ev[1]["confidence"] <= 1.0 and len(ev[1]["bbox"]) == 4


def test_person_already_down_on_walkway_still_alerts_after_T():
    ev = run([person(1, [(14, "down", 0)])])
    assert kinds(ev) == ["person_down_still"]


def test_getting_up_after_alert_clears_it():
    ev = run([person(1, [(3, "upright", 0), (12, "down", 0), (4, "upright", 0)])])
    assert kinds(ev) == ["possible_fall", "person_down_still", "cleared", "cleared"]
    assert {e["clears"] for e in ev if e["type"] == "cleared"} == {e["event_id"] for e in ev[:2]}


# ---- cancellation -----------------------------------------------------------------------------------------------
def test_standing_up_inside_the_window_cancels_without_a_down_still_alert():
    ev = run([person(1, [(3, "upright", 0), (5, "down", 0), (6, "upright", 0)])])
    assert "person_down_still" not in kinds(ev)


def test_being_carried_away_cancels():
    ev = run([person(1, [(3, "upright", 0), (5, "down", 0), (6, "down", 90)])])
    assert "person_down_still" not in kinds(ev)


# ---- known false positives: none of these may alert ---------------------------------------------------------------
@pytest.mark.parametrize("pose", ["sitting", "crouching"])
def test_groups_sitting_or_crouching_never_alert(pose):
    ev = run([person(i, [(3, "upright", 0), (60, pose, 0)], x0=200 + 120 * i) for i in range(4)])
    assert ev == []


def test_crowd_surfing_never_alerts():
    surfer = person(1, [(3, "upright", 0), (20, "down", 110)], x0=100)
    crowd = [person(10 + i, [(23, "upright", 0)], x0=250 + 70 * i) for i in range(5)]
    assert run([surfer] + crowd) == []


def test_dancing_never_alerts():
    segs = [(0.5, "upright", 120), (0.5, "upright", -120)] * 20
    assert run([person(1, segs, x0=300)]) == []


def test_bending_over_to_pick_something_up_never_alerts():
    assert run([person(1, [(3, "upright", 0), (4, "bending", 0), (3, "upright", 0)])]) == []


def test_photographer_kneeling_for_a_long_time_never_alerts():
    assert run([person(1, [(3, "upright", 0), (40, "crouching", 0)])]) == []


# ---- zone rules -------------------------------------------------------------------------------------------------
def test_sleeping_on_the_grass_in_a_lawn_zone_never_alerts():
    slow_lie_down = [(5, "upright", 0), (4, "sitting", 0), (120, "down", 0)]          # no rapid drop
    assert run([person(1, slow_lie_down)], zone=("lawn-a", "lawn")) == []


def test_rapid_drop_on_the_beach_alerts_after_20s_only_with_bystanders_reacting():
    faller = person(1, [(3, "upright", 0), (30, "down", 0)], x0=300)
    watchers = [person(2, [(2.5, "upright", 40), (31, "crouching", 0)], x0=170), person(3, [(33.5, "upright", 0)], x0=430)]
    ev = run([faller] + watchers, zone=("beach-1", "beach"))
    down = [e for e in ev if e["type"] == "person_down_still"]
    assert len(down) == 1 and 20.0 <= down[0]["ts_alert"] - 3.0 <= 26.0
    alone = run([faller], zone=("beach-1", "beach"))
    assert alone == []                                                                 # nobody reacts: treated as lying down


def test_stage_front_is_never_analysed_for_falls():
    assert run([person(1, [(3, "upright", 0), (30, "down", 0)])], zone=("stage-front", "stage_front")) == []


# ---- robustness -------------------------------------------------------------------------------------------------
def test_one_alert_per_fall_and_dedupe_window():
    ev = run([person(1, [(3, "upright", 0), (40, "down", 0)])])
    assert kinds(ev).count("person_down_still") == 1 and kinds(ev).count("possible_fall") == 1


def test_a_track_that_disappears_while_down_is_forgotten_without_error():
    seq = person(1, [(3, "upright", 0), (4, "down", 0)])
    det = FallDetector(CFG, "cam-test")
    rule = CFG["zone_types"]["walkway"]
    for t, o in seq:
        det.update(t, [o], lambda o: ("w", "walkway", rule))
    ev = det.update(seq[-1][0] + 10, [], lambda o: ("w", "walkway", rule))   # still held as down
    assert {e["type"] for e in ev} <= {"possible_fall", "person_down_still"}
    assert det.update(seq[-1][0] + 30, [], lambda o: ("w", "walkway", rule)) == []   # held no longer than down_hold_s
    assert det._tracks == {}


def test_missing_keypoints_are_skipped():
    kp, bbox = kp_for("upright", 300, 400)
    kp[:, 2] = 0.0
    det = FallDetector(CFG, "cam-test")
    rule = CFG["zone_types"]["walkway"]
    assert det.update(0.0, [Obs(1, 0.0, bbox, kp)], lambda o: ("w", "walkway", rule)) == []
