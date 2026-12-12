"""Run the fall detector on a video file and write the events as JSON (input for scripts/eval_events.py).

  PYTHONUTF8=1 .venv/Scripts/python.exe scripts/run_falls.py data/video/x.mp4 --zone walkway --out data/eval/x.json

camera_id is the video file name (stem), zone is the --zone type for the whole frame.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.analytics.config import load_config, zone_rule  # noqa: E402
from app.analytics.fall import FallDetector  # noqa: E402
from app.analytics.pose import IouTracker, PoseBackend  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("video"); ap.add_argument("--zone", default="walkway")
    ap.add_argument("--out", default=None); ap.add_argument("--mode", default="lightweight")
    ap.add_argument("--device", default="cpu"); ap.add_argument("--max-s", type=float, default=0)
    a = ap.parse_args()
    cfg = load_config()
    rule = zone_rule(cfg, a.zone)
    cap = cv2.VideoCapture(a.video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, round(fps / cfg["analysis_fps"]))
    cam = Path(a.video).stem
    det, tracker, pose = FallDetector(cfg, cam), IouTracker(), PoseBackend(a.mode, a.device)
    events, i, n, t0, poses = [], 0, 0, time.time(), 0
    while True:
        ok, frame = cap.read()
        if not ok or (a.max_s and i / fps > a.max_s):
            break
        if i % step == 0:
            t = i / fps
            obs = pose.detect(frame, t, tracker)
            poses += len(obs); n += 1
            events += det.update(t, obs, lambda o: (a.zone, a.zone, rule))
        i += 1
    secs = time.time() - t0
    out = {"video": a.video, "analysed_frames": n, "people_poses": poses, "wall_s": round(secs, 1),
           "video_s": round(i / fps, 1), "events": events}
    print(json.dumps({k: v for k, v in out.items() if k != "events"}), f"events={[e['type'] for e in events]}")
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(events, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
