"""Friend ping: a member of a group asks another member of the same group where they are.

Privacy by design:
  - consent per request: the friend's phone only buzzes; they choose whether to answer, and can switch pings off;
  - the answer is an area NAME from a fixed list (or "on my way" / "not now"): no GPS, no tracking, no stored position;
  - only people in the same group, who joined it themselves, can reach each other;
  - limits against harassment (a cooldown per pair, a cap per person) and everything is deleted after expire_s.
"""
from __future__ import annotations

import time

from app.notify import MEETING_POINT

SPECIAL = {"on_my_way": f"on the way to {MEETING_POINT}", "cant_now": "not able to talk right now"}


def allowed_answers(zones: list[str]) -> list[dict]:
    return [{"id": z, "label": f"I'm near {z}"} for z in zones] + [
        {"id": "on_my_way", "label": f"I'm on my way to {MEETING_POINT}"}, {"id": "cant_now", "label": "Not now"}]


def answer_text(name: str, answer: str) -> str:
    return f"{name} is {SPECIAL[answer]}." if answer in SPECIAL else f"{name} is near {answer}."


def check_limits(db, cfg: dict, from_id: str, to_id: str, now: float | None = None) -> str | None:
    """None if the ping may go out, otherwise the reason (shown to the sender)."""
    now = time.time() if now is None else now
    last = db.last_ping(from_id, to_id)
    if last is not None and now - last < cfg["pair_cooldown_s"]:
        return f"You pinged them a moment ago. Try again in {int(cfg['pair_cooldown_s'] - (now - last)) + 1} seconds."
    if db.pings_count_from(from_id, now - cfg["person_window_s"]) >= cfg["person_max"]:
        return "You have sent a lot of pings. Please wait a few minutes."
    return None
