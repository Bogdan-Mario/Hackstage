"""Phone alert policy: tiers, console-first delay, cooldown, cap and summary. Pure logic, no network."""
from app.analytics.config import load_config
from app.analytics.phone import PhonePolicy, compose, is_simulated

C = {**load_config()["phone_alerts"], "console_first_s": 30}


def ev(i, etype="unattended_bag", cam="bag-1", ts=1000.0, status="new", **kw):
    return {"id": f"e{i}", "type": etype, "camera_id": cam, "zone": None, "ts_alert": ts, "status": status, "note": None, **kw}


def kinds(msgs):
    return [m["kind"] for m in msgs]


def test_only_tier_1_and_2_types_push():
    p = PhonePolicy(C)
    for t in ("queue_overload", "tailgating_suspected", "face_match", "crowd_density_low"):
        assert p.tick([ev(t, etype=t, ts=1950.0)], 2000.0) == []
    assert kinds(p.tick([ev("a", "possible_fall", ts=1950.0), ev("b", "camera_tamper", cam="t", ts=1950.0)], 2000.0)) == ["alert", "alert"]


def test_waits_for_console_then_skips_if_someone_took_it():
    p = PhonePolicy(C)
    assert p.tick([ev(1)], 1010.0) == []                                   # 10 s old: still waiting
    assert kinds(p.tick([ev(1)], 1031.0)) == ["alert"]                     # 31 s old and still new: push
    q = PhonePolicy(C)
    assert q.tick([ev(2)], 1010.0) == []
    assert q.tick([ev(2, status="acknowledged")], 1031.0) == []            # taken at the console: no push, ever
    assert q.tick([ev(2)], 1100.0) == []


def test_one_push_per_event_and_cooldown_per_camera_and_type():
    p = PhonePolicy({**C, "console_first_s": 0})
    assert len(p.tick([ev(1, ts=1000)], 1001.0)) == 1
    assert p.tick([ev(1, ts=1000)], 1002.0) == []                          # same event again
    assert p.tick([ev(2, ts=1010)], 1011.0) == []                          # same camera and type inside 120 s
    assert len(p.tick([ev(3, ts=1010, cam="bag-2")], 1011.0)) == 1         # another camera is fine
    assert len(p.tick([ev(4, ts=1200)], 1201.0)) == 1                      # after the cooldown


def test_cap_then_one_summary_push():
    p = PhonePolicy({**C, "console_first_s": 0, "cooldown_s": 0})
    first = p.tick([ev(i, ts=1000 + i) for i in range(5)], 1010.0)
    assert kinds(first) == ["alert"] * 5
    over = p.tick([ev(i, ts=1020 + i - 10) for i in range(10, 14)], 1030.0)   # 4 more inside the window
    assert kinds(over) == ["summary"] and over[0]["n"] == 4
    assert compose(over[0])[1] == "4 more alerts waiting. Open the console."
    assert p.tick([ev(99, ts=1040)], 1041.0) == []                         # still capped, summary not repeated


def test_simulated_and_old_events_never_push_and_text_has_no_identity():
    p = PhonePolicy({**C, "console_first_s": 0})
    assert is_simulated({"id": "evt-sim-1"}) and is_simulated({"id": "x", "note": "simulated for demo"})
    assert p.tick([{**ev(1), "id": "evt-sim-1"}, ev(2, ts=100.0)], 2000.0) == []   # simulated; 1900 s old
    title, body = compose({"kind": "alert", "event": ev(3, zone="gate", ts=1000.0)})
    assert title == "Bag left alone" and "gate (bag-1)" in body and "person" not in body.lower()
