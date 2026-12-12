"""Watchlist matching. Compares faces ONLY against enrolled persons; everything else is discarded."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from app.config import CONFIG, Config


class Category(str, Enum):
    MISSING = "missing"
    SUSPECT = "suspect"


class Confidence(str, Enum):
    HIGH = "high"
    LOW = "low"


@dataclass
class Person:
    id: str
    name: str
    category: Category
    case_id: str = ""
    embeddings: list[np.ndarray] = field(default_factory=list)
    thumb: bytes = field(default=b"", repr=False)  # small face crop so operators can compare
    attrs: dict = field(default_factory=dict)       # ID-card fields: height_cm, hair, eyes (all optional)


@dataclass(frozen=True)
class Match:
    person_id: str
    name: str
    category: Category
    case_id: str
    score: float
    confidence: Confidence


class Watchlist:
    """Thread-safe in-memory gallery. A watchlist is tiny (<1000 faces) so brute force is instant."""

    def __init__(self, config: Config = CONFIG):
        self.config = config
        self._people: dict[str, Person] = {}
        self._lock = threading.RLock()
        self._ids: list[str] = []
        self._matrix = np.zeros((0, 512), dtype=np.float32)

    def __len__(self) -> int:
        return len(self._people)

    def people(self) -> list[Person]:
        with self._lock:
            return list(self._people.values())

    def add(self, person: Person) -> None:
        if not person.embeddings:
            raise ValueError("cannot enrol a person without at least one face embedding")
        with self._lock:
            self._people[person.id] = person
            self._rebuild()

    def get(self, person_id: str) -> Person | None:
        with self._lock:
            return self._people.get(person_id)

    def remove(self, person_id: str) -> bool:
        with self._lock:
            removed = self._people.pop(person_id, None) is not None
            self._rebuild()
            return removed

    def _rebuild(self) -> None:
        ids, rows = [], []
        for p in self._people.values():
            for e in p.embeddings:
                ids.append(p.id)
                rows.append(e)
        self._ids = ids
        self._matrix = np.stack(rows).astype(np.float32) if rows else np.zeros((0, 512), np.float32)

    def match(self, embedding: np.ndarray) -> Match | None:
        """Best watchlist match above the review threshold, else None (face is then discarded)."""
        with self._lock:
            if not len(self._ids):
                return None
            sims = self._matrix @ embedding
            i = int(np.argmax(sims))
            score = float(sims[i])
            if score < self.config.review_threshold:
                return None
            p = self._people[self._ids[i]]
            conf = Confidence.HIGH if score >= self.config.alert_threshold else Confidence.LOW
            return Match(p.id, p.name, p.category, p.case_id, score, conf)
