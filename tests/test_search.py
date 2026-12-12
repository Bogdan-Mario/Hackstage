"""Footage search on the committed ChokePoint gate clip, checked against its ground-truth file."""
import threading

import cv2
import pytest

from app.enroll import embedding_from_image
from app.search import search_video
from tests.conftest import GATE_VIDEO, WATCHLIST, truth

PERSON = "ID0003"   # on the watchlist; walks through the gate once


@pytest.fixture(scope="module")
def query(face_engine):
    refs = sorted((WATCHLIST / PERSON).glob("*.jpg"))
    return [embedding_from_image(face_engine, cv2.imread(str(p))) for p in refs]


def test_finds_the_person_when_they_walk_through(face_engine, query):
    start, end = truth(PERSON)
    res = search_video(face_engine, threading.Lock(), query, str(GATE_VIDEO), threshold=0.5, start_s=0, end_s=end + 5)
    assert res, f"{PERSON} not found"
    top = max(res, key=lambda s: s.best_score)
    assert start - 1 <= top.best_time <= end + 1, (top.best_time, start, end)
    assert top.thumb_jpg[:2] == b"\xff\xd8" and top.best_score >= 0.5


def test_no_sighting_while_only_other_people_walk_through(face_engine, query):
    # ten other people (bystanders and other watchlist entries) cross the gate here: none may be mistaken for ID0003
    _, end = truth(PERSON)
    s, e = end + 3, truth("ID0023")[1]
    assert search_video(face_engine, threading.Lock(), query, str(GATE_VIDEO), threshold=0.5, start_s=s, end_s=e) == []


def test_bad_video_raises(face_engine, query):
    with pytest.raises(ValueError):
        search_video(face_engine, threading.Lock(), query, "nope.mp4")
