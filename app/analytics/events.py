"""Safety-event lifecycle for the operator queue (design doc, Feature 3).

new -> acknowledged -> dispatched -> resolved, or false_alarm (with a reason tag, kept as a labelled negative).
Duplicate events for the same track are suppressed, and an event whose person got up before anyone acted on it is
closed automatically. The system never dispatches by itself: dispatch is always an operator action.

`db` is passed in (duck-typed) so this package never imports the face-related modules.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime, timezone

ACTIONS = {"acknowledge": "acknowledged", "dispatch": "dispatched", "false_alarm": "false_alarm", "resolve": "resolved"}
OPEN = ("new", "acknowledged", "dispatched")
_ALLOWED = {"new": {"acknowledge", "dispatch", "false_alarm", "resolve"},
            "acknowledged": {"dispatch", "false_alarm", "resolve"},
            "dispatched": {"resolve", "false_alarm"}}
FALSE_ALARM_REASONS = ("sitting_group", "crowd_surfing", "dancing", "kneeling", "picking_up", "photographer",
                       "asleep", "lighting_or_glare", "authorised_person", "owner_nearby", "camera_work",
                       "planned_or_drill", "other")

# What the operator sees for each event type: a plain title, the one-line meaning, and what dispatching sends.
META = {
    "person_down_still": ("Person down and not moving", "Someone has been lying still.", "Dispatch medic"),
    "possible_fall": ("Possible fall", "Someone may have fallen.", "Dispatch medic"),
    "unattended_bag": ("Bag left alone", "A bag has not moved and nobody is near it. Look before anyone touches it.", "Send security"),
    "restricted_area_entry": ("Person in a restricted area", "Someone is inside an area marked as off limits. The system cannot tell whether they are allowed.", "Send security"),
    "camera_tamper": ("Camera covered, blurred or moved", "A camera has stopped showing what it normally shows.", "Send security to the camera"),
    "tailgating_suspected": ("Possible tailgating at a door", "More people came through a controlled door than passes were accepted.", "Send security to the door"),
    "report_medical": ("Medical help requested (guest report)", "A person on site reported that someone needs a medic. Not checked by a camera.", "Dispatch medic"),
    "report_fire": ("Fire or smoke reported (guest report)", "A person on site reported fire or smoke. Not checked by a camera.", "Send security"),
    "report_lost_child": ("Lost child reported (guest report)", "A person on site reported a lost child. Not checked by a camera.", "Send staff"),
    "report_security": ("Fight, theft or threat reported (guest report)", "A person on site reported a security problem. Not checked by a camera.", "Send security"),
    "report_suspicious": ("Suspicious bag or behaviour reported (guest report)", "A person on site reported something suspicious. Not checked by a camera.", "Send security"),
    "crowd_density_high": ("Zone is very crowded", "A zone has stayed above the safe crowd density.", "Send stewards"),
    "queue_overload": ("Long queue building", "A line at a toilet, bar or food stand has stayed over its limit.", "Send staff"),
    "crowd_panic": ("Crowd suddenly running", "Many people started moving much faster than normal here.", "Send security"),
}


def decorate(row: dict) -> dict:
    """Add title, meaning and dispatch button text to an event row for the UI."""
    title, meaning, button = META.get(row["type"], (row["type"], "", "Dispatch"))
    return {**row, "title": title, "meaning": meaning, "dispatch_label": button}


class EventError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _overlap(a, b) -> float:
    """IoU of two [x, y, w, h] boxes (0 when either is missing)."""
    if not a or not b:
        return 0.0
    iw = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    ih = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    return inter / (a[2] * a[3] + b[2] * b[3] - inter)


def ingest(db, cfg: dict, ev: dict) -> dict | None:
    """Store a detector event. Returns the stored/updated row, or None when it was a duplicate."""
    if ev["type"] == "cleared":
        target = db.get_event(ev["clears"])
        if not target or target["status"] not in OPEN:
            return None
        why = ev.get("reason", "got up")
        if target["type"] in ("person_down_still", "possible_fall"):
            why = f"person {why}"
        if target["status"] == "new":
            return db.update_event(target["id"], status="auto_cleared", note=why, handled_by="system",
                                   handled_ts=ev["ts_alert"])
        return db.update_event(target["id"], note=why)
    if db.get_event(ev["event_id"]):
        return None
    since = ev["ts_alert"] - cfg["alerts"]["duplicate_suppress_s"]
    if any(r["track_id"] == ev["track_id"] or _overlap(r["bbox"], ev.get("bbox")) >= 0.3
           for r in db.recent_events(ev["camera_id"], ev["type"], since)):
        return None          # same person, or the same spot (a track id can change when someone is briefly hidden)
    row = {"id": ev["event_id"], "type": ev["type"], "camera_id": ev["camera_id"], "zone": ev.get("zone"),
           "zone_type": ev.get("zone_type"), "ts_start": ev["ts_start"], "ts_alert": ev["ts_alert"],
           "duration_s": ev.get("duration_s"), "confidence": ev.get("confidence"), "track_id": ev["track_id"],
           "bbox": ev.get("bbox"), "snapshot": ev.get("snapshot"), "clip": ev.get("clip")}
    db.save_event(row)
    note = ev.get("note")
    if not note and ev.get("kind"):
        note = f"The camera looks {ev['kind']}."
    if not note and ev.get("object"):
        note = f"Detected as a {ev['object']}."
    if not note and ev.get("speed_ratio"):
        note = f"Movement is {ev['speed_ratio']}x faster than normal here."
    if note:
        db.update_event(row["id"], note=note)
    return db.get_event(row["id"])


def act(db, event_id: str, action: str, actor: str, reason: str | None = None, note: str | None = None,
        device_id: str | None = None) -> dict:
    """Carry out an operator action. Each one is recorded in event_actions (response times for the handover report);
    `device_id` is the staff phone that acted or that a dispatch was sent to."""
    if action not in ACTIONS:
        raise EventError(404, f"action must be one of {', '.join(ACTIONS)}")
    ev = db.get_event(event_id)
    if ev is None:
        raise EventError(404, "no such event")
    if action not in _ALLOWED.get(ev["status"], set()):
        raise EventError(409, f"cannot {action} an event that is {ev['status']}")
    if action == "false_alarm" and reason not in FALSE_ALARM_REASONS:
        raise EventError(422, f"a false alarm needs a reason: {', '.join(FALSE_ALARM_REASONS)}")
    # only from the state we checked: if someone else acted in between, this one loses instead of acting twice
    row = db.transition_event(event_id, (ev["status"],), status=ACTIONS[action],
                              reason=reason if action == "false_alarm" else ev["reason"],
                              note=(note or ev["note"]), handled_by=actor, handled_ts=time.time())
    if row is None:
        now = db.get_event(event_id)
        raise EventError(409, f"someone else already changed this event (it is {now['status'] if now else 'gone'})")
    db.audit(actor, f"event_{action}", f"{event_id} {ev['type']} {ev['camera_id']}" + (f" reason={reason}" if reason else ""))
    db.add_event_action(event_id, action, actor, reason if action == "false_alarm" else None, device_id)
    return row


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_spec(row: dict) -> dict:
    """The event JSON format from the design doc."""
    base = lambda p: os.path.basename(p) if p else None
    return {"event_id": row["id"], "type": row["type"], "camera_id": row["camera_id"], "zone": row["zone"],
            "ts_start": _iso(row["ts_start"]), "ts_alert": _iso(row["ts_alert"]), "duration_s": row["duration_s"],
            "confidence": row["confidence"], "track_id": row["track_id"], "bbox": row["bbox"],
            "snapshot": base(row["snapshot"]), "clip": base(row["clip"])}


def dispatch_payload(row: dict, operator: str) -> dict:
    """What leaves the building on dispatch: text and ids only, no image and nothing about who the person is."""
    what = META.get(row["type"], (row["type"],))[0]
    ask = {"unattended_bag": "Please send security to check it. Do not touch it.",
           "restricted_area_entry": "Please send security to check.", "camera_tamper": "Please send security to check the camera.",
           "crowd_panic": "Please send security to check.",
           "crowd_density_high": "Please send stewards to ease the crowd.",
           "report_medical": "Please send a medic.", "report_fire": "Please send security to check for fire or smoke.",
           "report_lost_child": "Please send staff to help.", "report_security": "Please send security to check.",
           "report_suspicious": "Please send security to check.",
           "queue_overload": "Please send staff to the queue.",
           "tailgating_suspected": "Please send security to the door."}.get(row["type"], "Please send a medic.")
    return {"event_id": row["id"], "type": row["type"], "camera_id": row["camera_id"], "zone": row["zone"],
            "ts_alert": _iso(row["ts_alert"]), "confidence": row["confidence"], "dispatched_by": operator,
            "message": f"{what} in {row['zone'] or row['camera_id']} ({row['camera_id']}). {ask}"}


def post_webhook(url: str, payload: dict, timeout: float = 3.0) -> str:
    """'sent' or 'failed: why'. Never raises: a down chat gateway must not stop the operator's action."""
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return "sent" if r.status < 300 else f"failed: HTTP {r.status}"
    except Exception as e:  # noqa: BLE001 - report any delivery problem to the operator
        return f"failed: {type(e).__name__}"
