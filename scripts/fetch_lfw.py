"""Download LFW (research face dataset) and export people with >=6 photos as JPEGs.

Used only to simulate enrolled lost/suspect persons and bystanders for the demo.
"""
import sys
from pathlib import Path

import cv2
from sklearn.datasets import fetch_lfw_people

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "data/lfw")


def main() -> None:
    ds = fetch_lfw_people(
        min_faces_per_person=6, color=True, slice_=None, resize=1.0,
        data_home=str(OUT / "_cache"), download_if_missing=True,
    )
    n = 0
    for img, label in zip(ds.images, ds.target):
        name = ds.target_names[label].replace(" ", "_")
        d = OUT / "people" / name
        d.mkdir(parents=True, exist_ok=True)
        idx = len(list(d.glob("*.jpg")))
        arr = img if img.dtype.name == "uint8" else (img * 255).clip(0, 255).astype("uint8") if img.max() <= 1.0 else img.astype("uint8")
        cv2.imwrite(str(d / f"{idx:03d}.jpg"), cv2.cvtColor(arr, cv2.COLOR_RGB2BGR))
        n += 1
    print(f"exported {n} images, {len(ds.target_names)} people -> {OUT/'people'}")


if __name__ == "__main__":
    main()
