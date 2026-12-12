"""Sudden-dispersal watcher on a synthetic crowd of moving textured squares. One case per rule."""
import numpy as np

from app.analytics.config import load_config
from app.analytics.panic import PanicWatch

W, H, N = 320, 240, 70
_rng = np.random.default_rng(5)
BG = _rng.integers(60, 120, (H, W), dtype=np.uint8)
SQ = _rng.integers(0, 255, (N, 14, 14), dtype=np.uint8)
START = _rng.integers(0, [W - 14, H - 14], (N, 2))


def crowd_frame(offset, people=N):
    img = BG.copy()
    for i in range(people):
        x, y = int((START[i, 0] + offset) % (W - 14)), int(START[i, 1])
        img[y:y + 14, x:x + 14] = SQ[i]
    return np.dstack([img] * 3)


def run(speed_at, seconds=40, people=N):
    w, ev, off, t = PanicWatch(load_config(), "cam"), [], 0.0, 0.0
    while t < seconds:
        off += speed_at(t)                       # pixels moved since the last frame (6 frames per second)
        ev += w.update(t, frame=crowd_frame(off, people))
        t += 1 / 6
    return ev


def types(ev):
    return [e["type"] for e in ev]


def test_a_crowd_walking_steadily_raises_nothing():
    assert run(lambda t: 2.5) == []


def test_crowd_suddenly_running_raises_one_alert_then_clears():
    ev = run(lambda t: 9.0 if 25 <= t < 29 else 2.5, seconds=50)
    assert types(ev) == ["crowd_panic", "cleared"]


def test_one_person_walking_in_an_empty_scene_is_not_a_stampede():
    assert run(lambda t: 9.0 if 25 <= t < 29 else 2.5, people=1) == []
