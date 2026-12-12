"""Phone alerts for staff: which events buzz a phone, and how often. Counts and text only, no images, no identities.

Policy (configs/analytics.yaml, `phone_alerts`):
  tier 1 and 2 event types may push; everything else (queues, tailgating, face matches...) never does.
  - only events that are still `new` after console_first_s (nobody at the console took them), simulated ones never;
  - one push per event; at most one per camera and event type per cooldown_s;
  - at most cap_count pushes per cap_window_s; the rest become ONE "more alerts, open the console" push;
  - events older than max_age_s are ignored (a restart must not replay old alerts).

`PhonePolicy` is pure logic (easy to test); `PhoneAlerts` is the background thread that polls the event table and sends.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque

from app.analytics import events as ev_mod


def is_simulated(ev: dict) -> bool:
    return str(ev.get("id", "")).startswith("evt-sim-") or ev.get("note") == "simulated for demo"


class PhonePolicy:
    def __init__(self, cfg: dict, console_first_s: float | None = None):
        self.c = cfg
        self.tier = {t: int(n) for n, types in cfg["tiers"].items() for t in types}
        self.console_first_s = cfg["console_first_s"] if console_first_s is None else console_first_s
        self.handled: set[str] = set()
        self.last: dict[tuple, float] = {}
        self.sent: deque = deque()
        self.overflow = 0
        self.last_summary = -1e12

    def tick(self, events: list[dict], now: float) -> list[dict]:
        """Messages to send now: {"kind": "alert", "event": row} or {"kind": "summary", "n": count}."""
        out = []
        c = self.c
        for ev in sorted(events, key=lambda e: e["ts_alert"]):
            if ev["id"] in self.handled:
                continue
            if ev["type"] not in self.tier or is_simulated(ev) or ev["status"] != "new" or now - ev["ts_alert"] > c["max_age_s"]:
                self.handled.add(ev["id"])
                continue
            if now - ev["ts_alert"] < self.console_first_s:
                continue                                       # still waiting: someone at the console may take it
            self.handled.add(ev["id"])
            key = (ev["camera_id"], ev["type"])
            if now - self.last.get(key, -1e12) < c["cooldown_s"]:
                continue
            while self.sent and now - self.sent[0] > c["cap_window_s"]:
                self.sent.popleft()
            if len(self.sent) >= c["cap_count"]:
                self.overflow += 1
                continue
            self.sent.append(now)
            self.last[key] = now
            out.append({"kind": "alert", "event": ev})
        if self.overflow and now - self.last_summary >= c["cap_window_s"]:
            out.append({"kind": "summary", "n": self.overflow})
            self.overflow, self.last_summary = 0, now
        return out


def compose(msg: dict) -> tuple[str, str]:
    """Title and body of the push. Text only: what, where, when."""
    if msg["kind"] == "summary":
        n = msg["n"]
        return "More alerts", f"{n} more alert{'s' if n != 1 else ''} waiting. Open the console."
    ev = msg["event"]
    title = ev_mod.META.get(ev["type"], (ev["type"],))[0]
    where = ev["zone"] if ev.get("zone") and ev["zone"] != ev["camera_id"] else ev["camera_id"]
    when = time.strftime("%H:%M", time.localtime(ev["ts_alert"]))
    return title, f"{where} ({ev['camera_id']}) at {when}. Open the console."


class PhoneAlerts(threading.Thread):
    """Polls the event table every few seconds and pushes what the policy allows to every subscribed staff phone."""

    def __init__(self, hub, cfg: dict, send):
        """`send(subscription_json, title, body, url=, tag=) -> status` is passed in (app.notify), so this package never imports it."""
        super().__init__(daemon=True, name="phone-alerts")
        self.hub, self.send = hub, send
        override = os.environ.get("HS_PHONE_CONSOLE_FIRST_S")
        self.policy = PhonePolicy(cfg, float(override) if override not in (None, "") else None)
        self.stop_event = threading.Event()

    def run(self) -> None:
        while not self.stop_event.wait(3.0):
            try:
                devices = self.hub.db.staff_devices(subscribed_only=True)
                if not devices:
                    continue
                for msg in self.policy.tick(self.hub.db.list_events("new", 200), time.time()):
                    title, body = compose(msg)
                    eid = msg["event"]["id"] if msg["kind"] == "alert" else None
                    for d in devices:
                        status = self.send(d["push_sub"], title, body, url=f"/s/{d['token']}" + (f"?e={eid}" if eid else ""), tag=msg["event"]["type"] if eid else "summary")
                        self.hub.db.add_phone_alert(d["id"], eid, title, body, status)
                        if status == "expired":            # the phone unsubscribed: stop pushing to it
                            self.hub.db.clear_staff_push(d["id"])
                        self.hub.db.audit("system", "phone_push", f"{eid or 'summary'} {d['name']} {status}")
            except Exception:                                  # a push problem must never stop the loop
                continue
