"""Shared fixtures. Face tests use committed ChokePoint data (CC BY-NC 4.0), so they run on every machine and in CI.

The face model (InsightFace buffalo_l, ~280 MB) downloads into ~/.insightface on first use; CI caches it.
"""
import json
from pathlib import Path

import pytest

WATCHLIST = Path("data/chokepoint/watchlist/missing")
FACE_PHOTO = WATCHLIST / "ID0003" / "neutral.jpg"          # a clear, frontal enrolment photo
GATE_VIDEO = Path("data/video/chokepoint_P1E_S1_C1.mp4")    # people walking through a gate, one at a time
GATE_TRUTH = Path("data/video/chokepoint_P1E_S1_C1.truth.json")


def truth(name: str) -> tuple[float, float]:
    """(start, end) seconds when a person is on screen in the gate video, from its ground-truth file."""
    row = next(r for r in json.loads(GATE_TRUTH.read_text()) if r["name"] == name)
    return row["start"], row["start"] + row["dur"]


@pytest.fixture(scope="session")
def face_engine():
    """One face engine for the whole run (loading it takes seconds); on whatever device app/accel.py picks."""
    if not FACE_PHOTO.exists():
        pytest.skip("needs the committed ChokePoint data in data/chokepoint (sparse checkout without data/?)")
    from app.engine import FaceEngine
    return FaceEngine()
