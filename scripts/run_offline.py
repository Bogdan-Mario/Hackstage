"""Run the pipeline over a video, write an annotated copy, and score alerts against ground truth."""
import json
import os
import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.engine import FaceEngine  # noqa: E402
from app.enroll import enrol_folder  # noqa: E402
from app.matcher import Watchlist  # noqa: E402
from app.pipeline import CameraPipeline  # noqa: E402

video = Path(sys.argv[1] if len(sys.argv) > 1 else "data/video/synthetic_gate.mp4")
truth_path = video.with_suffix(".truth.json")
STRIDE = int(sys.argv[2]) if len(sys.argv) > 2 else 3
annotated = len(sys.argv) > 3 and sys.argv[3] == "--annotate"

eng = FaceEngine()
wl = Watchlist()
people = enrol_folder(eng, wl, Path(os.environ.get("HS_WATCHLIST", "data/demo/watchlist")))
print(f"enrolled {len(people)}: {[p.name for p in people]}")

alerts = []
pipe = CameraPipeline("gate-1", wl, on_alert=alerts.append)
cap = cv2.VideoCapture(str(video))
fps, W, H = cap.get(5), int(cap.get(3)), int(cap.get(4))
writer = cv2.VideoWriter("data/video/annotated.mp4", cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H)) if annotated else None
i, t0, dets = 0, time.time(), []
while True:
    ok, frame = cap.read()
    if not ok:
        break
    if i % STRIDE == 0:
        dets = pipe.process(frame, eng.analyze(frame), i / fps)
    if writer:
        for d in dets:
            col = (0, 200, 0) if not d.match else ((0, 0, 255) if d.match.category.value == "suspect" else (0, 165, 255))
            cv2.rectangle(frame, d.bbox[:2], d.bbox[2:], col, 2)
            if d.match:
                cv2.putText(frame, f"{d.match.name} {d.match.score:.2f}", (d.bbox[0], d.bbox[1] - 8),
                            cv2.FONT_HERSHEY_SIMPLEX, .7, col, 2)
        writer.write(frame)
    i += 1
elapsed = time.time() - t0
print(f"{i} frames in {elapsed:.1f}s ({i/elapsed:.1f} fps, stride {STRIDE})")

if truth_path.exists():
    truth = json.loads(truth_path.read_text())
    targets = {t["name"]: t for t in truth if t["category"] != "bystander"}
    bystanders = {t["name"] for t in truth if t["category"] == "bystander"}
    got = {}
    for a in alerts:
        got.setdefault(a.match.name, []).append(a)
    hits = [n for n in targets if n in got]
    missed = [n for n in targets if n not in got]
    # An alert for a name that is not a target walking at that time is a false alert.
    false = [a for a in alerts if a.match.name not in targets]
    print(f"targets found {len(hits)}/{len(targets)}  missed={missed}")
    print(f"alerts total={len(alerts)}  false_alerts={len(false)}  bystanders_in_feed={len(bystanders)}")
    for n in hits:
        a = got[n][0]; t = targets[n]
        lat = a.frame_time - t["start"]
        print(f"  {n:12s} alerted at {a.frame_time:5.1f}s (appeared {t['start']:5.1f}s, +{lat:4.1f}s) score={a.match.score:.2f} {a.match.confidence.value}")
else:
    for a in alerts:
        print(a.frame_time, a.match.name, a.match.score)
