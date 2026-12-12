"""Make a camera-tamper test/demo clip from our own footage, with known ground truth.

    python scripts/make_tamper_demo.py [source.mp4] [out.mp4]
Timeline (seconds): 0-20 normal | 20-35 covered | 35-55 normal | 55-70 defocused | 70-90 normal | 90-105 moved |
105-125 normal | 125-145 slow dimming to 45% (must NOT alert, it is only the light) | 145-160 normal.
Tampering is simulated on the picture, as the UHCTD dataset authors do. Writes <out>.truth.json next to the video.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

SRC = sys.argv[1] if len(sys.argv) > 1 else "data/video/chokepoint_P1E_S1_C1.mp4"
OUT = sys.argv[2] if len(sys.argv) > 2 else "data/video/tamper_demo.mp4"
TRUTH = [("covered", 20, 35), ("defocused", 55, 70), ("moved", 90, 105)]   # the dimming (125-145) is a negative
TOTAL = 160


def tamper(frame, t):
    h, w = frame.shape[:2]
    if 20 <= t < 35:                                   # a hand or cloth over the lens: dark, almost flat
        k = min(1.0, (t - 20) / 1.5)
        flat = np.full_like(frame, 18)
        return cv2.addWeighted(frame, 1 - k, flat, k, 0)
    if 55 <= t < 70:                                   # lens sprayed or knocked out of focus
        sigma = 2 + 12 * min(1.0, (t - 55) / 2)
        return cv2.GaussianBlur(frame, (0, 0), sigma)
    if 90 <= t < 105:                                  # camera pushed to point somewhere else
        M = cv2.getRotationMatrix2D((w / 2, h / 2), 9, 1.0)
        M[0, 2] += 0.12 * w
        return cv2.warpAffine(frame, M, (w, h), borderMode=cv2.BORDER_REFLECT)
    if 125 <= t < 160:                                 # sunset: slow dimming, then it stays dim and comes back
        k = 1 - 0.55 * min(1.0, (t - 125) / 20) if t < 145 else 0.45 + 0.55 * min(1.0, (t - 145) / 10)
        return np.clip(frame.astype(np.float32) * k, 0, 255).astype(np.uint8)
    return frame


def main() -> None:
    cap = cv2.VideoCapture(SRC)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    vw = cv2.VideoWriter(OUT, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    n = 0
    while n / fps < TOTAL:
        ok, frame = cap.read()
        if not ok:                                     # source shorter than the timeline: play it again
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            continue
        vw.write(tamper(frame, n / fps))
        n += 1
    vw.release()
    Path(OUT).with_suffix(".truth.json").write_text(json.dumps(
        [{"kind": k, "start_s": a, "end_s": b} for k, a, b in TRUTH], indent=2), encoding="utf-8")
    print(f"wrote {OUT}: {n} frames, {n / fps:.0f}s, truth {TRUTH}")


if __name__ == "__main__":
    main()
