"""Crowd rules: heightened watch, red-zone and queue alerts, quietest-place tips. Short and synthetic."""
import pytest

from app.analytics.config import load_config
from app.analytics.crowd import CrowdMonitor, level, venue_summary

C = load_config()["crowd"]


def reading(count, status="green", density=None):
    return {"count": count, "status": status, "density_per_m2": density}


def run(mon, zone, ztype, seq, step=2.0):
    out = []
    for i, r in enumerate(seq):
        out += mon.update(i * step, zone, ztype, r)
    return out


def test_red_zone_alerts_after_confirm_and_clears_after_recovery():
    m = CrowdMonitor("c", C)
    ev = run(m, "stage", "walkway", [reading(30, "red", 5.0)] * 6)          # 12 s red, confirm is 6 s
    assert [e["type"] for e in ev] == ["crowd_density_high"]
    assert run(m, "stage", "walkway", [reading(10)] * 8)[0]["type"] == "cleared"


def test_short_red_spike_does_not_alert():
    assert run(CrowdMonitor("c", C), "stage", "walkway", [reading(30, "red")] * 2) == []


def test_queue_at_toilets_alerts_only_when_long_enough():
    m = CrowdMonitor("c", C)
    limit = C["queue_types"]["toilets"]["people"]
    assert run(m, "wc", "toilets", [reading(limit)] * 3) == []                 # 6 s: too short
    ev = run(CrowdMonitor("c", C), "wc", "toilets", [reading(limit + 2)] * 14)  # 28 s: queue_alert_s is 20
    assert [e["type"] for e in ev] == ["queue_overload"] and "steward" in ev[0]["note"]


def test_same_queue_size_in_a_walkway_never_alerts():
    assert run(CrowdMonitor("c", C), "path", "walkway", [reading(40)] * 20) == []


def test_heightened_watch_while_amber_then_released():
    m = CrowdMonitor("c", C)
    m.update(0.0, "z", "walkway", reading(8, "amber"))
    assert m.attention(5.0)["zones"] == ["z"] and m.attention(5.0)["level"] == "raised"
    assert m.attention(0.0 + C["watch_hold_s"] + 1) is None


def test_quietest_place_tip():
    rd = lambda zone, n: {"camera": "c", "zone": zone, "zone_type": "toilets", "count": n, "status": "green"}
    cap = C["queue_types"]["toilets"]["people"]
    v = venue_summary([rd("wc north", cap + 3), rd("wc south", 0)], C)
    assert "wc south" in v[0]["suggestion"] and v[0]["places"][0]["level"] == "quiet"
    assert venue_summary([rd("wc north", cap), rd("wc south", cap)], C)[0]["suggestion"] is None
    assert level(0, 4) == "quiet" and level(3, 4) == "busy" and level(4, 4) == "full"
