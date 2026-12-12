"""Run the unattended-bag watcher over a video file and print the events (no server needed).

    python scripts/run_bags.py data/bags/aboda/video1.avi --unattended-s 10 --out data/bags/out1
Add --areas-from door-crowd to also run the restricted-area watcher with that camera's areas from configs/restricted.yaml.
Writes <out>/events.json and one annotated JPEG per alert. Boxes only: no faces, no identities.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.analytics.bags import BagWatch  # noqa: E402
from app.analytics.config import load_config  # noqa: E402
from app.analytics.intrusion import IntrusionWatch  # noqa: E402
from app.analytics.tailgate import TailgateWatch  # noqa: E402
from app.analytics.panic import PanicWatch  # noqa: E402
from app.analytics.tamper import TamperWatch  # noqa: E402
from app.analytics.objects import BAG_CLASSES, PERSON, ObjectBackend  # noqa: E402
from app.analytics.zones import load_doors, load_restricted  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--unattended-s", type=float, default=None, help="override the configured 'alone for' time")
    ap.add_argument("--fps", type=float, default=None, help="frames analysed per second (default from config)")
    ap.add_argument("--max-s", type=float, default=None, help="stop after this many seconds of video")
    ap.add_argument("--model", default=None, help="ONNX detector (default models/yolox_s_coco.onnx)")
    ap.add_argument("--device", default=None, help="cpu, cuda, npu, gpu or openvino-cpu (default: HS_DEVICE, else the fastest found; see app/accel.py)")
    ap.add_argument("--areas-from", default=None, help="camera id in configs/restricted.yaml to use as restricted areas")
    ap.add_argument("--tamper", action="store_true", help="also run the camera-tamper watcher")
    ap.add_argument("--doors-from", default=None, help="camera id in configs/doors.yaml to use as controlled doors")
    ap.add_argument("--panic", action="store_true", help="also run the sudden-dispersal watcher")
    ap.add_argument("--no-bags", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    cfg = load_config()
    cap = cv2.VideoCapture(a.video)
    vfps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, round(vfps / (a.fps or cfg["bags"]["analysis_fps"])))
    ob = ObjectBackend(a.model, a.device, score_thr=min(0.25, cfg["bags"]["min_score"]))
    cam = Path(a.video).stem
    watchers = [] if a.no_bags else [BagWatch(cfg, cam, a.unattended_s)]
    if a.areas_from:
        watchers.append(IntrusionWatch(cfg, cam, load_restricted()[a.areas_from]))
    for door in (load_doors()[a.doors_from] if a.doors_from else []):
        watchers.append(TailgateWatch(cfg, cam, door))
    if a.panic:
        watchers.append(PanicWatch(cfg, cam))
    if a.tamper:
        watchers.append(TamperWatch(cfg, cam))
    wh = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
    out = Path(a.out) if a.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    events, n, t0 = [], 0, time.time()
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        n += 1
        t = n / vfps
        if a.max_s and t > a.max_s:
            break
        if n % step:
            continue
        dets = ob.detect(frame, {PERSON, *BAG_CLASSES}) if any(w.needs_detection for w in watchers) else []
        people = [d for d in dets if d.cls == PERSON]
        bags = [d for d in dets if d.cls in BAG_CLASSES]
        for ev in (e for w in watchers for e in w.update(t, people, bags, wh, None, frame)):
            events.append(ev)
            print(f"{t:7.1f}s  {ev['type']:22s} {ev.get('object', ev.get('zone', '')):16s} "
                  f"{('alone ' + str(ev['duration_s']) + 's') if 'duration_s' in ev else ev.get('reason', '')}")
            if out and ev["type"] != "cleared" and ev.get("bbox"):
                img = frame.copy()
                x, y, w, h = ev["bbox"]
                cv2.rectangle(img, (x, y), (x + w, y + h), (0, 0, 255), 2)
                cv2.putText(img, f"{ev['type']} {ev['duration_s']:.0f}s", (x, max(y - 6, 14)), 0, 0.6, (0, 0, 255), 2)
                cv2.imwrite(str(out / f"{ev['event_id']}.jpg"), img)
    wall = time.time() - t0
    print(f"{n} frames ({n / vfps:.0f}s of video) in {wall:.0f}s, {sum(e['type'] != 'cleared' for e in events)} alert(s)")
    if out:
        (out / "events.json").write_text(json.dumps(events, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
