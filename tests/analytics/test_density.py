import pytest

from app.analytics.config import load_config
from app.analytics.density import AMBER, GREEN, RED, UNCAL, Calibration, StatusTracker, ZoneCounter, point_in_polygon

CFG = load_config()["density"]
# image rectangle 800x400 px  <->  ground rectangle 10 m x 5 m (50 m2), seen head-on
IMG = [(0, 0), (800, 0), (800, 400), (0, 400)]
GND = [(0, 0), (10, 0), (10, 5), (0, 5)]


def test_calibration_maps_pixels_to_metres_and_computes_area():
    cal = Calibration(IMG, GND)
    assert cal.rms_error_m < 1e-3
    (x, y), = cal.to_ground_many([(400, 200)])
    assert (round(x, 2), round(y, 2)) == (5.0, 2.5)
    assert cal.area_m2(IMG) == pytest.approx(50.0, rel=1e-3)
    assert cal.area_m2([(0, 0), (400, 0), (400, 400), (0, 400)]) == pytest.approx(25.0, rel=1e-3)


def test_calibration_needs_four_valid_points():
    with pytest.raises(ValueError):
        Calibration(IMG[:3], GND[:3])
    with pytest.raises(ValueError):
        Calibration([(0, 0), (1, 1), (2, 2), (3, 3)], GND)          # collinear: no valid mapping


def test_point_in_polygon():
    assert point_in_polygon((10, 10), IMG) and not point_in_polygon((900, 10), IMG)


def feed(tracker, counts, start=0.0, step=2.0):
    out, t = [], start
    for n in counts:
        out.append(tracker.add(t, n)); t += step
    return out


def test_density_is_count_over_area():
    zc = ZoneCounter("z", IMG, CFG, Calibration(IMG, GND))
    assert zc.area_m2 == pytest.approx(50.0, rel=1e-3)
    r = zc.update(0.0, [(100, 100)] * 100)                              # 100 people on 50 m2
    assert r["count"] == 100 and r["density_per_m2"] == pytest.approx(2.0) and r["calibrated"]
    assert zc.update(1.0, [(100, 100)]) is None                         # only every update_s


def test_points_outside_the_zone_are_not_counted():
    zc = ZoneCounter("z", [(0, 0), (400, 0), (400, 400), (0, 400)], CFG, area_m2=25.0)
    assert zc.count([(100, 100), (500, 100), (399, 399), (401, 10)]) == 2


def test_uncalibrated_zone_gives_a_count_but_no_density_or_status():
    r = ZoneCounter("z", IMG, CFG).update(0.0, [(10, 10)] * 7)
    assert r["count"] == 7 and r["density_per_m2"] is None and r["status"] == UNCAL and not r["calibrated"]


def test_status_goes_amber_then_red_only_after_consistent_readings():
    t = StatusTracker(CFG, 100.0)                                       # 100 m2: amber at 300 people, red at 450
    rs = feed(t, [100] * 6 + [320] * 20)
    assert rs[5]["status"] == GREEN
    assert rs[-1]["status"] == AMBER
    rs = feed(t, [480] * 20, start=100.0)
    assert rs[-1]["status"] == RED


def test_a_single_spike_does_not_change_the_status():
    t = StatusTracker(CFG, 100.0)
    rs = feed(t, [100] * 10 + [900] + [100] * 10)
    assert {r["status"] for r in rs} == {GREEN}                          # the median ignores one reading


def test_no_flicker_around_a_threshold():
    t = StatusTracker(CFG, 100.0)
    feed(t, [320] * 20)                                                  # amber
    rs = feed(t, [295, 305] * 15, start=100.0)                           # hovers around the 300 line
    assert {r["status"] for r in rs} == {AMBER}


def test_status_drops_back_when_the_crowd_clears_below_the_hysteresis_band():
    t = StatusTracker(CFG, 100.0)
    feed(t, [320] * 20)
    rs = feed(t, [150] * 30, start=100.0)
    assert rs[-1]["status"] == GREEN


def test_trend_is_people_per_minute():
    t = StatusTracker(CFG, 100.0)
    rs = feed(t, [100 + 10 * i for i in range(30)], step=2.0)            # +5 people per second
    assert rs[-1]["trend_per_min"] > 100
    rs = feed(StatusTracker(CFG, 100.0), [100] * 30)
    assert rs[-1]["trend_per_min"] == 0
