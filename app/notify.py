"""Tell a missing person's friends when security has CONFIRMED a sighting.

Privacy rules (deliberate):
  * only after a human operator confirms the alert, never on a raw detection (a false alert would leak a location)
  * only for people on the watchlist as *missing*, never for persons of interest
  * the message carries the area and time only: no photo, no face data
  * friends are members of a group they joined themselves; each message is sent once per alert and friend

Delivery channels:
  inbox    always on: the message shows on the friend's phone page (/m/<token>), which can raise a browser
           notification and vibrate while it is open
  webpush  prepared: if the friend allowed push AND pywebpush + VAPID keys are configured
           (HS_VAPID_PRIVATE_KEY, HS_VAPID_SUBJECT) it is also pushed to the phone while the page is closed
"""
from __future__ import annotations

import json
import os
import time

from app.db import Database

MEETING_POINT = os.environ.get("HS_MEETING_POINT", "the Info Point")


def compose(missing_name: str, camera: str, ts: float) -> tuple[str, str]:
    when = time.strftime("%H:%M", time.localtime(ts))
    title = f"{missing_name} has been found"
    body = (f"Festival security confirmed {missing_name} was seen near {camera} at {when}. "
            f"Please meet them at {MEETING_POINT}.")
    return title, body


def _webpush(sub_json: str, title: str, body: str, url: str | None = None, tag: str | None = None) -> str:
    """'sent', 'failed', 'expired' (the push service says the phone unsubscribed: forget it) or 'unconfigured'.
    Never raises: a broken push must not block the inbox message."""
    key = os.environ.get("HS_VAPID_PRIVATE_KEY")
    if not key:
        return "unconfigured"
    try:
        from pywebpush import webpush
    except ImportError:
        return "unconfigured"
    try:
        webpush(json.loads(sub_json), json.dumps({"title": title, "body": body, "url": url, "tag": tag}), vapid_private_key=key,
                vapid_claims={"sub": os.environ.get("HS_VAPID_SUBJECT", "mailto:security@example.org")})
        return "sent"
    except Exception as e:  # expired subscription, offline, bad key
        status = getattr(getattr(e, "response", None), "status_code", None)
        return "expired" if status in (404, 410) else "failed"


def on_confirmed(db: Database, alert: dict) -> int:
    """Notify the friends of the person in a confirmed alert. Returns how many friends were told."""
    if alert.get("category") != "missing":
        return 0
    told = 0
    for f in db.friends_of(alert["person_id"]):
        if db.has_notification(alert["id"], f["member_id"]):  # undo + re-confirm must not message twice
            continue
        title, body = compose(f["missing_name"], alert["camera"], alert["ts"])
        db.add_notification(f["group_id"], f["member_id"], alert["id"], title, body, "inbox", "delivered")
        if f["push_sub"]:
            status = _webpush(f["push_sub"], title, body)
            if status == "expired":   # the phone unsubscribed or reinstalled: stop trying (the inbox still has it)
                db.clear_member_push(f["member_id"])
            if status != "unconfigured":
                db.add_notification(f["group_id"], f["member_id"], alert["id"], title, body, "webpush", status)
        told += 1
    return told
