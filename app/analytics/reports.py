"""Problem reports from phones: fixed categories, a zone, an optional short note. No photo, no name, no phone number.

The page is open to anyone with the link, so it is built to resist abuse: a rate limit per phone and overall, a honeypot field,
repeat reports of the same thing in the same zone merged into ONE event with a count, and a note that is cleaned and capped.
"""
from __future__ import annotations

import re
import threading
import time
import zlib
from collections import defaultdict, deque

CAMERA = "phone-report"          # reports have no camera; this id groups them in the event list
_CONTROL = re.compile(r"[\x00-\x1f\x7f<>]")


def clean_note(text: str | None, limit: int) -> str:
    """Single line, no control characters or angle brackets, capped. The console shows it as plain text only."""
    return _CONTROL.sub(" ", text or "").strip()[:limit].strip()


class ReportLimiter:
    """Sliding-window limits per client and overall. Thread safe; client = the address the request came from."""

    def __init__(self, per_person_max: int, per_person_window_s: float, global_max: int):
        self.p_max, self.window, self.g_max = per_person_max, per_person_window_s, global_max
        self.by_client: dict[str, deque] = defaultdict(deque)
        self.all: deque = deque()
        self.lock = threading.Lock()

    def allow(self, client: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self.lock:
            for q in (self.by_client[client], self.all):
                while q and now - q[0] > self.window:
                    q.popleft()
            if len(self.by_client[client]) >= self.p_max or len(self.all) >= self.g_max:
                return False
            self.by_client[client].append(now)
            self.all.append(now)
            if len(self.by_client) > 5000:                         # forget idle clients
                for k in [k for k, q in self.by_client.items() if not q]:
                    del self.by_client[k]
            return True


def build_event(cfg: dict, category: str, zone: str, note: str, now: float, n: int) -> dict:
    etype = cfg["categories"][category]["type"]
    return {"type": etype, "event_id": f"evt-report-{int(now * 1000)}-{n}", "camera_id": CAMERA, "zone": zone, "zone_type": "report",
            "ts_start": now, "ts_alert": now, "duration_s": 0.0, "confidence": None,
            "track_id": zlib.crc32(f"{zone}|{etype}".encode()) & 0x7FFFFFFF, "bbox": None,
            "note": "1 report from a guest." + (f" Note: {note}" if note else "")}


def count_in(note: str | None) -> int:
    """How many reports an event note already says it holds ('3 reports from guests.' -> 3; otherwise 1)."""
    m = re.match(r"(\d+) reports?", note or "")
    return int(m.group(1)) if m else 1


def merged_note(count: int, first_note: str | None) -> str:
    base = f"{count} reports from guests."
    m = re.search(r"[Nn]ote: (.*)$", first_note or "")
    return base + (f" First note: {m.group(1)}" if m else "")
