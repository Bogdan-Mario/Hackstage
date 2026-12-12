"""Per-camera picture enhancement for dark or smoky scenes (show lighting, haze machines, pyro smoke).

Modes:
  off    the camera picture as it comes in.
  night  low light: brightens dark areas (adaptive gamma), local contrast (CLAHE) and light denoise; the operator sees a
         green night-vision picture, face matching gets the same enhanced picture in normal colour.
  smoke  haze and smoke: dark-channel dehazing (He et al. 2009), then local contrast; colours are kept.

The enhanced frame feeds the live view and face matching only. Safety watchers (tamper, falls, bags, crowd) keep the
original frame on purpose: a filter must never hide a covered or blurred lens from the tamper check.
"""
from __future__ import annotations

import threading

import cv2
import numpy as np

MODES = ("off", "night", "smoke")

_local = threading.local()


def _get_clahe(clip: float) -> cv2.CLAHE:
    # one CLAHE object per thread and clip limit: several camera and face threads run this at once
    cache = getattr(_local, "clahe", None)
    if cache is None:
        cache = _local.clahe = {}
    c = cache.get(clip)
    if c is None:
        c = cache[clip] = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8))
    return c


def _gamma_lut(gamma: float) -> np.ndarray:
    return np.clip(((np.arange(256) / 255.0) ** gamma) * 255.0, 0, 255).astype(np.uint8)


def night(frame: np.ndarray) -> np.ndarray:
    """Brighten a dark frame. Returns BGR in normal colour (tint for display is separate)."""
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    mean = max(float(l.mean()) / 255.0, 0.02)
    # pull the average brightness towards ~45%; never darken a frame that is already bright
    gamma = float(np.clip(np.log(0.45) / np.log(mean), 0.35, 1.0))
    if gamma < 0.98:
        l = cv2.LUT(l, _gamma_lut(gamma))
    l = cv2.medianBlur(l, 3)               # sensor noise gets amplified by the lift: knock it down first
    l = _get_clahe(3.0).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


def dehaze(frame: np.ndarray, omega: float = 0.9, t_min: float = 0.15) -> np.ndarray:
    """Dark-channel-prior dehaze. The haze map is estimated at low resolution so it stays fast on full HD."""
    h, w = frame.shape[:2]
    scale = min(1.0, 320.0 / w)
    small = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA) if scale < 1 else frame
    img = small.astype(np.float32) / 255.0
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    dark = cv2.erode(img.min(axis=2), kernel)
    # atmospheric light: mean colour of the haziest 0.1% of pixels
    n = max(1, dark.size // 1000)
    idx = np.argpartition(dark.ravel(), -n)[-n:]
    A = np.maximum(img.reshape(-1, 3)[idx].mean(axis=0), 0.05)
    trans = 1.0 - omega * cv2.erode((img / A).min(axis=2), kernel)
    trans = cv2.GaussianBlur(trans, (0, 0), 3)
    if scale < 1:
        trans = cv2.resize(trans, (w, h), interpolation=cv2.INTER_LINEAR)
    trans = np.maximum(trans, t_min)[..., None]
    full = frame.astype(np.float32) / 255.0
    out = (full - A) / trans + A
    out = np.clip(out * 255.0, 0, 255).astype(np.uint8)
    lab = cv2.cvtColor(out, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = _get_clahe(2.0).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


def enhance(frame: np.ndarray, mode: str) -> np.ndarray:
    """The frame used for face matching and the live view. 'off' returns the frame itself (no copy)."""
    if mode == "night":
        return night(frame)
    if mode == "smoke":
        return dehaze(frame)
    return frame


def tint_for_display(frame: np.ndarray, mode: str) -> np.ndarray:
    """Night mode is shown as a green phosphor picture: the eye picks out shapes in it better than in lifted colour."""
    if mode != "night":
        return frame
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.merge((cv2.convertScaleAbs(g, alpha=0.25), g, cv2.convertScaleAbs(g, alpha=0.45)))
