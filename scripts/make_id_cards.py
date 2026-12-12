"""Crop ChokePoint 'Still' photos (full-body, plain wall) into ID-card portraits.

usage: make_id_cards.py [still_dir=data/chokepoint/still] [out_dir=data/chokepoint/id]

Writes <out>/<ID>.jpg (neutral) and <out>/<ID>_smile.jpg: a 3:4 head-and-shoulders crop centred on the
detected face, so the crop adapts to each person's height instead of using a fixed window.
"""
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.engine import FaceEngine  # noqa: E402

OUT_W, OUT_H = 480, 640          # 3:4 portrait, like an ID card photo
FACE_TO_CROP = 2.7               # crop height = this * face height (head + shoulders)
CENTRE_SHIFT = 0.30              # move crop centre down (fraction of face height) to include shoulders


def crop_portrait(img, bbox):
    h, w = img.shape[:2]
    x1, y1, x2, y2 = bbox
    fh = y2 - y1
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2 + CENTRE_SHIFT * fh
    ch = FACE_TO_CROP * fh
    cw = ch * OUT_W / OUT_H
    if ch > h or cw > w:                      # face too large for the margin: shrink to fit the image
        s = min(h / ch, w / cw)
        ch, cw = ch * s, cw * s
    left = min(max(cx - cw / 2, 0), w - cw)   # slide the window back inside the image
    top = min(max(cy - ch / 2, 0), h - ch)
    crop = img[int(top):int(top + ch), int(left):int(left + cw)]
    return cv2.resize(crop, (OUT_W, OUT_H), interpolation=cv2.INTER_AREA)


def largest_face(eng, img):
    faces = eng.analyze(img)
    if not faces:                             # quality gates dropped it: take the raw detection instead
        raw = eng._app.get(img)
        if not raw:
            return None
        f = max(raw, key=lambda r: (r.bbox[2] - r.bbox[0]) * (r.bbox[3] - r.bbox[1]))
        return tuple(int(v) for v in f.bbox)
    return max(faces, key=lambda f: f.size).bbox


def main():
    still = Path(sys.argv[1] if len(sys.argv) > 1 else "data/chokepoint/still")
    out = Path(sys.argv[2] if len(sys.argv) > 2 else "data/chokepoint/id")
    out.mkdir(parents=True, exist_ok=True)
    eng = FaceEngine()
    bad = []
    for sub, suffix in (("Neutral", ""), ("Smile", "_smile")):
        for p in sorted((still / sub).glob("*.JPG")):
            img = cv2.imread(str(p))
            if img is None:
                bad.append(p.name)
                continue
            scale = 1000 / max(img.shape[:2])  # full-res is 10 MP; detect on a smaller copy, crop from the original
            small = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            box = largest_face(eng, small)
            if box is None:
                bad.append(f"{sub}/{p.name}")
                continue
            box = tuple(int(v / scale) for v in box)
            cv2.imwrite(str(out / f"{p.stem}{suffix}.jpg"), crop_portrait(img, box), [cv2.IMWRITE_JPEG_QUALITY, 92])
    n = len(list(out.glob("*.jpg")))
    print(f"wrote {n} ID portraits to {out}; failed: {bad or 'none'}")


if __name__ == "__main__":
    main()
