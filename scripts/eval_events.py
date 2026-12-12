"""Score predicted safety events against a labels CSV (design doc, M0).

labels.csv columns: video,start_s,end_s,label,zone     (label e.g. person_down_still)
predictions.json:   list of event dicts with camera_id (= video name), type, zone, ts_alert (seconds into the video)

A prediction matches a label when video, zone and type agree and ts_alert falls inside [start_s, end_s + slack].
One label is matched by at most one prediction. Reports precision, recall, time to alert (from label start),
false alerts per camera-hour, and writes JSON + Markdown.

  python scripts/eval_events.py labels.csv predictions.json --hours 2.0 --out data/eval
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path


def load_labels(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = [{"video": r["video"], "start": float(r["start_s"]), "end": float(r["end_s"]),
                 "label": r["label"], "zone": r["zone"]} for r in csv.DictReader(f)]
    return rows


def score(labels: list[dict], preds: list[dict], camera_hours: float, slack_s: float = 3.0) -> dict:
    used: set[int] = set()
    tp, delays = 0, []
    for p in sorted(preds, key=lambda e: e["ts_alert"]):
        for i, lb in enumerate(labels):
            if (i not in used and p["camera_id"] == lb["video"] and p.get("zone") == lb["zone"]
                    and p["type"] == lb["label"] and lb["start"] <= p["ts_alert"] <= lb["end"] + slack_s):
                used.add(i); tp += 1; delays.append(p["ts_alert"] - lb["start"])
                break
    fp = len(preds) - tp
    fn = len(labels) - tp
    return {"labels": len(labels), "predictions": len(preds), "true_positives": tp, "false_positives": fp,
            "false_negatives": fn,
            "precision": round(tp / len(preds), 3) if preds else None,
            "recall": round(tp / len(labels), 3) if labels else None,
            "median_time_to_alert_s": round(statistics.median(delays), 2) if delays else None,
            "max_time_to_alert_s": round(max(delays), 2) if delays else None,
            "false_alerts_per_camera_hour": round(fp / camera_hours, 2) if camera_hours > 0 else None}


def markdown(m: dict, targets: dict) -> str:
    def ok(v, lim, ge=True):
        return "n/a" if v is None else ("PASS" if (v >= lim if ge else v <= lim) else "FAIL")
    return "\n".join([
        "# Event evaluation", "",
        "| metric | value | target | |", "|---|---|---|---|",
        f"| recall | {m['recall']} | >= {targets['recall']} | {ok(m['recall'], targets['recall'])} |",
        f"| precision | {m['precision']} | | |",
        f"| median time to alert (s) | {m['median_time_to_alert_s']} | | |",
        f"| max time to alert (s) | {m['max_time_to_alert_s']} | <= {targets['max_alert_s']} | {ok(m['max_time_to_alert_s'], targets['max_alert_s'], False)} |",
        f"| false alerts / camera-hour | {m['false_alerts_per_camera_hour']} | <= {targets['fa_per_hour']} | {ok(m['false_alerts_per_camera_hour'], targets['fa_per_hour'], False)} |",
        "", f"{m['true_positives']} true, {m['false_positives']} false, {m['false_negatives']} missed.", ""])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("labels"); ap.add_argument("predictions")
    ap.add_argument("--hours", type=float, required=True, help="total camera-hours of video that was analysed")
    ap.add_argument("--out", default="data/eval")
    ap.add_argument("--max-alert-s", type=float, default=11.0, help="T + 3 s for the default T = 8 s")
    a = ap.parse_args()
    m = score(load_labels(a.labels), json.loads(Path(a.predictions).read_text(encoding="utf-8")), a.hours)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / "events.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
    md = markdown(m, {"recall": 0.85, "max_alert_s": a.max_alert_s, "fa_per_hour": 2})
    (out / "events.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
