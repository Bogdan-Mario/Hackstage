import threading
from pathlib import Path

import cv2
import pytest

from app.engine import FaceEngine
from app.enroll import embedding_from_image
from app.search import search_video

VIDEO = "data/video/synthetic_gate.mp4"
REFS = Path("data/demo/watchlist/missing/MISSING-03")


@pytest.fixture(scope="module")
def engine():
    if not any(REFS.glob("*.jpg")):
        pytest.skip('needs data/demo (built from LFW, see README "Run"); not in the repo, so CI skips it')
    return FaceEngine()


def test_finds_planted_person_in_expected_window(engine):
    q = [embedding_from_image(engine, cv2.imread(str(p))) for p in sorted(REFS.glob("*.jpg"))]
    res = search_video(engine, threading.Lock(), q, VIDEO, threshold=0.5, start_s=30, end_s=50)
    assert res, "planted person not found"
    top = max(res, key=lambda s: s.best_score)
    assert 36 <= top.best_time <= 46  # MISSING-03 walks through ~36.5s-44s
    assert top.thumb_jpg and top.best_score >= 0.5


def test_other_window_has_no_sighting(engine):
    q = [embedding_from_image(engine, cv2.imread(str(p))) for p in sorted(REFS.glob("*.jpg"))]
    assert search_video(engine, threading.Lock(), q, VIDEO, threshold=0.5, start_s=0, end_s=20) == []


def test_bad_video_raises(engine):
    with pytest.raises(ValueError):
        search_video(engine, threading.Lock(), [embedding_from_image(engine, cv2.imread(str(next(REFS.glob("*.jpg")))))], "nope.mp4")
