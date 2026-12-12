"""Generate a synthetic 'festival gate camera' video with ground truth.

Background: a real festival stock clip (looped, darkened). Foreground: LFW face photos on simple
bodies walking across the gate. Enrolled targets walk through using a DIFFERENT photo than the
one enrolled, so recognition must generalise. Writes:
  data/demo/watchlist/<category>/<Name>.jpg   reference photos to enrol
  data/video/synthetic_gate.mp4               the feed
  data/video/synthetic_gate.truth.json        who appears when (for automatic scoring)
"""
import json
import random
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np

W, H, FPS, SECONDS = 1280, 720, 25, int(sys.argv[1]) if len(sys.argv) > 1 else 90
PEOPLE = Path("data/lfw/people")
BG = Path("data/video/festival_14108.mp4")
N_REF = int(sys.argv[2]) if len(sys.argv) > 2 else 3
random.seed(7)
np.N_REF = int(sys.argv[2]) if len(sys.argv) > 2 else 3
random.seed(7)


def load(p):
    return cv2.imread(str(p))


def pick_people(n_missing=3, n_suspect=3, n_bystander=45):
    pool = [d for d in sorted(PEOPLE.iterdir()) if len(list(d.glob("*.jpg"))) >= 8]
    random.shuffle(pool)
    return (pool[:n_missing], pool[n_missing:n_missing + n_suspect],
            pool[n_missing + n_suspect:n_missing + n_suspect + n_bystander])


def tile(img, size):
    img = cv2.resize(img, (size, size))
    mask = np.zeros((size, size), np.float32)
    cv2.ellipse(mask, (size // 2, size // 2), (int(size * .46), int(size * .50)), 0, 0, 360, 1, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), size * 0.02)
    return img, mask[..., None]


def paste(frame, patch, mask, x, y):
    h, w = patch.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    if x1 <= x0 or y1 <= y0:
        return
    p, m = patch[y0 - y:y1 - y, x0 - x:x1 - x], mask[y0 - y:y1 - y, x0 - x:x1 - x]
    roi = frame[y0:y1, x0:x1]
    roi[:] = (p * m + roi * (1 - m)).astype(np.uint8)


def main():
    missing, suspects, bystanders = pick_people()
    wl = Path("data/demo/watchlist")
    shutil.rmtree(wl, ignore_errors=True)
    walkers = []
    for cat, dirs in (("missing", missing), ("suspect", suspects), ("bystander", bystanders)):
        for i, d in enumerate(dirs, 1):
            files = sorted(d.glob("*.jpg"))
            # Neutral aliases: never label real (public-figure) dataset identities as suspects.
            alias = f"{cat.upper()}-{i:02d}" if cat != "bystander" else f"BYSTANDER-{i:02d}"
            if cat != "bystander":
                (wl / cat / alias).mkdir(parents=True, exist_ok=True)
                for k in range(N_REF):  # enrolled references = photos 0..N_REF-1 (walker uses photo 3)
                    shutil.copy(files[k], wl / cat / alias / f"{k}.jpg")
            walkers.append({"name": alias, "category": cat, "photo": str(files[min(3, len(files) - 1)])})
    # Staggered entries; targets are spread out so each is easy to verify in the demo.
    random.shuffle(walkers)
    n = len(walkers)
    for i, w in enumerate(walkers):
        dur = random.uniform(6, 9)
        w.update(start=round(i * (SECONDS - 10) / n + random.uniform(0, 1.5), 2), dur=round(dur, 2),
                 y=random.randint(230, 420), size=random.randint(150, 230),
                 ltr=random.random() < .5, body=[int(c) for c in np.random.randint(40, 200, 3)])
        w["img"], w["mask"] = tile(load(w["photo"]), w["size"])

    cap = cv2.VideoCapture(str(BG))
    out_path = Path("data/video/synthetic_gate.mp4")
    vw = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    for f in range(FPS * SECONDS):
        ok, bg = cap.read()
        if not ok:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, bg = cap.read()
        frame = (cv2.resize(bg, (W, H)) * 0.55).astype(np.uint8)
        t = f / FPS
        for w in sorted(walkers, key=lambda w: w["y"]):
            if not (w["start"] <= t <= w["start"] + w["dur"]):
                continue
            u = (t - w["start"]) / w["dur"]
            s = w["size"]
            x = int((-s + u * (W + s)) if w["ltr"] else (W - u * (W + s)))
            y = w["y"] + int(6 * np.sin(t * 7 + w["y"]))
            cv2.rectangle(frame, (x + int(s * .08), y + int(s * .85)),
                          (x + int(s * .92), y + int(s * 2.1)), w["body"], -1)
            paste(frame, w["img"], w["mask"], x, y)
        cv2.putText(frame, "GATE CAM 1 (synthetic demo)", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, .9, (255, 255, 255), 2)
        vw.write(frame)
    vw.release()
    truth = [{k: w[k] for k in ("name", "category", "start", "dur")} for w in walkers]
    Path("data/video/synthetic_gate.truth.json").write_text(json.dumps(truth, indent=1))
    print(f"wrote {out_path} ({SECONDS}s), {len(truth)} walkers, "
          f"{len(missing)} missing + {len(suspects)} suspects enrolled")


if __name__ == "__main__":
    main()
