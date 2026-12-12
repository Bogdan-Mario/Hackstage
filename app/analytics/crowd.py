"""Crowd rules on top of the density readings: heightened watch, overcrowding and queue alerts, quietest-place summary.

Counts only: no faces, no identities. The input is the reading the density worker already produces for each zone
(count, status green/amber/red, density); the output is plain event dicts for `events.ingest` plus a small attention state.
"""
from __future__ import annotations

import re
import time
import zlib


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def level(count: int, queue_people: int) -> str:
    """quiet / busy / full for a service zone (toilets, bar, food), from the queue size the team can handle."""
    return "quiet" if count < 0.5 * queue_people else "busy" if count < queue_people else "full"


class CrowdMonitor:
    """Per camera. `update` takes one zone reading and returns the events it triggers (open or cleared)."""

    def __init__(self, camera_id: str, cfg: dict):
        self.cam, self.c = camera_id, cfg
        self.z: dict[str, dict] = {}      # zone -> state
        self._n = 0

    def _state(self, zone: str) -> dict:
        return self.z.setdefault(zone, {"dense_since": None, "dense_ev": None, "dense_ok": None,
                                        "queue_since": None, "queue_ev": None, "queue_ok": None, "watch_until": -1e9,
                                        "status": "green", "type": None})

    def _event(self, etype: str, zone: str, zone_type: str, t: float, note: str, since: float, conf: float) -> dict:
        self._n += 1
        now = time.time()
        return {"type": etype, "event_id": f"evt-{self.cam}-{_slug(zone)}-{_slug(etype)}-{int(now)}-{self._n}",
                "camera_id": self.cam, "zone": zone, "zone_type": zone_type, "ts_start": now - (t - since), "ts_alert": now,
                "duration_s": round(t - since, 1), "confidence": conf, "track_id": zlib.crc32(f"{zone}".encode()) & 0x7FFFFFFF,
                "bbox": None, "note": note}

    @staticmethod
    def _clear(ev_id: str, reason: str, now: float) -> dict:
        return {"type": "cleared", "clears": ev_id, "reason": reason, "ts_alert": now}

    def update(self, t: float, zone: str, zone_type: str, r: dict) -> list[dict]:
        c, s, out = self.c, self._state(zone), []
        s["status"], s["type"] = r["status"], zone_type
        # 1. heightened watch: amber or red keeps the camera in a higher state for watch_hold_s after the last such reading
        if r["status"] in ("amber", "red"):
            s["watch_until"] = t + c["watch_hold_s"]
        # 2. very crowded (red) for dense_confirm_s -> tell the team; closes after recover_s below red
        if r["status"] == "red":
            s["dense_ok"] = None
            s["dense_since"] = t if s["dense_since"] is None else s["dense_since"]
            if s["dense_ev"] is None and t - s["dense_since"] >= c["dense_confirm_s"]:
                d = r.get("density_per_m2")
                out.append(self._event("crowd_density_high", zone, zone_type, t,
                                       f"About {r['count']} people in {zone}" + (f" ({d} per m²)." if d else "."), s["dense_since"], 0.9))
                s["dense_ev"] = out[-1]["event_id"]
        else:
            s["dense_since"] = None
            if s["dense_ev"]:
                s["dense_ok"] = t if s["dense_ok"] is None else s["dense_ok"]
                if t - s["dense_ok"] >= c["recover_s"]:
                    out.append(self._clear(s["dense_ev"], "crowd thinned out", time.time()))
                    s["dense_ev"], s["dense_ok"] = None, None
        # 3. queues at service places: a long line for queue_alert_s means something is wrong there
        rule = c["queue_types"].get(zone_type)
        if rule:
            n = r["count"]
            if n >= rule["people"]:
                s["queue_ok"] = None
                s["queue_since"] = t if s["queue_since"] is None else s["queue_since"]
                if s["queue_ev"] is None and t - s["queue_since"] >= c["queue_alert_s"]:
                    out.append(self._event("queue_overload", zone, zone_type, t,
                                           f"{n} people waiting at {zone} for {int(t - s['queue_since'])} s. {rule['hint']}",
                                           s["queue_since"], 0.85))
                    s["queue_ev"] = out[-1]["event_id"]
            else:
                s["queue_since"] = None
                if s["queue_ev"] and n < 0.7 * rule["people"]:
                    s["queue_ok"] = t if s["queue_ok"] is None else s["queue_ok"]
                    if t - s["queue_ok"] >= c["recover_s"]:
                        out.append(self._clear(s["queue_ev"], "queue got shorter", time.time()))
                        s["queue_ev"], s["queue_ok"] = None, None
        return out

    def attention(self, t: float) -> dict | None:
        """Heightened watch for this camera, or None. `zones` lists what triggered it."""
        hot = [z for z, s in self.z.items() if t < s["watch_until"]]
        if not hot:
            return None
        red = any(self.z[z]["status"] == "red" for z in hot)
        return {"camera": self.cam, "level": "high" if red else "raised", "zones": sorted(hot)}


def venue_summary(readings: list[dict], cfg: dict) -> list[dict]:
    """Quietest-place view for staff: for each service type, every zone with its queue level, and who to steer where.

    Staff-facing only; it is a suggestion for stewards and signage, nothing is sent to guests.
    """
    out = []
    for ztype, rule in cfg["queue_types"].items():
        zs = [r for r in readings if r.get("zone_type") == ztype]
        if not zs:
            continue
        rows = sorted(({"camera": r["camera"], "zone": r["zone"], "count": r["count"], "status": r["status"],
                        "level": level(r["count"], rule["people"]), "capacity": rule["people"]} for r in zs),
                      key=lambda x: x["count"] / x["capacity"])
        tip = None
        if len(rows) > 1 and rows[-1]["level"] in ("busy", "full") and rows[0]["level"] == "quiet":
            tip = f"Steer people from {rows[-1]['zone']} ({rows[-1]['count']}) to {rows[0]['zone']} ({rows[0]['count']})."
        out.append({"type": ztype, "places": rows, "suggestion": tip})
    return out
