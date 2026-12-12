"""Camera-tamper watcher on a synthetic textured scene (no video file). One case per rule."""
import cv2
import numpy as np

from app.analytics.config import load_config
from app.analytics.tamper import TamperWatch

_rng = np.random.default_rng(3)
SCENE = cv2.GaussianBlur(_rng.integers(0, 255, (360, 480), dtype=np.uint8), (0, 0), 1.2)
SCENE = cv2.cvtColor(cv2.normalize(SCENE, None, 40, 200, cv2.NORM_MINMAX), cv2.COLOR_GRAY2BGR)


def run(frames_at, seconds=40, step=1.0):
    w, ev, t = TamperWatch(load_config(), "cam"), [], 0.0
    while t < seconds:
        ev += w.update(t, frame=frames_at(t))
        t += step
    return ev


def kinds(ev):
    return [(e["type"], e.get("kind")) for e in ev]


def test_normal_scene_is_quiet():
    assert run(lambda t: SCENE) == []


def test_covered_lens_alerts_and_clears_when_uncovered():
    ev = run(lambda t: np.full_like(SCENE, 15) if 10 <= t < 25 else SCENE)
    assert kinds(ev) == [("camera_tamper", "covered"), ("cleared", None)]


def test_defocused_lens_alerts():
    ev = run(lambda t: cv2.GaussianBlur(SCENE, (0, 0), 2.5) if 10 <= t < 25 else SCENE)
    assert kinds(ev)[0] == ("camera_tamper", "defocused")


def test_camera_pushed_to_look_elsewhere_alerts():
    def moved(t):
        if not 10 <= t < 25:
            return SCENE
        M = cv2.getRotationMatrix2D((240, 180), 8, 1.0)
        M[0, 2] += 60
        return cv2.warpAffine(SCENE, M, (480, 360), borderMode=cv2.BORDER_REFLECT)
    assert kinds(run(moved))[0] == ("camera_tamper", "moved")


def test_slow_dimming_of_the_light_is_not_tampering():
    dim = lambda t: np.clip(SCENE * (1 - 0.5 * min(1.0, t / 30)), 0, 255).astype(np.uint8)
    assert run(dim, seconds=45) == []
