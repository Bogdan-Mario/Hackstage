"""Look-alike / impostor test: how close do people who are NOT enrolled get to an enrolled person?

usage: eval_lookalikes.py [video] [stride=2]       (default: the ChokePoint P1E_S1 camera 1 clip)

Three views of the same question, all scored exactly like the live matcher (max cosine over a person's photos):
  A. Gate video: every face the camera sees is scored against every enrolled person. The ground truth says who
     is really on screen, so we get genuine scores (right person) and impostor scores (wrong person).
  B. ChokePoint ID photos: the most similar *other* real person for each pair of people (hardest real look-alike).
  C. DigiFace synthetic faces: 100 rendered identities as extra strangers.
Writes data/lookalike_report.json (numbers for the pitch slide).
"""
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import CONFIG  # noqa: E402
from app.engine import FaceEngine  # noqa: E402
from app.enroll import enrol_folder  # noqa: E402
from app.matcher import Watchlist  # noqa: E402

ROOT = Path("data/chokepoint")
video = Path(sys.argv[1] if len(sys.argv) > 1 else "data/video/chokepoint_P1E_S1_C1.mp4")
STRIDE = int(sys.argv[2]) if len(sys.argv) > 2 else 2
SEQ_CAM = video.stem.replace("chokepoint_", "")           # P1E_S1_C1
THRESHOLDS = [0.35, 0.38, 0.42, 0.46, 0.50, 0.55, 0.60]


def best_score(person, emb):
    return float(max(np.dot(e, emb) for e in person.embeddings))


def padded_faces(eng, img, pad=80):
    return eng.analyze(cv2.copyMakeBorder(img, pad, pad, pad, pad, cv2.BORDER_REPLICATE))


def main():
    eng = FaceEngine()
    wl = Watchlist()
    people = enrol_folder(eng, wl, Path(os.environ.get("HS_WATCHLIST", ROOT / "watchlist")))
    by_id = {p.name.removeprefix("ID"): p for p in people}

    # ---- A. gate video --------------------------------------------------------------------------
    numbers = [int(p.stem) for p in sorted((ROOT / "seq" / SEQ_CAM).glob("[0-9]*.jpg"))]
    on_screen = {}
    for fr in ET.parse(ROOT / "gt" / "groundtruth" / f"{SEQ_CAM}.xml").getroot().iter("frame"):
        ids = [p.get("id") for p in fr.iter("person")]
        if len(ids) == 1:                                   # only frames where exactly one person is on screen
            on_screen[int(fr.get("number"))] = ids[0]
    genuine, impostor = [], []                              # (score, who_is_on_screen, enrolled_name)
    cap = cv2.VideoCapture(str(video))
    i = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        who = on_screen.get(numbers[i]) if i < len(numbers) else None
        if who is not None and i % STRIDE == 0:
            for f in eng.analyze(frame):
                for pid, p in by_id.items():
                    (genuine if pid == who else impostor).append((best_score(p, f.embedding), who, p.name))
        i += 1
    g = np.array([s for s, _, _ in genuine]) if genuine else np.zeros(1)
    imp = np.array([s for s, _, _ in impostor]) if impostor else np.zeros(1)
    rows = [{"t": t,
             "genuine_face_rate": round(float((g >= t).mean()), 3),
             "impostor_comparisons_over_t": int((imp >= t).sum())} for t in THRESHOLDS]
    top = sorted(impostor, reverse=True)[:5]

    # ---- B. real look-alikes among the ChokePoint ID photos -----------------------------------------
    ids_all = {}
    for p in sorted((ROOT / "id").glob("*.jpg")):
        faces = padded_faces(eng, cv2.imread(str(p)))
        if faces:
            ids_all.setdefault(p.stem.split("_")[0], []).append(faces[0].embedding)
    pair = []
    for a, ea in ids_all.items():
        for b, eb in ids_all.items():
            if a < b:
                pair.append((float(max(np.dot(x, y) for x in ea for y in eb)), a, b))
    pair.sort(reverse=True)

    # ---- C. DigiFace strangers ----------------------------------------------------------------------
    dig = []
    for p in sorted(Path("data/digiface/ids").glob("*.png")):
        img = cv2.resize(cv2.imread(str(p)), (336, 336), interpolation=cv2.INTER_CUBIC)
        faces = padded_faces(eng, img, pad=100)
        if faces:
            dig.append((max(best_score(q, faces[0].embedding) for q in people), p.stem))
    dg = np.array([s for s, _ in dig]) if dig else np.zeros(1)

    # ---- D. LFW strangers: the closest real faces among ~18k photos --------------------------------
    cache = Path("data/lfw_embeddings.npz")
    if cache.exists():
        z = np.load(cache, allow_pickle=False)
        lfw_emb, lfw_who = z["emb"], z["who"]
    else:
        embs, who = [], []
        for p in sorted(Path("data/lfw/people").rglob("*.jpg")):
            faces = padded_faces(eng, cv2.imread(str(p)))
            if len(faces) == 1:
                embs.append(faces[0].embedding)
                who.append(p.parent.name)
        lfw_emb, lfw_who = np.stack(embs).astype(np.float32), np.array(who)
        np.savez(cache, emb=lfw_emb, who=lfw_who)
    lfw_closest, lfw_all = [], []
    for p in people:
        sims = lfw_emb @ np.stack(p.embeddings).T.astype(np.float32)   # (photos, enrolled photos)
        best = sims.max(axis=1)
        lfw_all.append(best)
        k = int(best.argmax())
        lfw_closest.append({"enrolled": p.name, "closest_stranger_score": round(float(best[k]), 3),
                            "strangers_over_review": int((best >= CONFIG.review_threshold).sum()),
                            "strangers_over_alert": int((best >= CONFIG.alert_threshold).sum())})
    lfw_all = np.concatenate(lfw_all)

    report = {
        "video": str(video), "enrolled": len(people),
        "D_lfw_strangers": {"stranger_photos": int(len(lfw_emb)), "comparisons": int(len(lfw_all)),
                            "max": round(float(lfw_all.max()), 3),
                            "p99_9": round(float(np.percentile(lfw_all, 99.9)), 3),
                            "over_review_threshold": int((lfw_all >= CONFIG.review_threshold).sum()),
                            "over_alert_threshold": int((lfw_all >= CONFIG.alert_threshold).sum()),
                            "per_person": sorted(lfw_closest, key=lambda r: -r["closest_stranger_score"])},
        "A_video": {"genuine_faces": len(genuine), "impostor_comparisons": len(impostor),
                    "genuine_median": round(float(np.median(g)), 3), "genuine_p5": round(float(np.percentile(g, 5)), 3),
                    "impostor_max": round(float(imp.max()), 3), "impostor_p99": round(float(np.percentile(imp, 99)), 3),
                    "by_threshold": rows,
                    "top_impostors": [{"score": round(s, 3), "on_screen": w, "mistaken_for": n} for s, w, n in top]},
        "B_real_lookalikes": {"people_compared": len(ids_all),
                              "closest_pairs": [{"score": round(s, 3), "a": a, "b": b} for s, a, b in pair[:5]]},
        "C_digiface": {"faces_detected": len(dig), "max": round(float(dg.max()), 3),
                       "p99": round(float(np.percentile(dg, 99)), 3),
                       "over_review_threshold": int((dg >= CONFIG.review_threshold).sum()),
                       "over_alert_threshold": int((dg >= CONFIG.alert_threshold).sum())},
    }
    Path("data/lookalike_report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
