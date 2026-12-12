"""Measure true/false match rates on LFW to pick a defensible threshold.

Protocol: for each person (>=6 photos) enrol photo #0 as the watchlist reference.
Genuine trials = that person's other photos vs their reference.
Impostor trials = every OTHER person's photos vs the whole watchlist (open-set, like a real crowd).
"""
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Config  # noqa: E402
from app.engine import FaceEngine  # noqa: E402

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else "data/lfw/people")
MAX_PEOPLE = int(sys.argv[2]) if len(sys.argv) > 2 else 60


def embed(eng, path):
    img = cv2.imread(str(path))
    # LFW faces are tight 250x250 crops: pad so the detector sees context.
    img = cv2.copyMakeBorder(img, 80, 80, 80, 80, cv2.BORDER_REPLICATE)
    faces = eng.analyze(img)
    return max(faces, key=lambda f: f.size).embedding if faces else None


def main():
    eng = FaceEngine(Config(min_face_px=30, min_sharpness=0))
    people = sorted(p for p in ROOT.iterdir() if p.is_dir())[:MAX_PEOPLE]
    refs, probes, miss = {}, [], 0
    for p in people:
        files = sorted(p.glob("*.jpg"))[:8]
        e0 = embed(eng, files[0])
        if e0 is None:
            continue
        refs[p.name] = e0
        for f in files[1:]:
            e = embed(eng, f)
            if e is None:
                miss += 1
            else:
                probes.append((p.name, e))
    names = list(refs)
    R = np.stack([refs[n] for n in names])
    gen, imp = [], []
    for who, e in probes:
        sims = R @ e
        for n, s in zip(names, sims):
            (gen if n == who else imp).append(float(s))
    gen, imp = np.array(gen), np.array(imp)
    print(f"people={len(names)} genuine={len(gen)} impostor={len(imp)} undetected_probes={miss}")
    print(f"genuine mean={gen.mean():.3f}  impostor mean={imp.mean():.3f} max={imp.max():.3f}")
    print("thr    TPR     FPR(per comparison)")
    for t in (0.30, 0.35, 0.38, 0.40, 0.45, 0.50, 0.55, 0.60):
        print(f"{t:.2f}  {np.mean(gen>=t):6.3f}  {np.mean(imp>=t):.6f}")


if __name__ == "__main__":
    main()
