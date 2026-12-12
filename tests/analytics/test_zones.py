from app.analytics.config import load_config
from app.analytics.zones import build_counters, load_zones

CFG = load_config()["density"]


def test_zones_scale_to_the_frame_and_count_foot_points():
    zones = {"c": {"zones": [{"name": "z", "type": "walkway", "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]],
                              "calibration": {"assumed": True, "image_pts": [[0, 0], [1, 0], [1, 1], [0, 1]],
                                              "ground_m": [[0, 0], [4, 0], [4, 2], [0, 2]]}}]}}
    zc, = build_counters("c", 800, 600, CFG, zones)
    assert round(zc.area_m2, 1) == 8.0 and zc.assumed
    assert zc.count([(10, 10), (799, 599), (900, 10)]) == 2
    assert build_counters("other", 800, 600, CFG, zones) == []


def test_the_shipped_zone_file_loads_and_builds():
    assert "door-crowd" in load_zones()
    assert build_counters("door-crowd", 800, 600, CFG)[0].area_m2 > 0
