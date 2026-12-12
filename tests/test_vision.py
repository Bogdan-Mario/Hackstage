import cv2
import numpy as np

from app.vision import dehaze, enhance, night, tint_for_display


def _scene(h=240, w=320):
    """Textured test picture: gradient plus squares, so contrast changes are measurable."""
    rng = np.random.default_rng(0)
    img = np.tile(np.linspace(40, 220, w, dtype=np.float32), (h, 1))
    for y in range(0, h, 40):
        for x in range(0, w, 40):
            if (x + y) // 40 % 2:
                img[y:y + 20, x:x + 20] = 30
    img = np.clip(img + rng.normal(0, 4, img.shape), 0, 255).astype(np.uint8)
    return cv2.merge((img, (img * 0.8).astype(np.uint8), (img * 0.6).astype(np.uint8)))


def test_off_is_untouched():
    f = _scene()
    assert enhance(f, "off") is f
    assert tint_for_display(f, "off") is f


def test_night_brightens_a_dark_frame():
    dark = (_scene() * 0.12).astype(np.uint8)
    out = night(dark)
    assert out.shape == dark.shape and out.dtype == np.uint8
    assert out.mean() > dark.mean() * 2
    assert out.std() > dark.std() * 2      # more visible detail, not just a grey lift


def test_night_does_not_darken_a_bright_frame():
    f = _scene()
    assert night(f).mean() >= f.mean() * 0.9


def test_night_display_is_green():
    out = tint_for_display(night((_scene() * 0.2).astype(np.uint8)), "night")
    b, g, r = (out[..., i].mean() for i in range(3))
    assert g > r > b


def test_dehaze_restores_contrast_lost_to_smoke():
    clean = _scene().astype(np.float32)
    smoky = (clean * 0.35 + 200 * 0.65).astype(np.uint8)   # thick grey haze over the scene
    out = dehaze(smoky)
    assert out.shape == smoky.shape and out.dtype == np.uint8
    assert out.astype(np.float32).std() > smoky.astype(np.float32).std() * 2


def test_dehaze_full_hd_runs_and_keeps_size():
    f = cv2.resize(_scene(), (1920, 1080))
    assert dehaze(f).shape == f.shape
