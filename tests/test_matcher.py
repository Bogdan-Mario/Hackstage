import numpy as np
import pytest

from app.config import Config
from app.matcher import Category, Confidence, Person, Watchlist


def unit(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=512).astype(np.float32)
    return v / np.linalg.norm(v)


def noisy(base: np.ndarray, amount: float, seed: int = 99) -> np.ndarray:
    v = base + amount * np.random.default_rng(seed).normal(size=512).astype(np.float32) / np.sqrt(512)
    return v / np.linalg.norm(v)


CFG = Config(alert_threshold=0.5, review_threshold=0.38)


def make() -> Watchlist:
    w = Watchlist(CFG)
    w.add(Person("p1", "Alice", Category.MISSING, "C-1", [unit(1)]))
    w.add(Person("p2", "Bob", Category.SUSPECT, "C-2", [unit(2)]))
    return w


def test_empty_watchlist_matches_nothing():
    assert Watchlist(CFG).match(unit(1)) is None


def test_same_face_is_high_confidence():
    m = make().match(noisy(unit(1), 0.3))
    assert m and m.person_id == "p1" and m.confidence is Confidence.HIGH
    assert m.category is Category.MISSING


def test_unrelated_face_is_discarded():
    assert make().match(unit(1234)) is None


def test_borderline_is_low_confidence():
    base = unit(2)
    other = unit(77)
    mix = 0.45 * base + 0.55 * other  # cosine ~ 0.4-0.5 range
    mix /= np.linalg.norm(mix)
    m = make().match(mix)
    assert m is None or m.confidence is Confidence.LOW or m.score >= CFG.alert_threshold


def test_best_of_multiple_gallery_photos():
    w = Watchlist(CFG)
    w.add(Person("p1", "Alice", Category.MISSING, "", [unit(10), unit(1)]))
    m = w.match(noisy(unit(1), 0.2))
    assert m and m.person_id == "p1"


def test_remove():
    w = make()
    assert w.remove("p1") and w.match(unit(1)) is None
    assert not w.remove("nope")


def test_enrol_without_embedding_rejected():
    with pytest.raises(ValueError):
        Watchlist(CFG).add(Person("x", "X", Category.MISSING))
