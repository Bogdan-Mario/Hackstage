"""Download and build everything the demo needs, on any PC (Docker, Kubernetes or plain Python).

  python scripts/fetch_demo_data.py [--data data] [--skip-falls]

Steps (each skipped if its output already exists):
  1. ChokePoint (CC BY-NC 4.0, https://zenodo.org/records/815657): ID stills, ground truth, sequence P1E_S1 cameras 1-3.
  2. ID-card portraits + demo watchlist + walking video (scripts/make_id_cards.py, scripts/build_chokepoint_demo.py).
  3. GMDCSA-24 fall clips (MIT, GitHub) and a labelled fall reel at data/video/fall_reel.mp4.
The data is never committed or baked into an image: ChokePoint is non-commercial and contains people's faces.
Downloads about 750 MB. Pose and face models download themselves on first run of the app.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZENODO = "https://zenodo.org/records/815657/files/{}?download=1"
GMDCSA = "https://raw.githubusercontent.com/ekramalam/GMDCSA24-A-Dataset-for-Human-Fall-Detection-in-Videos/HEAD/{}"
CAMS = ("C1", "C2", "C3")
FALL_CLIPS = {"Fall_04": "Subject 1/Fall/04.mp4", "S2_Fall_21": "Subject 2/Fall/21.mp4",
              "S2_Fall_25": "Subject 2/Fall/25.mp4", "S3_Fall_07": "Subject 3/Fall/07.mp4",
              "S3_Fall_20": "Subject 3/Fall/20.mp4", "ADL_09": "Subject 1/ADL/09.mp4"}
REEL_ORDER = ["Fall_04", "S2_Fall_21", "S2_Fall_25", "S3_Fall_07", "ADL_09", "S3_Fall_20"]


def get(url: str, dest: Path) -> Path:
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {url.split('?')[0].rsplit('/', 1)[-1]} ...", flush=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    urllib.request.urlretrieve(url.replace(" ", "%20"), tmp)
    tmp.rename(dest)
    return dest


def run(*args: str) -> None:
    subprocess.run([sys.executable, *args], cwd=ROOT, check=True)


def chokepoint(data: Path) -> None:
    root, raw = data / "chokepoint", data / "chokepoint" / "raw"
    for name in ("Still", "groundtruth", "P1E_S1"):
        get(ZENODO.format(f"{name}.tar.xz"), raw / f"{name}.tar.xz")
    if not (root / "still" / "Neutral").exists():
        tmp = root / "still_tmp"
        with tarfile.open(raw / "Still.tar.xz") as t:
            t.extractall(tmp)
        shutil.move(str(next(tmp.rglob("Neutral")).parent), str(root / "still"))   # the folder holding Neutral/ and Smile/
    if not (root / "gt" / "groundtruth").exists():
        with tarfile.open(raw / "groundtruth.tar.xz") as t:
            t.extractall(root / "gt")
    seq = root / "seq"
    seq.mkdir(parents=True, exist_ok=True)
    if not (seq / "P1E_S1_C1").exists():
        with tarfile.open(raw / "P1E_S1.tar.xz") as t:
            t.extractall(seq)
        for c in CAMS:
            with tarfile.open(seq / f"P1E_S1_{c}.tar.xz") as t:
                t.extractall(seq)
    if not (root / "id").exists():
        run("scripts/make_id_cards.py", str(root / "still"), str(root / "id"))
    if not (data / "video" / "chokepoint_P1E_S1_C1.mp4").exists() or not (root / "watchlist").exists():
        run("scripts/build_chokepoint_demo.py", "P1E_S1", "C1", str(root))


def falls(data: Path) -> None:
    import cv2
    reel = data / "video" / "fall_reel.mp4"
    if reel.exists():
        return
    for name, path in FALL_CLIPS.items():
        get(GMDCSA.format(path), data / "falls" / f"{name}.mp4")
    w, h, fps = 960, 540, 25
    reel.parent.mkdir(parents=True, exist_ok=True)
    vw = cv2.VideoWriter(str(reel), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    for name in REEL_ORDER:
        cap, last = cv2.VideoCapture(str(data / "falls" / f"{name}.mp4")), None
        while True:
            ok, f = cap.read()
            if not ok:
                break
            f = cv2.resize(f, (w, h))
            cv2.putText(f, name.replace("_", " "), (14, 32), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 2)
            vw.write(f); last = f
        for _ in range(fps * 3):          # hold the last frame so a person lying still is seen for a while
            if last is not None:
                vw.write(last)
    vw.release()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data"); ap.add_argument("--skip-falls", action="store_true")
    a = ap.parse_args()
    data = Path(a.data)
    chokepoint(data)
    if not a.skip_falls:
        falls(data)
    print("demo data ready in", data.resolve())


if __name__ == "__main__":
    main()
