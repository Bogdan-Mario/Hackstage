"""SQLite persistence: watchlist, alerts, audit log. Only matched-candidate snapshots are stored."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from app.matcher import Category, Person

SCHEMA = """
CREATE TABLE IF NOT EXISTS persons(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, case_id TEXT NOT NULL,
  embeddings BLOB NOT NULL, n_emb INTEGER NOT NULL, created REAL NOT NULL, thumb BLOB);
CREATE TABLE IF NOT EXISTS alerts(
  id TEXT PRIMARY KEY, ts REAL NOT NULL, camera TEXT NOT NULL, person_id TEXT NOT NULL,
  name TEXT NOT NULL, category TEXT NOT NULL, case_id TEXT NOT NULL, score REAL NOT NULL,
  confidence TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', snapshot TEXT,
  reviewed_by TEXT, reviewed_ts REAL);
CREATE TABLE IF NOT EXISTS groups(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS group_members(
  id TEXT PRIMARY KEY, group_id TEXT NOT NULL, name TEXT NOT NULL, person_id TEXT,
  token TEXT UNIQUE NOT NULL, push_sub TEXT, photo BLOB);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, group_id TEXT NOT NULL, member_id TEXT NOT NULL,
  alert_id TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, channel TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY, type TEXT NOT NULL, camera_id TEXT NOT NULL, zone TEXT, zone_type TEXT,
  ts_start REAL NOT NULL, ts_alert REAL NOT NULL, duration_s REAL, confidence REAL, track_id INTEGER, bbox TEXT,
  status TEXT NOT NULL DEFAULT 'new', reason TEXT, note TEXT, snapshot TEXT, clip TEXT,
  handled_by TEXT, handled_ts REAL);
CREATE TABLE IF NOT EXISTS pings(
  id TEXT PRIMARY KEY, ts REAL NOT NULL, group_id TEXT NOT NULL, from_id TEXT NOT NULL, to_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'sent', answer TEXT, answered_ts REAL);
CREATE TABLE IF NOT EXISTS staff_devices(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, token TEXT UNIQUE NOT NULL, push_sub TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS phone_alerts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, device_id TEXT NOT NULL, event_id TEXT,
  title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor TEXT NOT NULL,
  action TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS event_actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL, ts REAL NOT NULL, action TEXT NOT NULL,
  actor TEXT NOT NULL, reason TEXT, device_id TEXT);
CREATE INDEX IF NOT EXISTS event_actions_ts ON event_actions(ts);
CREATE INDEX IF NOT EXISTS event_actions_event ON event_actions(event_id);
CREATE INDEX IF NOT EXISTS alerts_person_ts ON alerts(person_id, ts);
CREATE INDEX IF NOT EXISTS events_status_ts ON events(status, ts_alert);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts_alert);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts);
"""


class Database:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._c = sqlite3.connect(path, check_same_thread=False)
        self._c.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self.on_event = None   # optional callback(row) for each newly stored safety event (the hub pushes it to /ws)
        with self._lock:
            # WAL: readers do not wait for a writer, and a commit is one append instead of a full journal rewrite.
            # Many camera, watcher and request threads write here, so this keeps every one of them short.
            self._c.execute("PRAGMA journal_mode=WAL")
            self._c.execute("PRAGMA synchronous=NORMAL")
            self._c.execute("PRAGMA busy_timeout=5000")
            self._c.executescript(SCHEMA)
            cols = [r["name"] for r in self._c.execute("PRAGMA table_info(persons)")]
            if "thumb" not in cols:  # migrate databases created before thumbnails existed
                self._c.execute("ALTER TABLE persons ADD COLUMN thumb BLOB")
            if "attrs" not in cols:  # ID-card attributes (height, hair, eyes) as JSON
                self._c.execute("ALTER TABLE persons ADD COLUMN attrs TEXT")
            mcols = [r["name"] for r in self._c.execute("PRAGMA table_info(group_members)")]
            if "mute_pings" not in mcols:  # a friend can switch pings off
                self._c.execute("ALTER TABLE group_members ADD COLUMN mute_pings INTEGER NOT NULL DEFAULT 0")
            scols = [r["name"] for r in self._c.execute("PRAGMA table_info(staff_devices)")]
            for col, decl in (("post", "TEXT"), ("status", "TEXT NOT NULL DEFAULT 'available'"), ("status_ts", "REAL")):
                if col not in scols:   # where a steward is posted and whether they are free (dispatch by location)
                    self._c.execute(f"ALTER TABLE staff_devices ADD COLUMN {col} {decl}")
            ecols = [r["name"] for r in self._c.execute("PRAGMA table_info(events)")]
            for col, decl in (("assigned_to", "TEXT"), ("assigned_ts", "REAL")):
                if col not in ecols:   # the staff phone an event was dispatched to
                    self._c.execute(f"ALTER TABLE events ADD COLUMN {col} {decl}")
            acols = [r["name"] for r in self._c.execute("PRAGMA table_info(alerts)")]
            if "attr_check" not in acols:  # result of comparing the sighting with the ID card, as JSON
                self._c.execute("ALTER TABLE alerts ADD COLUMN attr_check TEXT")
            self._c.commit()

    def _q(self, sql: str, args: tuple = ()):
        with self._lock:
            cur = self._c.execute(sql, args)
            self._c.commit()
            return cur.fetchall()

    @contextmanager
    def tx(self):
        """Several statements as one unit: all of them are stored, or (on any error) none. Yields an execute function."""
        with self._lock:
            try:
                yield lambda sql, args=(): self._c.execute(sql, args).fetchall()
                self._c.commit()
            except BaseException:
                self._c.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._c.close()

    # persons
    def save_person(self, p: Person) -> None:
        arr = np.stack(p.embeddings).astype(np.float32)
        self._q("INSERT OR REPLACE INTO persons(id,name,category,case_id,embeddings,n_emb,created,thumb,attrs)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (p.id, p.name, p.category.value, p.case_id, arr.tobytes(), len(arr), time.time(), p.thumb,
                 json.dumps(p.attrs) if p.attrs else None))

    def delete_person(self, pid: str) -> None:
        self._q("DELETE FROM persons WHERE id=?", (pid,))

    def load_persons(self) -> list[Person]:
        out = []
        for r in self._q("SELECT * FROM persons"):
            arr = np.frombuffer(r["embeddings"], dtype=np.float32).reshape(r["n_emb"], 512)
            out.append(Person(r["id"], r["name"], Category(r["category"]), r["case_id"], list(arr),
                              thumb=r["thumb"] or b"", attrs=json.loads(r["attrs"]) if r["attrs"] else {}))
        return out

    def alert_counts(self) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self._q("SELECT status, COUNT(*) n FROM alerts GROUP BY status")}

    def trail(self, person_id: str, since: float = 0.0, include_dismissed: bool = False) -> list[dict]:
        """Every sighting of one watchlist person since `since`, oldest first (where they went, camera by camera)."""
        sql = "SELECT id, ts, camera, status, score, confidence FROM alerts WHERE person_id=? AND ts>=?"
        if not include_dismissed:
            sql += " AND status != 'dismissed'"   # an operator said "not them": not part of where they went
        return [dict(r) for r in self._q(sql + " ORDER BY ts", (person_id, since))]

    def alerts_between(self, since: float, until: float) -> list[dict]:
        return [self._alert_row(r) for r in self._q("SELECT * FROM alerts WHERE ts >= ? AND ts < ? ORDER BY ts", (since, until))]

    def cases(self) -> dict[str, dict]:
        """Per watchlist person: how often seen, where/when last, and how many alerts are in each state."""
        out: dict[str, dict] = {}
        for a in self._q("SELECT * FROM alerts ORDER BY ts DESC LIMIT 5000"):
            c = out.setdefault(a["person_id"], {"sightings": 0, "last_ts": a["ts"], "last_camera": a["camera"],
                                                "pending": 0, "confirmed": 0, "dismissed": 0})
            c["sightings"] += 1
            c[a["status"]] = c.get(a["status"], 0) + 1
        return out

    # alerts
    def has_pending_alert(self, person_id: str, camera: str) -> bool:
        return bool(self._q("SELECT 1 FROM alerts WHERE person_id=? AND camera=? AND status='pending' LIMIT 1",
                            (person_id, camera)))

    _ALERT_INSERT = ("INSERT INTO alerts(id,ts,camera,person_id,name,category,case_id,score,confidence,snapshot,attr_check)"
                     " VALUES(?,?,?,?,?,?,?,?,?,?,?)")

    @staticmethod
    def _alert_args(a: dict) -> tuple:
        return (a["id"], a["ts"], a["camera"], a["person_id"], a["name"], a["category"], a["case_id"], a["score"],
                a["confidence"], a["snapshot"], json.dumps(a["attr_check"]) if a.get("attr_check") else None)

    def save_alert(self, a: dict) -> None:
        self._q(self._ALERT_INSERT, self._alert_args(a))

    def add_alert_unless_pending(self, a: dict) -> bool:
        """Store the alert unless the same person already has a pending card on the same camera (one check-and-insert,
        so two face threads cannot both pass the check). True when it was stored."""
        with self.tx() as x:
            if x("SELECT 1 FROM alerts WHERE person_id=? AND camera=? AND status='pending' LIMIT 1",
                 (a["person_id"], a["camera"])):
                return False
            x(self._ALERT_INSERT, self._alert_args(a))
            return True

    @staticmethod
    def _alert_row(r) -> dict:
        d = dict(r)
        d["attr_check"] = json.loads(d["attr_check"]) if d.get("attr_check") else None
        return d

    def list_alerts(self, limit: int = 100) -> list[dict]:
        return [self._alert_row(r) for r in self._q("SELECT * FROM alerts ORDER BY ts DESC LIMIT ?", (limit,))]

    def get_alert(self, aid: str) -> dict | None:
        rows = self._q("SELECT * FROM alerts WHERE id=?", (aid,))
        return self._alert_row(rows[0]) if rows else None

    def review_alert(self, aid: str, status: str, actor: str) -> dict | None:
        self._q("UPDATE alerts SET status=?, reviewed_by=?, reviewed_ts=? WHERE id=?",
                (status, actor, time.time(), aid))
        rows = self._q("SELECT * FROM alerts WHERE id=?", (aid,))
        return self._alert_row(rows[0]) if rows else None

    def purge_alerts_older_than(self, cutoff_ts: float) -> list[str]:
        """Retention: delete old alerts, return their snapshot paths so files can be removed."""
        with self.tx() as x:
            rows = x("SELECT snapshot FROM alerts WHERE ts < ?", (cutoff_ts,))
            x("DELETE FROM alerts WHERE ts < ?", (cutoff_ts,))
        return [r["snapshot"] for r in rows if r["snapshot"]]

    # friend groups: registered attendees who agreed to be told if one of them is found
    def create_group(self, gid: str, name: str, members: list[dict]) -> None:
        """members: dicts with id, name, token, optional person_id (watchlist link) and photo (jpeg bytes)."""
        with self.tx() as x:
            x("INSERT INTO groups(id,name,created) VALUES(?,?,?)", (gid, name, time.time()))
            for m in members:
                x("INSERT INTO group_members(id,group_id,name,person_id,token,photo) VALUES(?,?,?,?,?,?)",
                  (m["id"], gid, m["name"], m.get("person_id"), m["token"], m.get("photo")))

    def delete_group(self, gid: str) -> bool:
        with self.tx() as x:
            n = x("SELECT COUNT(*) n FROM groups WHERE id=?", (gid,))[0]["n"]
            x("DELETE FROM group_members WHERE group_id=?", (gid,))
            x("DELETE FROM groups WHERE id=?", (gid,))
        return bool(n)

    def list_groups(self) -> list[dict]:
        groups: dict[str, dict] = {}
        for g in self._q("SELECT * FROM groups ORDER BY created, name"):
            groups[g["id"]] = {"id": g["id"], "name": g["name"], "members": []}
        for r in self._q("SELECT id,group_id,name,person_id,token,push_sub,(photo IS NOT NULL) has_photo"
                         " FROM group_members ORDER BY rowid"):
            if r["group_id"] in groups:
                groups[r["group_id"]]["members"].append(
                    {"id": r["id"], "name": r["name"], "person_id": r["person_id"], "token": r["token"],
                     "has_photo": bool(r["has_photo"]), "subscribed": bool(r["push_sub"])})
        return list(groups.values())

    def member_photo(self, mid: str) -> bytes | None:
        rows = self._q("SELECT photo FROM group_members WHERE id=?", (mid,))
        return rows[0]["photo"] if rows and rows[0]["photo"] else None

    def member_by_token(self, token: str) -> dict | None:
        rows = self._q("SELECT m.id, m.name, m.group_id, g.name group_name, m.push_sub, m.token, m.mute_pings FROM group_members m"
                       " JOIN groups g ON g.id = m.group_id WHERE m.token=?", (token,))
        return dict(rows[0]) if rows else None

    def set_push_sub(self, token: str, sub_json: str | None) -> bool:
        n = self._q("SELECT COUNT(*) n FROM group_members WHERE token=?", (token,))[0]["n"]
        self._q("UPDATE group_members SET push_sub=? WHERE token=?", (sub_json, token))
        return bool(n)

    def clear_member_push(self, member_id: str) -> None:
        self._q("UPDATE group_members SET push_sub=NULL WHERE id=?", (member_id,))

    def clear_staff_push(self, device_id: str) -> None:
        self._q("UPDATE staff_devices SET push_sub=NULL WHERE id=?", (device_id,))

    def friends_of(self, person_id: str) -> list[dict]:
        """Other members of every group that has `person_id` (a watchlist person) as a member."""
        out = []
        for g in self._q("SELECT group_id, name FROM group_members WHERE person_id=?", (person_id,)):
            gname = self._q("SELECT name FROM groups WHERE id=?", (g["group_id"],))[0]["name"]
            for r in self._q("SELECT id,name,person_id,push_sub FROM group_members WHERE group_id=? AND "
                             "(person_id IS NULL OR person_id != ?)", (g["group_id"], person_id)):
                out.append({"group_id": g["group_id"], "group_name": gname, "member_id": r["id"],
                            "name": r["name"], "push_sub": r["push_sub"], "missing_name": g["name"]})
        return out

    def add_notification(self, group_id: str, member_id: str, alert_id: str, title: str, body: str,
                         channel: str, status: str) -> None:
        self._q("INSERT INTO notifications(ts,group_id,member_id,alert_id,title,body,channel,status)"
                " VALUES(?,?,?,?,?,?,?,?)", (time.time(), group_id, member_id, alert_id, title, body, channel, status))

    def list_notifications(self, limit: int = 100, member_id: str | None = None) -> list[dict]:
        if member_id:
            rows = self._q("SELECT * FROM notifications WHERE member_id=? ORDER BY id DESC LIMIT ?", (member_id, limit))
        else:
            rows = self._q("SELECT n.*, m.name member_name, g.name group_name FROM notifications n"
                           " LEFT JOIN group_members m ON m.id=n.member_id LEFT JOIN groups g ON g.id=n.group_id"
                           " ORDER BY n.id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def has_notification(self, alert_id: str, member_id: str) -> bool:
        return bool(self._q("SELECT 1 FROM notifications WHERE alert_id=? AND member_id=?", (alert_id, member_id)))

    # safety events (falls etc.): non-identifying analytics
    @staticmethod
    def _event_row(r) -> dict:
        d = dict(r)
        d["bbox"] = json.loads(d["bbox"]) if d.get("bbox") else None
        return d

    def save_event(self, e: dict) -> None:
        self._q("INSERT INTO events(id,type,camera_id,zone,zone_type,ts_start,ts_alert,duration_s,confidence,track_id,"
                "bbox,status,snapshot,clip) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (e["id"], e["type"], e["camera_id"], e.get("zone"), e.get("zone_type"), e["ts_start"], e["ts_alert"],
                 e.get("duration_s"), e.get("confidence"), e.get("track_id"), json.dumps(e.get("bbox")),
                 e.get("status", "new"), e.get("snapshot"), e.get("clip")))
        if self.on_event:
            self.on_event(e)

    def get_event(self, eid: str) -> dict | None:
        rows = self._q("SELECT * FROM events WHERE id=?", (eid,))
        return self._event_row(rows[0]) if rows else None

    def list_events(self, status: str | None = None, limit: int = 200) -> list[dict]:
        if status == "open":
            rows = self._q("SELECT * FROM events WHERE status IN ('new','acknowledged','dispatched')"
                           " ORDER BY (status='new') DESC, ts_alert DESC LIMIT ?", (limit,))
        elif status:
            rows = self._q("SELECT * FROM events WHERE status=? ORDER BY ts_alert DESC LIMIT ?", (status, limit))
        else:
            rows = self._q("SELECT * FROM events ORDER BY ts_alert DESC LIMIT ?", (limit,))
        return [self._event_row(r) for r in rows]

    def recent_event(self, camera_id: str, track_id: int, etype: str, since_ts: float) -> dict | None:
        rows = self._q("SELECT * FROM events WHERE camera_id=? AND track_id=? AND type=? AND ts_alert>=?"
                       " ORDER BY ts_alert DESC LIMIT 1", (camera_id, track_id, etype, since_ts))
        return self._event_row(rows[0]) if rows else None

    def recent_events(self, camera_id: str, etype: str, since_ts: float) -> list[dict]:
        rows = self._q("SELECT * FROM events WHERE camera_id=? AND type=? AND ts_alert>=?", (camera_id, etype, since_ts))
        return [self._event_row(r) for r in rows]

    _EVENT_FIELDS = {"status", "reason", "note", "handled_by", "handled_ts", "snapshot", "clip", "assigned_to", "assigned_ts"}

    def update_event(self, eid: str, **fields) -> dict | None:
        allowed = self._EVENT_FIELDS
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            self._q(f"UPDATE events SET {','.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), eid))
        return self.get_event(eid)

    def transition_event(self, eid: str, from_states, **fields) -> dict | None:
        """Change an event only if it is still in one of `from_states` (one UPDATE, so when a console and a staff phone
        act at the same moment exactly one of them wins). Returns the new row, or None when the event had moved on."""
        sets = {k: v for k, v in fields.items() if k in self._EVENT_FIELDS}
        states = tuple(from_states)
        with self.tx():
            changed = self._c.execute(
                f"UPDATE events SET {','.join(k + '=?' for k in sets)} WHERE id=? AND status IN ({','.join('?' * len(states))})",
                (*sets.values(), eid, *states)).rowcount
        return self.get_event(eid) if changed else None

    def events_between(self, since: float, until: float) -> list[dict]:
        """Events raised in the window, plus older ones still open at its end (they are part of the hand-over)."""
        rows = self._q("SELECT * FROM events WHERE (ts_alert >= ? AND ts_alert < ?) OR"
                       " (ts_alert < ? AND status IN ('new','acknowledged','dispatched')) ORDER BY ts_alert", (since, until, since))
        return [self._event_row(r) for r in rows]

    def add_event_action(self, event_id: str, action: str, actor: str, reason: str | None = None,
                         device_id: str | None = None, ts: float | None = None) -> None:
        self._q("INSERT INTO event_actions(event_id,ts,action,actor,reason,device_id) VALUES(?,?,?,?,?,?)",
                (event_id, ts or time.time(), action, actor, reason, device_id))

    def event_actions(self, event_ids: list[str] | None = None, since: float | None = None) -> list[dict]:
        if event_ids is not None:
            if not event_ids:
                return []
            rows = self._q(f"SELECT * FROM event_actions WHERE event_id IN ({','.join('?' * len(event_ids))}) ORDER BY ts",
                           tuple(event_ids))
        else:
            rows = self._q("SELECT * FROM event_actions WHERE ts >= ? ORDER BY ts", (since or 0,))
        return [dict(r) for r in rows]

    def purge_events_older_than(self, cutoff_ts: float) -> list[str]:
        """Retention: delete old events and return the snapshot and clip paths so the files can be removed."""
        with self.tx() as x:
            rows = x("SELECT snapshot, clip FROM events WHERE ts_alert < ?", (cutoff_ts,))
            x("DELETE FROM event_actions WHERE event_id IN (SELECT id FROM events WHERE ts_alert < ?)", (cutoff_ts,))
            x("DELETE FROM events WHERE ts_alert < ?", (cutoff_ts,))
        return [p for r in rows for p in (r["snapshot"], r["clip"]) if p]

    def purge_log_older_than(self, cutoff_ts: float, audit_cutoff_ts: float) -> int:
        """Retention for the logs: notifications and phone pushes after `cutoff_ts`, the audit log after `audit_cutoff_ts`
        (kept longer: the shift handover report and any later review read it). Returns how many rows went."""
        with self.tx() as x:
            n = 0
            for sql, ts in (("DELETE FROM notifications WHERE ts < ?", cutoff_ts),
                            ("DELETE FROM phone_alerts WHERE ts < ?", cutoff_ts),
                            ("DELETE FROM audit WHERE ts < ?", audit_cutoff_ts)):
                n += self._c.execute(sql, (ts,)).rowcount
        return n

    # audit
    # friend ping: members of a group asking each other where they are (consent-based, area names only)
    def group_mates(self, member_id: str) -> list[dict]:
        rows = self._q("SELECT id,name,token,push_sub,mute_pings FROM group_members WHERE id!=? AND group_id="
                       "(SELECT group_id FROM group_members WHERE id=?) ORDER BY name", (member_id, member_id))
        return [dict(r) for r in rows]

    def set_mute_pings(self, token: str, mute: bool) -> bool:
        if not self.member_by_token(token):
            return False
        self._q("UPDATE group_members SET mute_pings=? WHERE token=?", (1 if mute else 0, token))
        return True

    def add_ping(self, pid: str, group_id: str, from_id: str, to_id: str) -> None:
        self._q("INSERT INTO pings(id,ts,group_id,from_id,to_id) VALUES(?,?,?,?,?)", (pid, time.time(), group_id, from_id, to_id))

    def get_ping(self, pid: str) -> dict | None:
        rows = self._q("SELECT * FROM pings WHERE id=?", (pid,))
        return dict(rows[0]) if rows else None

    def answer_ping(self, pid: str, answer: str) -> None:
        self._q("UPDATE pings SET status='answered', answer=?, answered_ts=? WHERE id=?", (answer, time.time(), pid))

    def pings_to(self, member_id: str, since: float) -> list[dict]:
        return [dict(r) for r in self._q("SELECT p.*, m.name from_name FROM pings p JOIN group_members m ON m.id=p.from_id"
                                         " WHERE p.to_id=? AND p.ts>=? ORDER BY p.ts DESC", (member_id, since))]

    def pings_from(self, member_id: str, since: float) -> list[dict]:
        return [dict(r) for r in self._q("SELECT p.*, m.name to_name FROM pings p JOIN group_members m ON m.id=p.to_id"
                                         " WHERE p.from_id=? AND p.ts>=? ORDER BY p.ts DESC", (member_id, since))]

    def pings_count_from(self, member_id: str, since: float) -> int:
        return self._q("SELECT COUNT(*) n FROM pings WHERE from_id=? AND ts>=?", (member_id, since))[0]["n"]

    def last_ping(self, from_id: str, to_id: str) -> float | None:
        rows = self._q("SELECT MAX(ts) t FROM pings WHERE from_id=? AND to_id=?", (from_id, to_id))
        return rows[0]["t"] if rows and rows[0]["t"] else None

    def purge_pings(self, before: float) -> int:
        n = self._q("SELECT COUNT(*) n FROM pings WHERE ts<?", (before,))[0]["n"]
        self._q("DELETE FROM pings WHERE ts<?", (before,))
        return n

    # staff phones (one private link per device; the link token is the credential)
    def add_staff_device(self, did: str, name: str, token: str) -> None:
        self._q("INSERT INTO staff_devices(id,name,token,created) VALUES(?,?,?,?)", (did, name, token, time.time()))

    def staff_by_token(self, token: str) -> dict | None:
        rows = self._q("SELECT * FROM staff_devices WHERE token=?", (token,))
        return dict(rows[0]) if rows else None

    def staff_devices(self, subscribed_only: bool = False) -> list[dict]:
        rows = self._q("SELECT * FROM staff_devices" + (" WHERE push_sub IS NOT NULL" if subscribed_only else "") + " ORDER BY created")
        return [dict(r) for r in rows]

    def set_staff_sub(self, token: str, sub_json: str | None) -> bool:
        if not self.staff_by_token(token):
            return False
        self._q("UPDATE staff_devices SET push_sub=? WHERE token=?", (sub_json, token))
        return True

    def staff_by_id(self, did: str) -> dict | None:
        rows = self._q("SELECT * FROM staff_devices WHERE id=?", (did,))
        return dict(rows[0]) if rows else None

    def set_staff_post(self, did: str, post: str | None) -> None:
        self._q("UPDATE staff_devices SET post=? WHERE id=?", (post, did))

    def set_staff_status(self, did: str, status: str) -> None:
        self._q("UPDATE staff_devices SET status=?, status_ts=? WHERE id=?", (status, time.time(), did))

    def delete_staff_device(self, did: str) -> None:
        self._q("DELETE FROM staff_devices WHERE id=?", (did,))
        self._q("DELETE FROM phone_alerts WHERE device_id=?", (did,))

    def add_phone_alert(self, device_id: str, event_id: str | None, title: str, body: str, status: str) -> None:
        self._q("INSERT INTO phone_alerts(ts,device_id,event_id,title,body,status) VALUES(?,?,?,?,?,?)",
                (time.time(), device_id, event_id, title, body, status))

    def list_phone_alerts(self, device_id: str, limit: int = 30) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM phone_alerts WHERE device_id=? ORDER BY id DESC LIMIT ?", (device_id, limit))]

    def audit(self, actor: str, action: str, detail: str = "") -> None:
        self._q("INSERT INTO audit(ts,actor,action,detail) VALUES(?,?,?,?)", (time.time(), actor, action, detail))

    def audit_between(self, since: float, until: float, action: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM audit WHERE ts >= ? AND ts < ?", [since, until]
        if action:
            sql, args = sql + " AND action = ?", args + [action]
        return [dict(r) for r in self._q(sql + " ORDER BY ts", tuple(args))]

    def list_audit(self, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))]
