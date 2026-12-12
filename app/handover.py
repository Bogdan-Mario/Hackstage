"""Shift handover report: what happened in the last hours and what the next shift takes over.

Built from what is already stored: face alerts (cases), safety events with their action history (response times),
false-alarm reasons, camera outages from the audit log, and who did what. Text and numbers only, no images.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from app.analytics import events as ev_mod

FIRST_RESPONSE = ("acknowledge", "dispatch", "resolve", "false_alarm")   # any of these means a person looked at it
CLOSING = ("resolve", "false_alarm")


def percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in 0..100); None when there are no values."""
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def _times(values: list[float]) -> dict:
    return {"n": len(values), "median_s": percentile(values, 50), "p90_s": percentile(values, 90)}


def build_handover(db, people: dict[str, dict], since: float, until: float, devices: dict[str, str] | None = None) -> dict:
    """people: watchlist person id -> {name, category, case_id}. devices: staff device id -> name."""
    devices = devices or {}
    # ---- face cases ----
    cases: dict[str, dict] = {}
    for a in db.alerts_between(since, until):
        c = cases.setdefault(a["person_id"], {"person_id": a["person_id"], "name": a["name"], "category": a["category"],
                                              "case_id": a["case_id"], "sightings": 0, "pending": 0, "confirmed": 0,
                                              "dismissed": 0, "cameras": [], "reviewed_by": set()})
        c["sightings"] += 1
        c[a["status"]] = c.get(a["status"], 0) + 1
        if a["camera"] not in c["cameras"]:
            c["cameras"].append(a["camera"])
        c["last_ts"], c["last_camera"] = a["ts"], a["camera"]
        if a.get("reviewed_by"):
            c["reviewed_by"].add(a["reviewed_by"])
    for c in cases.values():
        c["reviewed_by"] = sorted(c["reviewed_by"])
        c["still_on_watchlist"] = c["person_id"] in people
    # ---- safety events and response times ----
    evs = db.events_between(since, until)
    acts = defaultdict(list)
    for a in db.event_actions([e["id"] for e in evs]):
        acts[a["event_id"]].append(a)
    by_type: dict[str, dict] = {}
    ack_all, res_all = [], []
    staff = defaultdict(lambda: {"actions": 0, "first_responses": [], "accepted": []})
    reasons = Counter()
    open_items, assignments = [], []
    for e in evs:
        t = by_type.setdefault(e["type"], {"type": e["type"], "title": ev_mod.META.get(e["type"], (e["type"],))[0],
                                           "total": 0, "statuses": Counter(), "ack": [], "resolve": []})
        t["total"] += 1
        t["statuses"][e["status"]] += 1
        history = acts.get(e["id"], [])
        for a in history:
            staff[a["actor"]]["actions"] += 1
        first = next((a for a in history if a["action"] in FIRST_RESPONSE), None)
        close = next((a for a in history if a["action"] in CLOSING), None)
        if first:
            dt = max(0.0, first["ts"] - e["ts_alert"])
            t["ack"].append(dt)
            ack_all.append(dt)
            staff[first["actor"]]["first_responses"].append(dt)
        if close:
            dt = max(0.0, close["ts"] - e["ts_alert"])
            t["resolve"].append(dt)
            res_all.append(dt)
        if e["status"] == "false_alarm":
            reasons[e.get("reason") or "other"] += 1
        if e.get("assigned_to"):
            dispatched = next((a for a in history if a["action"] == "dispatch"), None)
            accepted = next((a for a in history if a["action"] == "accepted"), None)
            wait = round(accepted["ts"] - dispatched["ts"], 1) if dispatched and accepted else None
            name = devices.get(e["assigned_to"], e["assigned_to"])
            if wait is not None:
                staff[f"phone:{name}"]["accepted"].append(wait)
            assignments.append({"event_id": e["id"], "title": t["title"], "to": name, "ts": e.get("assigned_ts"),
                                "accepted_after_s": wait, "status": e["status"]})
        if e["status"] in ev_mod.OPEN:
            open_items.append({"id": e["id"], "title": t["title"], "type": e["type"], "camera_id": e["camera_id"],
                               "zone": e["zone"], "ts_alert": e["ts_alert"], "status": e["status"], "note": e.get("note"),
                               "assigned_to": devices.get(e.get("assigned_to") or "", e.get("assigned_to")),
                               "waiting_s": round(until - e["ts_alert"])})
    types_out = []
    for t in sorted(by_type.values(), key=lambda x: -x["total"]):
        types_out.append({"type": t["type"], "title": t["title"], "total": t["total"], "statuses": dict(t["statuses"]),
                          "time_to_first_response": _times(t["ack"]), "time_to_close": _times(t["resolve"])})
    # ---- camera outages (written by the camera threads, see CameraWorker._set_status) ----
    outages = []
    for a in db.audit_between(since, until, "camera_status"):
        cam, _, status = a["detail"].partition(" ")
        outages.append({"ts": a["ts"], "camera": cam, "status": status})
    staff_out = [{"actor": k, "actions": v["actions"], "first_responses": len(v["first_responses"]),
                  "median_first_response_s": percentile(v["first_responses"], 50),
                  "median_accept_s": percentile(v["accepted"], 50), "via": "phone" if k.startswith("phone:") else "console"}
                 for k, v in sorted(staff.items(), key=lambda kv: -kv[1]["actions"])]
    return {
        "since": since, "until": until,
        "totals": {"face_alerts": sum(c["sightings"] for c in cases.values()), "cases": len(cases), "events": len(evs),
                   "open": len(open_items), "false_alarms": sum(reasons.values()),
                   "time_to_first_response": _times(ack_all), "time_to_close": _times(res_all)},
        "cases": sorted(cases.values(), key=lambda c: -c.get("last_ts", 0)),
        "events_by_type": types_out,
        "false_alarm_reasons": dict(reasons.most_common()),
        "open_items": sorted(open_items, key=lambda o: o["ts_alert"]),
        "assignments": assignments,
        "camera_outages": outages,
        "staff": staff_out,
    }
