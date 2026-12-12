"""Turn a ChokePoint sequence into a demo camera video + watchlist + ground truth.

usage: build_chokepoint_demo.py [sequence=P1E_S1] [camera=C1] [root=data/chokepoint]

Needs (run make_id_cards.py first):
  <root>/seq/<sequence>_<camera>/*.jpg      frames (numbers have gaps: empty frames were removed)
  <root>/gt/groundtruth/<sequence>_<camera>.xml
  <root>/id/<ID>.jpg, <ID>_smile.jpg        ID-card portraits

Writes:
  data/video/chokepoint_<sequence>_<camera>.mp4           gap-free video at 30 fps
  data/video/chokepoint_<sequence>_<camera>.truth.json    [{name, category, start, dur}] in seconds
  <root>/watchlist/<missing|suspect>/<ID>/{neutral,smile}.jpg

Who is enrolled: every 5th and every 5th+2 walker in order of appearance are "targets" (10 of 25).
The other walkers are bystanders (never enrolled). People in the ID set who never walk in this clip are
enrolled as extra "distractors": any alert for one of them is a false alert by construction.
"""
import json
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import cv2

FPS = 30
# Hair colour as it looks in each person's ID portrait (read by eye from data/chokepoint/id/<ID>.jpg).
HAIR = {"0001": "black", "0002": "brown", "0003": "black", "0004": "brown", "0005": "grey", "0006": "brown",
        "0007": "black", "0009": "black", "0010": "brown", "0011": "brown", "0012": "black", "0013": "brown",
        "0014": "black", "0015": "brown", "0016": "black", "0017": "black", "0018": "black", "0019": "black",
        "0020": "black", "0021": "black", "0022": "black", "0023": "brown", "0024": "brown", "0025": "brown",
        "0026": "black", "0027": "black", "0028": "brown", "0029": "grey", "0030": "black"}


def main():
    seq = sys.argv[1] if len(sys.argv) > 1 else "P1E_S1"
    cam = sys.argv[2] if len(sys.argv) > 2 else "C1"
    root = Path(sys.argv[3] if len(sys.argv) > 3 else "data/chokepoint")
    name = f"{seq}_{cam}"

    frames = sorted((root / "seq" / name).glob("[0-9]*.jpg"))
    index_of = {int(p.stem): i for i, p in enumerate(frames)}  # frame number -> position in the gap-free video

    spans: dict[str, list[int]] = {}
    for fr in ET.parse(root / "gt" / "groundtruth" / f"{name}.xml").getroot().iter("frame"):
        i = index_of.get(int(fr.get("number")))
        if i is None:
            continue
        for p in fr.iter("person"):
            s = spans.setdefault(p.get("id"), [i, i])
            s[0], s[1] = min(s[0], i), max(s[1], i)
    walkers = sorted(spans, key=lambda k: spans[k][0])

    targets = set(walkers[0::5]) | set(walkers[2::5])
    all_ids = sorted({p.stem.split("_")[0].removeprefix("ID") for p in (root / "id").glob("*.jpg")})  # "0003", like the XML
    distractors = [i for i in all_ids if i not in spans]

    # watchlist folders
    wl = root / "watchlist"
    shutil.rmtree(wl, ignore_errors=True)
    category: dict[str, str] = {}
    for n, pid in enumerate(sorted(targets) + distractors):
        cat = "missing" if n % 2 == 0 else "suspect"
        category[pid] = cat
        d = wl / cat / f"ID{pid}"
        d.mkdir(parents=True)
        for src, dst in (("", "neutral"), ("_smile", "smile")):
            shutil.copy(root / "id" / f"ID{pid}{src}.jpg", d / f"{dst}.jpg")
        if pid in HAIR:  # ID-card field; height and eyes are left unrecorded (not verifiable for these dataset people)
            (d / "attrs.json").write_text(json.dumps({"hair": HAIR[pid]}), encoding="utf-8")

    # video
    out = Path("data/video") / f"chokepoint_{name}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    h, w = cv2.imread(str(frames[0])).shape[:2]
    vw = cv2.VideoWriter(str(out), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (w, h))
    for p in frames:
        vw.write(cv2.imread(str(p)))
    vw.release()

    truth = [{"name": f"ID{pid}", "category": category.get(pid, "bystander"),
              "start": round(spans[pid][0] / FPS, 2), "dur": round((spans[pid][1] - spans[pid][0] + 1) / FPS, 2)}
             for pid in walkers]
    out.with_suffix(".truth.json").write_text(json.dumps(truth, indent=1))
    print(f"{out}: {len(frames)} frames, {len(frames) / FPS:.0f}s, {len(walkers)} walkers "
          f"({len(targets)} enrolled targets, {len(walkers) - len(targets)} bystanders), "
          f"{len(distractors)} absent distractors enrolled: {distractors}")


if __name__ == "__main__":
    main()
