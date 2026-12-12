"""HTTP API + dashboard. Run: uvicorn app.api:app  (HS_DEMO=1 loads demo watchlist + synthetic camera)."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

import cv2
import numpy as np
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.analytics import events as ev_mod
from app.analytics.config import load_config as load_analytics_config
from app.attributes import clean_attrs
from app.config import CONFIG
from app.enroll import EnrolError, embedding_from_image, enrol, enrol_folder
from app.matcher import Category
from app.notify import on_confirmed
from app import accel
from app import site as site_mod
from app.handover import build_handover
from app.search import SearchBusy
from app.service import STREAM_FPS, Hub

MAX_UPLOAD = 10 * 1024 * 1024
FESTIVAL = os.environ.get("HS_FESTIVAL", "Beach, Please!")   # shown on the console and the friends' phone page
TOKEN = os.environ.get("HS_TOKEN", "")  # optional shared operator token
ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger("vali")


def auth(request: Request) -> str:
    """Optional token auth; returns the operator name used in the audit log."""
    if TOKEN and (request.headers.get("x-token") or request.query_params.get("token")) != TOKEN:
        raise HTTPException(401, "invalid or missing token")
    return request.headers.get("x-operator") or request.query_params.get("operator") or "operator"


def get_hub(request: Request) -> Hub:
    return request.app.state.hub


EVENT_RETENTION_H = float(os.environ.get("HS_EVENT_RETENTION_H", 72))    # safety events and their snapshots / clips
LOG_RETENTION_H = float(os.environ.get("HS_LOG_RETENTION_H", 72))        # friend notifications, staff phone pushes
AUDIT_RETENTION_H = float(os.environ.get("HS_AUDIT_RETENTION_H", 720))   # audit log (handover reports read it)


def housekeeping(hub: Hub, now: float | None = None) -> dict:
    """Hourly retention: nothing the app stores grows without bound over a festival weekend."""
    now = now or time.time()
    out = {"alerts": hub.purge_expired()}
    files = hub.db.purge_events_older_than(now - EVENT_RETENTION_H * 3600)
    for f in files:
        Path(f).unlink(missing_ok=True)
    out["event_files"] = len(files)
    out["log_rows"] = hub.db.purge_log_older_than(now - LOG_RETENTION_H * 3600, now - AUDIT_RETENTION_H * 3600)
    out["pings"] = hub.db.purge_pings(now - 3600)       # friend pings are gone after an hour at the latest
    if files or out["log_rows"]:
        hub.db.audit("system", "retention_purge", f"event_files={len(files)} log_rows={out['log_rows']}")
    return out


@asynccontextmanager
async def lifespan(app: FastAPI):
    hub = getattr(app.state, "hub", None) or Hub(CONFIG)
    app.state.hub = hub
    hub.bind_loop(asyncio.get_running_loop())
    housekeeping(hub)
    if os.environ.get("HS_DEMO") == "1":
        # HS_DEMO_WATCHLIST / HS_DEMO_VIDEO swap in other demo data (e.g. the ChokePoint set), paths relative to the repo.
        demo = ROOT / os.environ.get("HS_DEMO_WATCHLIST", "data/demo/watchlist")
        if len(hub.watchlist) == 0 and demo.exists():
            for p in enrol_folder(hub.engine, hub.watchlist, demo):
                hub.db.save_person(p)
        video = ROOT / os.environ.get("HS_DEMO_VIDEO", "data/video/synthetic_gate.mp4")
        if video.exists() and "gate-1" not in hub.cameras:
            hub.add_camera("gate-1", str(video))
        # optional second demo camera (e.g. a fall clip) for the safety events demo
        video2 = os.environ.get("HS_DEMO_VIDEO2", "")
        if video2 and (ROOT / video2).exists() and "room-1" not in hub.cameras:
            hub.add_camera("room-1", str(ROOT / video2))
        video3 = os.environ.get("HS_DEMO_VIDEO3", "")      # a crowd clip, for the density demo
        if video3 and (ROOT / video3).exists() and "door-crowd" not in hub.cameras:
            hub.add_camera("door-crowd", str(ROOT / video3))
        # HS_DEMO_EXTRA="id=path,id=path": more demo cameras (bag, tamper and panic clips for the security watchers)
        for pair in [x for x in os.environ.get("HS_DEMO_EXTRA", "").split(",") if "=" in x]:
            cid, rel = (v.strip() for v in pair.split("=", 1))
            if not cid or cid in hub.cameras:
                continue
            if (ROOT / rel).exists():
                hub.add_camera(cid, str(ROOT / rel))
            else:   # optional clips (not redistributable) may be missing: no broken tile, just a note in the log
                log.info("demo camera %s skipped: %s not found", cid, rel)

    async def janitor():
        while True:
            await asyncio.sleep(3600)
            await run_in_threadpool(housekeeping, hub)

    phone = None
    if os.environ.get("HS_PHONE_ALERTS") == "1":      # opt-in: staff phone pushes (policy in configs/analytics.yaml)
        from app.analytics.phone import PhoneAlerts
        from app.notify import _webpush
        phone = PhoneAlerts(hub, ANALYTICS["phone_alerts"], _webpush)
        phone.start()
    task = asyncio.create_task(janitor())
    yield
    task.cancel()
    if phone:
        phone.stop_event.set()
    hub.shutdown()


app = FastAPI(title="V.A.L.I. – Vision AI for Live Intervention", lifespan=lifespan)

# Requests that arrive through a tunnel (Cloudflare adds these headers) may only reach a staff phone page and its push
# endpoints. The console, cameras, watchlist and everything else answer "not found" from outside; local and LAN use is unchanged.
_TUNNEL_HEADERS = ("cf-connecting-ip", "cf-ray", "x-forwarded-for")
_PUBLIC_PREFIXES = ("/s/", "/api/s/", "/sw.js", "/report", "/api/report", "/m/", "/api/m/",
                    # what the phone pages load for Add to Home Screen and notifications (no data in them)
                    "/static/manifest.webmanifest", "/static/vali-icon-", "/static/vali-logo.svg")


@app.middleware("http")
async def tunnel_guard(request: Request, call_next):
    host = (request.headers.get("host") or "").split(":")[0].lower()
    via_tunnel = any(h in request.headers for h in _TUNNEL_HEADERS) or host.endswith(".trycloudflare.com")
    if via_tunnel and not request.url.path.startswith(_PUBLIC_PREFIXES):
        return Response("not found", status_code=404)
    return await call_next(request)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(ROOT / "static/index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health(hub: Hub = Depends(get_hub)):
    return {"ok": True, "festival": FESTIVAL, "watchlist": len(hub.watchlist), "cameras": len(hub.cameras),
            "devices": accel.summary()}


# ---- watchlist ----
@app.get("/api/persons")
def persons(hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    return [{"id": p.id, "name": p.name, "category": p.category.value, "case_id": p.case_id,
             "photos": len(p.embeddings), "attrs": p.attrs} for p in hub.watchlist.people()]


async def read_images(files: list[UploadFile]) -> list:
    """Up to 10 uploaded photos, each at most MAX_UPLOAD bytes, decoded (in a worker thread) to images."""
    raws = []
    for f in files[:10]:
        raw = await f.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "photo too large (max 10 MB)")
        raws.append((f.filename, raw))

    def decode():
        imgs = []
        for name, raw in raws:
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise HTTPException(422, f"{name}: not a readable image")
            imgs.append((name, img))
        return imgs
    return await run_in_threadpool(decode)


@app.post("/api/persons", status_code=201)
async def add_person(name: str = Form(...), category: Category = Form(...), case_id: str = Form(""),
                     height_cm: str = Form(""), hair: str = Form(""), eyes: str = Form(""),
                     files: list[UploadFile] = File(...), hub: Hub = Depends(get_hub),
                     actor: str = Depends(auth)):
    try:
        attrs = clean_attrs(height_cm, hair, eyes)
    except ValueError as e:
        raise HTTPException(422, str(e))
    imgs = [img for _, img in await read_images(files)]

    def work():   # face analysis waits for the shared model: run it off the event loop so streams and pages keep going
        with hub.engine_lock:
            return enrol(hub.engine, hub.watchlist, name.strip(), category, imgs, case_id.strip(), attrs=attrs)
    try:
        p = await run_in_threadpool(work)
    except EnrolError as e:
        raise HTTPException(422, str(e))
    await run_in_threadpool(hub.db.save_person, p)
    hub.db.audit(actor, "enrol", f"{p.id} {p.name} {p.category.value} photos={len(imgs)}")
    return {"id": p.id, "name": p.name, "category": p.category.value, "photos": len(imgs), "attrs": p.attrs}


@app.delete("/api/persons/{pid}")
def delete_person(pid: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    if not hub.watchlist.remove(pid):
        raise HTTPException(404, "no such person")
    hub.db.delete_person(pid)
    hub.db.audit(actor, "remove_person", pid)
    return {"ok": True}


# ---- alerts ----
@app.get("/api/alerts")
def alerts(limit: int = 100, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    return hub.db.list_alerts(min(limit, 500))


@app.post("/api/alerts/{aid}/{decision}")
def review(aid: str, decision: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    statuses = {"confirm": "confirmed", "dismiss": "dismissed", "reopen": "pending"}  # reopen = undo
    if decision not in statuses:
        raise HTTPException(404, "decision must be confirm, dismiss or reopen")
    row = hub.db.review_alert(aid, statuses[decision], actor)
    if row is None:
        raise HTTPException(404, "no such alert")
    hub.db.audit(actor, decision, aid)
    if decision == "confirm":  # a human has verified the sighting: only now are friends told
        told = on_confirmed(hub.db, row)
        if told:
            hub.db.audit("system", "notify_friends", f"{aid} {row['name']} friends={told}")
        row["friends_notified"] = told
    return row


# ---- friend groups ----
class MemberIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    person_id: str | None = None   # link to a watchlist person: if that person is found, the others are told
    photo_b64: str | None = None   # optional ID photo (jpeg/png), shown on the group card


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    members: list[MemberIn] = Field(min_length=2, max_length=12)


def _member_photo(b64: str | None) -> bytes | None:
    if not b64:
        return None
    try:
        raw = base64.b64decode(b64.split(",")[-1], validate=False)
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError
        h, w = img.shape[:2]
        s = 200 / max(h, w)
        ok, buf = cv2.imencode(".jpg", cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img,
                               [cv2.IMWRITE_JPEG_QUALITY, 85])
        return buf.tobytes() if ok else None
    except Exception:
        raise HTTPException(422, "member photo is not a readable image")


@app.get("/api/groups")
def list_groups(hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    on_list = {p.id for p in hub.watchlist.people()}
    groups = hub.db.list_groups()
    for g in groups:
        for m in g["members"]:
            m["on_watchlist"] = m["person_id"] in on_list
    return groups


@app.post("/api/groups", status_code=201)
def create_group(body: GroupIn, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    known = {p.id for p in hub.watchlist.people()}
    members = []
    for m in body.members:
        if m.person_id and m.person_id not in known:
            raise HTTPException(422, f"{m.name}: that watchlist person no longer exists")
        members.append({"id": secrets.token_hex(4), "name": m.name.strip(), "person_id": m.person_id or None,
                        "token": secrets.token_urlsafe(9), "photo": _member_photo(m.photo_b64)})
    gid = secrets.token_hex(4)
    hub.db.create_group(gid, body.name.strip(), members)
    hub.db.audit(actor, "create_group", f"{gid} {body.name.strip()} members={len(members)}")
    return next(g for g in hub.db.list_groups() if g["id"] == gid)


@app.delete("/api/groups/{gid}")
def delete_group(gid: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    if not hub.db.delete_group(gid):
        raise HTTPException(404, "no such group")
    hub.db.audit(actor, "delete_group", gid)
    return {"ok": True}


@app.get("/api/members/{mid}/photo.jpg")
def member_photo(mid: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    jpg = hub.db.member_photo(mid)
    if not jpg:
        raise HTTPException(404, "no photo")
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@app.get("/api/notifications")
def notifications(limit: int = 100, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    return hub.db.list_notifications(min(limit, 500))


# ---- safety events (falls etc., non-identifying) and roles ----
ANALYTICS = load_analytics_config()
ROLE_TOKENS = {"viewer": os.environ.get("HS_TOKEN_VIEWER", ""), "operator": os.environ.get("HS_TOKEN_OPERATOR", ""),
               "admin": os.environ.get("HS_TOKEN_ADMIN", "") or TOKEN}


def role_of(request: Request) -> str:
    """viewer / operator / admin from the token. With no tokens configured everyone is admin (local demo)."""
    configured = {r: t for r, t in ROLE_TOKENS.items() if t}
    if not configured:
        return "admin"
    supplied = request.headers.get("x-token") or request.query_params.get("token") or ""
    for role, tok in configured.items():
        if secrets.compare_digest(supplied, tok):
            return role
    raise HTTPException(401, "invalid or missing token")


def need(permission: str):
    def dep(request: Request) -> str:
        role = role_of(request)
        if permission not in ANALYTICS["roles"][role]:
            raise HTTPException(403, f"your role ({role}) cannot {permission.replace('_', ' ')}")
        return request.headers.get("x-operator") or request.query_params.get("operator") or role
    return dep


class ActionIn(BaseModel):
    reason: str | None = None
    note: str | None = Field(default=None, max_length=200)
    device_id: str | None = Field(default=None, max_length=16)   # dispatch: send it to this staff phone


class SimulateIn(BaseModel):
    camera_id: str = Field(default="demo-cam", max_length=32)
    zone: str = Field(default="walkway-north", max_length=40)
    zone_type: str = "walkway"
    type: str = "person_down_still"


@app.get("/api/me")
def me(request: Request):
    role = role_of(request)
    return {"role": role, "can": ANALYTICS["roles"][role], "false_alarm_reasons": ev_mod.FALSE_ALARM_REASONS}


@app.get("/api/events")
def list_events(status: str = "open", limit: int = 200, hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    rows = [ev_mod.decorate(r) for r in hub.db.list_events(None if status == "all" else status, min(limit, 500))]
    devices = hub.db.staff_devices()
    names = {d["id"]: d["name"] for d in devices}
    site = site_mod.load_site()
    for r in rows:
        r["assigned_name"] = names.get(r.get("assigned_to") or "")
        if r["status"] in ("new", "acknowledged") and devices:   # who to send: nearest free steward first
            r["staff"] = site_mod.suggest_staff(site, r, devices)[:6]
    return rows


@app.get("/api/events/{eid}/suggest")
def suggest_staff(eid: str, hub: Hub = Depends(get_hub), actor: str = Depends(need("dispatch"))):
    """Staff phones for this event, best first: free ones by distance from the event to their post (configs/site.yaml)."""
    ev = hub.db.get_event(eid)
    if not ev:
        raise HTTPException(404, "no such event")
    site = site_mod.load_site()
    return {"place": site_mod.place_of_event(site, ev), "staff": site_mod.suggest_staff(site, ev, hub.db.staff_devices())}


@app.get("/api/events/{eid}")
def get_event(eid: str, hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    row = hub.db.get_event(eid)
    if not row:
        raise HTTPException(404, "no such event")
    return {**ev_mod.decorate(row), "spec": ev_mod.to_spec(row)}


@app.get("/api/events/{eid}/snapshot.jpg")
def event_snapshot(eid: str, hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    row = hub.db.get_event(eid)
    if not row or not row["snapshot"] or not Path(row["snapshot"]).exists():
        raise HTTPException(404, "snapshot not found (may have expired)")
    hub.db.audit(actor, "view_event_snapshot", eid)
    return FileResponse(row["snapshot"], media_type="image/jpeg")


@app.get("/api/events/{eid}/clip.mp4")
def event_clip(eid: str, hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    row = hub.db.get_event(eid)
    if not row or not row["clip"] or not Path(row["clip"]).exists():
        raise HTTPException(404, "clip not found (may have expired)")
    hub.db.audit(actor, "view_event_clip", eid)
    return FileResponse(row["clip"], media_type="video/mp4")


@app.post("/api/events/simulate", status_code=201)
def simulate_event(body: SimulateIn, hub: Hub = Depends(get_hub), actor: str = Depends(need("configure"))):
    """Demo helper: injects a clearly labelled simulated event so the operator workflow can be shown without a pose model."""
    if body.zone_type not in ANALYTICS["zone_types"] or body.type not in ev_mod.META:
        raise HTTPException(422, "unknown zone type or event type")
    now = time.time()
    rule = ANALYTICS["zone_types"][body.zone_type]
    row = ev_mod.ingest(hub.db, ANALYTICS, {
        "event_id": f"evt-sim-{int(now * 1000)}", "type": body.type, "camera_id": body.camera_id, "zone": body.zone,
        "zone_type": body.zone_type, "ts_start": now - rule["down_still_s"], "ts_alert": now,
        "duration_s": float(rule["down_still_s"]), "confidence": 0.8, "track_id": secrets.randbelow(10_000),
        "bbox": [400, 280, 140, 64]})
    row = hub.db.update_event(row["id"], note="simulated for demo")
    hub.db.audit(actor, "event_simulated", row["id"])
    return row


@app.post("/api/doors/{camera}/pass", status_code=202)
def door_pass(camera: str, hub: Hub = Depends(get_hub), actor: str = Depends(need("configure"))):
    """A door reader calls this each time it accepts a pass (no identity). Tailgating is then 'more people in than passes'."""
    worker = hub.bag_workers.get(camera)
    doors = [w for w in (worker.watchers if worker else []) if hasattr(w, "register_pass")]
    if not doors:
        raise HTTPException(404, "no tailgating watcher on that camera (start with HS_TAILGATE=1 and a door in configs/doors.yaml)")
    for w in doors:
        w.register_pass(worker.now())
    return {"camera": camera, "doors": [w.door["name"] for w in doors]}


@app.post("/api/events/{eid}/{action}")
def event_action(eid: str, action: str, request: Request, body: ActionIn | None = None, hub: Hub = Depends(get_hub)):
    if action not in ev_mod.ACTIONS:
        raise HTTPException(404, f"action must be one of {', '.join(ev_mod.ACTIONS)}")
    actor = need(action)(request)
    return _do_event_action(hub, eid, action, actor, body or ActionIn())


def _do_event_action(hub: Hub, eid: str, action: str, actor: str, body: ActionIn, by_device: str | None = None) -> dict:
    """The one place an operator action is carried out (console and staff phone share it). `by_device`: the staff phone
    that acted. A dispatch with body.device_id goes to that phone: it is assigned, pushed and marked busy."""
    target = None
    if action == "dispatch" and body.device_id:
        target = hub.db.staff_by_id(body.device_id)
        if not target:
            raise HTTPException(404, "no such staff phone")
    try:
        row = ev_mod.act(hub.db, eid, action, actor, body.reason, body.note,
                         device_id=target["id"] if target else by_device)
    except ev_mod.EventError as e:
        raise HTTPException(e.status, e.message)
    if target:
        row = hub.db.update_event(eid, assigned_to=target["id"], assigned_ts=time.time())
        hub.db.set_staff_status(target["id"], "busy")
    elif action in ("resolve", "false_alarm") and row.get("assigned_to"):
        hub.db.set_staff_status(row["assigned_to"], "available")   # the job is done: that steward is free again
    out = dict(row)
    if target:
        out["assigned"] = {"id": target["id"], "name": target["name"], "push": _push_assignment(hub, target, row)}
    if action == "dispatch":  # always an operator action; the system never dispatches by itself
        url = os.environ.get("HS_DISPATCH_WEBHOOK", "")
        out["webhook"] = ev_mod.post_webhook(url, ev_mod.dispatch_payload(row, actor)) if url else "no webhook configured"
        hub.db.audit(actor, "event_dispatch_webhook", f"{eid} {out['webhook']}")
    return out


def _push_assignment(hub: Hub, device: dict, ev: dict) -> str:
    """Tell exactly one staff phone that an event was sent to it (text only; the link opens that event on the phone)."""
    title = f"Assigned to you: {ev_mod.META.get(ev['type'], (ev['type'],))[0]}"
    place = site_mod.place_of_event(site_mod.load_site(), ev)
    where = place["label"] if place else (ev["zone"] or ev["camera_id"])
    body = f"{where} ({ev['camera_id']}). Open to accept."
    if not device.get("push_sub"):
        status = "no push (alerts not turned on for this phone)"
    else:
        from app.notify import _webpush
        status = _webpush(device["push_sub"], title, body, url=f"/s/{device['token']}?e={ev['id']}", tag=f"assign-{ev['id']}")
        if status == "expired":
            hub.db.clear_staff_push(device["id"])
    hub.db.add_phone_alert(device["id"], ev["id"], title, body, status if status in ("sent", "failed", "expired", "unconfigured") else "inbox")
    hub.db.audit("system", "phone_assign", f"{ev['id']} {device['name']} {status}")
    return status


@app.get("/api/density")
def density(hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    """Latest crowd reading per zone. Readings older than a minute are dropped (the camera stopped)."""
    now = time.time()
    return [v for v in list(hub.density.values()) if now - v.get("wall_ts", 0) < 60]


@app.get("/api/attention")
def attention(hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    """Cameras on heightened watch because a crowded zone there is amber or red (their security watchers look more often)."""
    now = time.time()
    return [v for v in list(hub.attention.values()) if now - v.get("wall_ts", 0) < 30]


@app.get("/api/venues")
def venues(hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    """Staff view: for toilets, bars and food, which place is quiet and which is full. A suggestion for stewards, not for guests."""
    from app.analytics.crowd import venue_summary
    now = time.time()
    fresh = [v for v in list(hub.density.values()) if now - v.get("wall_ts", 0) < 60]
    return venue_summary(fresh, ANALYTICS["crowd"])


@app.get("/venues")
def venues_page():
    return FileResponse(ROOT / "static/venues.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/camera-health")
def camera_health(hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    now, limit = time.time(), ANALYTICS["alerts"]["camera_offline_s"]
    out = []
    for c in list(hub.cameras.values()):
        age = None if not c.last_frame_ts else round(now - c.last_frame_ts, 1)
        out.append({"id": c.cam_id, "status": c.status, "fps": round(c.fps, 1), "last_frame_age_s": age,
                    "reconnects": c.reconnects, "latency_ms": round(c.latency_ms),
                    "offline": c.status.startswith(("error", "reconnecting")) or age is None or age > limit})
    return out


# ---- friend's phone (open with the member's private link, no operator login) ----
@app.get("/m/{token}")
def phone_page(token: str):
    return FileResponse(ROOT / "static/phone.html", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
def service_worker():
    return FileResponse(ROOT / "static/sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/api/m/{token}")
def phone_feed(token: str, hub: Hub = Depends(get_hub)):
    me = hub.db.member_by_token(token)
    if not me:
        raise HTTPException(404, "unknown link")
    msgs = [n for n in hub.db.list_notifications(50, me["id"]) if n["channel"] == "inbox"]
    from app import friendping as fp
    cfg = ANALYTICS["friend_ping"]
    since = time.time() - cfg["expire_s"]
    return {"name": me["name"], "group": me["group_name"], "festival": FESTIVAL, "push": bool(me["push_sub"]),
            "push_key": os.environ.get("HS_VAPID_PUBLIC_KEY", ""), "messages": msgs,
            "mute_pings": bool(me["mute_pings"]),
            "friends": [{"id": m["id"], "name": m["name"]} for m in hub.db.group_mates(me["id"])],      # ids and names only, never tokens
            "incoming": [{"id": p["id"], "from": p["from_name"], "ts": p["ts"], "status": p["status"]} for p in hub.db.pings_to(me["id"], since)],
            "outgoing": [{"id": p["id"], "to": p["to_name"], "ts": p["ts"], "status": p["status"],
                          "text": fp.answer_text(p["to_name"], p["answer"]) if p["answer"] else None, "answered_ts": p["answered_ts"]}
                         for p in hub.db.pings_from(me["id"], since)],
            "answers": fp.allowed_answers(ANALYTICS["reports"]["zones"])}


class PingIn(BaseModel):
    to: str = Field(max_length=16)


class PingAnswerIn(BaseModel):
    answer: str = Field(max_length=60)


class MuteIn(BaseModel):
    mute: bool


@app.post("/api/m/{token}/ping", status_code=201)
def friend_ping(token: str, body: PingIn, hub: Hub = Depends(get_hub)):
    """Ask a friend in your group where they are. Their phone buzzes; they choose whether and what to answer."""
    from app import friendping as fp
    from app.notify import _webpush
    me = hub.db.member_by_token(token)
    if not me:
        raise HTTPException(404, "unknown link")
    mate = next((m for m in hub.db.group_mates(me["id"]) if m["id"] == body.to), None)
    if not mate:
        raise HTTPException(404, "that person is not in your group")
    if mate["mute_pings"]:
        raise HTTPException(409, f"{mate['name']} is not taking pings right now. Try the Info Point.")
    why = fp.check_limits(hub.db, ANALYTICS["friend_ping"], me["id"], mate["id"])
    if why:
        raise HTTPException(429, why)
    pid = secrets.token_hex(6)
    hub.db.add_ping(pid, me["group_id"], me["id"], mate["id"])
    pushed = _webpush(mate["push_sub"], f"{me['name']} is looking for you", "Open this to tell them where you are.",
                      url=f"/m/{mate['token']}?ping={pid}", tag="ping") if mate["push_sub"] else "no_push"
    hub.db.audit("friend", "ping", f"{me['id']}->{mate['id']} {pushed}")
    return {"ok": True, "id": pid, "pushed": pushed}


@app.post("/api/m/{token}/ping/{pid}/answer")
def friend_ping_answer(token: str, pid: str, body: PingAnswerIn, hub: Hub = Depends(get_hub)):
    """The pinged friend answers with an area name (or on my way / not now). Only they can answer their own ping."""
    from app import friendping as fp
    from app.notify import _webpush
    me = hub.db.member_by_token(token)
    p = hub.db.get_ping(pid)
    if not me or not p or p["to_id"] != me["id"] or time.time() - p["ts"] > ANALYTICS["friend_ping"]["expire_s"]:
        raise HTTPException(404, "that ping is not there any more")
    if body.answer not in {a["id"] for a in fp.allowed_answers(ANALYTICS["reports"]["zones"])}:
        raise HTTPException(422, "pick one of the offered answers")
    hub.db.answer_ping(pid, body.answer)
    asker = next((m for m in hub.db.group_mates(me["id"]) if m["id"] == p["from_id"]), None)
    pushed = "no_push"
    if asker and asker["push_sub"]:
        pushed = _webpush(asker["push_sub"], "Found your friend", fp.answer_text(me["name"], body.answer), url=f"/m/{asker['token']}", tag="ping-answer")
    hub.db.audit("friend", "ping_answer", f"{me['id']}->{p['from_id']} {body.answer if body.answer in fp.SPECIAL else 'zone'} {pushed}")
    return {"ok": True}


@app.post("/api/m/{token}/mute-pings")
def friend_mute_pings(token: str, body: MuteIn, hub: Hub = Depends(get_hub)):
    if not hub.db.set_mute_pings(token, body.mute):
        raise HTTPException(404, "unknown link")
    return {"ok": True, "mute_pings": body.mute}


@app.post("/api/m/{token}/subscribe")
async def phone_subscribe(token: str, request: Request, hub: Hub = Depends(get_hub)):
    sub = await request.json()
    if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://"):
        raise HTTPException(422, "not a push subscription")
    if not hub.db.set_push_sub(token, json.dumps(sub)):
        raise HTTPException(404, "unknown link")
    return {"ok": True}


# ---- problem reports from phones (public page; see app/analytics/reports.py for the abuse limits) ----
from app.analytics import reports as rep_mod

_LIMITER = rep_mod.ReportLimiter(ANALYTICS["reports"]["per_person_max"], ANALYTICS["reports"]["per_person_window_s"],
                                 ANALYTICS["reports"]["global_max"])


class ReportIn(BaseModel):
    category: str = Field(max_length=20)
    zone: str = Field(max_length=40)
    note: str | None = Field(default=None, max_length=400)
    website: str | None = Field(default=None, max_length=200)      # honeypot: a human never sees or fills this


def _client_of(request: Request) -> str:
    fwd = request.headers.get("cf-connecting-ip") or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")


@app.get("/report")
def report_page():
    return FileResponse(ROOT / "static/report.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/report/options")
def report_options():
    c = ANALYTICS["reports"]
    return {"categories": [{"id": k, "label": v["label"]} for k, v in c["categories"].items()], "zones": c["zones"], "note_max": c["note_max"]}


@app.post("/api/report", status_code=201)
def send_report(body: ReportIn, request: Request, hub: Hub = Depends(get_hub)):
    c = ANALYTICS["reports"]
    if body.category not in c["categories"] or body.zone not in c["zones"]:
        raise HTTPException(422, "unknown category or zone")
    if body.website:                                                  # honeypot filled: pretend it worked, store nothing
        return {"ok": True, "merged": False}
    if not _LIMITER.allow(_client_of(request)):
        raise HTTPException(429, "Too many reports right now. In an emergency call 112.")
    now, note = time.time(), rep_mod.clean_note(body.note, c["note_max"])
    etype = c["categories"][body.category]["type"]
    same = [e for e in hub.db.recent_events(rep_mod.CAMERA, etype, now - c["merge_window_s"]) if e["zone"] == body.zone and e["status"] in ("new", "acknowledged")]
    if same:                                                          # the same thing again: count it, do not alert again
        e = same[0]
        n = rep_mod.count_in(e["note"]) + 1
        hub.db.update_event(e["id"], note=rep_mod.merged_note(n, e["note"]))
        return {"ok": True, "merged": True, "reports": n}
    row = ev_mod.ingest(hub.db, ANALYTICS, rep_mod.build_event(c, body.category, body.zone, note, now, hub.next_report_seq()))
    hub.db.audit("guest", "report", f"{etype} {body.zone}")
    return {"ok": True, "merged": row is None, "reports": 1}


# ---- staff phones: one private link per device (the token is the credential), push alerts per the policy in phone.py ----
class StaffDeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@app.post("/api/staff-devices", status_code=201)
def add_staff_device(body: StaffDeviceIn, hub: Hub = Depends(get_hub), actor: str = Depends(need("configure"))):
    did, token = secrets.token_hex(4), secrets.token_urlsafe(16)
    hub.db.add_staff_device(did, body.name.strip(), token)
    hub.db.audit(actor, "staff_device_added", f"{did} {body.name.strip()}")
    return {"id": did, "name": body.name.strip(), "path": f"/s/{token}"}


@app.get("/api/staff-devices")
def list_staff_devices(hub: Hub = Depends(get_hub), actor: str = Depends(need("configure"))):
    return [{"id": d["id"], "name": d["name"], "subscribed": bool(d["push_sub"])} for d in hub.db.staff_devices()]


@app.delete("/api/staff-devices/{did}", status_code=204)
def delete_staff_device(did: str, hub: Hub = Depends(get_hub), actor: str = Depends(need("configure"))):
    hub.db.delete_staff_device(did)
    hub.db.audit(actor, "staff_device_removed", did)


@app.post("/api/staff-devices/{did}/test")
def test_staff_device(did: str, hub: Hub = Depends(get_hub), actor: str = Depends(need("configure"))):
    from app.notify import _webpush
    d = next((x for x in hub.db.staff_devices() if x["id"] == did), None)
    if not d or not d["push_sub"]:
        raise HTTPException(404, "no such device, or it has not allowed alerts yet")
    status = _webpush(d["push_sub"], "Test alert", "V.A.L.I. can reach this phone.", url=f"/s/{d['token']}", tag="test")
    hub.db.add_phone_alert(d["id"], None, "Test alert", "V.A.L.I. can reach this phone.", status)
    return {"status": status}


@app.get("/s/{token}")
def staff_page(token: str):
    return FileResponse(ROOT / "static/staff.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/s/{token}")
def staff_feed(token: str, hub: Hub = Depends(get_hub)):
    d = hub.db.staff_by_token(token)
    if not d:
        raise HTTPException(404, "unknown link")
    posts = site_mod.load_site()["posts"]
    return {"name": d["name"], "push": bool(d["push_sub"]), "push_key": os.environ.get("HS_VAPID_PUBLIC_KEY", ""),
            "alerts": hub.db.list_phone_alerts(d["id"], 30), "post": d.get("post"), "status": d.get("status") or "available",
            "posts": [{"id": k, "label": v.get("label", k)} for k, v in posts.items()]}


class PostIn(BaseModel):
    post: str | None = Field(default=None, max_length=40)


class StatusIn(BaseModel):
    status: str = Field(pattern=r"^(available|busy)$")


@app.post("/api/s/{token}/post")
def staff_set_post(token: str, body: PostIn, hub: Hub = Depends(get_hub)):
    """The steward says where they are posted (or scans the post's QR code, which opens /s/<token>?post=<id>)."""
    d = hub.db.staff_by_token(token)
    if not d:
        raise HTTPException(404, "unknown link")
    if body.post and body.post not in site_mod.load_site()["posts"]:
        raise HTTPException(422, "unknown post")
    hub.db.set_staff_post(d["id"], body.post or None)
    hub.db.audit(f"phone:{d['name']}", "staff_post", body.post or "none")
    return {"post": body.post or None}


@app.post("/api/s/{token}/status")
def staff_set_status(token: str, body: StatusIn, hub: Hub = Depends(get_hub)):
    d = hub.db.staff_by_token(token)
    if not d:
        raise HTTPException(404, "unknown link")
    hub.db.set_staff_status(d["id"], body.status)
    hub.db.audit(f"phone:{d['name']}", "staff_status", body.status)
    return {"status": body.status}


@app.post("/api/s/{token}/events/{eid}/accept")
def staff_accept(token: str, eid: str, hub: Hub = Depends(get_hub)):
    """'On my way': the steward an event was sent to takes it (recorded for the handover report's response times)."""
    d = hub.db.staff_by_token(token)
    if not d:
        raise HTTPException(404, "unknown link")
    ev = hub.db.get_event(eid)
    if not ev or ev.get("assigned_to") != d["id"]:
        raise HTTPException(404, "this event was not sent to this phone")
    if ev["status"] not in ev_mod.OPEN:
        raise HTTPException(409, f"the event is already {ev['status']}")
    if any(a["action"] == "accepted" for a in hub.db.event_actions([eid])):
        return {"ok": True, "already": True}
    hub.db.add_event_action(eid, "accepted", f"phone:{d['name']}", device_id=d["id"])
    hub.db.set_staff_status(d["id"], "busy")
    hub.db.audit(f"phone:{d['name']}", "event_accepted", eid)
    return {"ok": True}


_PHONE_FIELDS = ("id", "type", "title", "meaning", "dispatch_label", "camera_id", "zone", "ts_alert", "status", "note", "handled_by",
                 "assigned_to")


@app.get("/api/s/{token}/events")
def staff_events(token: str, hub: Hub = Depends(get_hub)):
    """Open safety events for a staff phone: text only (no snapshot, no box), same list the console shows."""
    if not hub.db.staff_by_token(token):
        raise HTTPException(404, "unknown link")
    d = hub.db.staff_by_token(token)
    rows = [ev_mod.decorate(r) for r in hub.db.list_events("open", 40)]
    accepted = {a["event_id"] for a in hub.db.event_actions([r["id"] for r in rows if r.get("assigned_to") == d["id"]])
                if a["action"] == "accepted"}
    out = []
    for r in rows:
        e = {k: r.get(k) for k in _PHONE_FIELDS}
        e["mine"] = r.get("assigned_to") == d["id"]                  # sent to this phone: shown first, with "On my way"
        e["assigned_to"] = None if e["mine"] or not r.get("assigned_to") else "another steward"   # no ids of other phones
        e["accepted"] = r["id"] in accepted
        out.append(e)
    out.sort(key=lambda e: not e["mine"])
    return {"events": out, "false_alarm_reasons": list(ev_mod.FALSE_ALARM_REASONS)}


@app.post("/api/s/{token}/events/{eid}/{action}")
def staff_event_action(token: str, eid: str, action: str, body: ActionIn | None = None, hub: Hub = Depends(get_hub)):
    """Act on an event from the phone with the operator role (never configure). Logged as `phone:<device name>`."""
    d = hub.db.staff_by_token(token)
    if not d:
        raise HTTPException(404, "unknown link")
    if action not in ev_mod.ACTIONS or action not in ANALYTICS["roles"]["operator"]:
        raise HTTPException(404, f"action must be one of {', '.join(ev_mod.ACTIONS)}")
    body = body or ActionIn()
    body.device_id = None                       # a phone cannot send an event to another phone
    out = _do_event_action(hub, eid, action, f"phone:{d['name']}", body, by_device=d["id"])
    return {k: out.get(k) for k in (*_PHONE_FIELDS, "webhook")}


@app.post("/api/s/{token}/subscribe")
async def staff_subscribe(token: str, request: Request, hub: Hub = Depends(get_hub)):
    sub = await request.json()
    if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://"):
        raise HTTPException(422, "not a push subscription")
    if not hub.db.set_staff_sub(token, json.dumps(sub)):
        raise HTTPException(404, "unknown link")
    return {"ok": True}


@app.get("/api/alerts/{aid}/snapshot.jpg")
def snapshot(aid: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    row = hub.db.get_alert(aid)       # by id: the old lookup only searched the newest 500 alerts, so older photos 404ed
    if not row or not row["snapshot"] or not Path(row["snapshot"]).exists():
        raise HTTPException(404, "snapshot not found (may have expired)")
    hub.db.audit(actor, "view_snapshot", aid)
    return FileResponse(row["snapshot"], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=60"})


@app.get("/api/persons/{pid}/thumb.jpg")
def person_thumb(pid: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    """Small face crop of the enrolled reference, shown next to alerts so operators can compare."""
    from fastapi.responses import Response
    p = next((p for p in hub.watchlist.people() if p.id == pid), None)
    if not p or not p.thumb:
        raise HTTPException(404, "no thumbnail")
    return Response(p.thumb, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@app.get("/api/stats")
def stats(hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    counts = hub.db.alert_counts()
    people = hub.watchlist.people()
    cams = list(hub.cameras.values())
    return {
        "cameras_total": len(cams),
        "cameras_online": sum(1 for c in cams if c.status == "running"),
        "watchlist": len(people),
        "missing": sum(1 for p in people if p.category is Category.MISSING),
        "suspect": sum(1 for p in people if p.category is Category.SUSPECT),
        "alerts_pending": counts.get("pending", 0),
        "alerts_confirmed": counts.get("confirmed", 0),
        "alerts_dismissed": counts.get("dismissed", 0),
        "faces_checked": hub.faces_checked,
        "uptime_s": int(time.time() - hub.started),
    }


@app.get("/api/cases")
def cases(hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    seen = hub.db.cases()
    out = []
    for p in hub.watchlist.people():
        c = seen.get(p.id, {})
        out.append({"id": p.id, "name": p.name, "category": p.category.value, "case_id": p.case_id,
                    "sightings": c.get("sightings", 0), "last_ts": c.get("last_ts"),
                    "last_camera": c.get("last_camera"), "pending": c.get("pending", 0),
                    "confirmed": c.get("confirmed", 0), "dismissed": c.get("dismissed", 0)})
    out.sort(key=lambda x: (x["last_ts"] is None, -(x["last_ts"] or 0)))
    return out


@app.get("/api/cases/{pid}/trail")
def case_trail(pid: str, hours: float = 6.0, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    """Where a watchlist person was seen, camera by camera, oldest first, with each camera's place on the site map."""
    p = next((p for p in hub.watchlist.people() if p.id == pid), None)
    if not p:
        raise HTTPException(404, "no such person")
    hours = max(0.25, min(hours, 72.0))
    site = site_mod.load_site()
    sightings = []
    for a in hub.db.trail(pid, time.time() - hours * 3600):
        place = site_mod.place_of_camera(site, a["camera"])
        sightings.append({**a, "label": place["label"] if place else a["camera"],
                          "x": place["x"] if place else None, "y": place["y"] if place else None})
    hub.db.audit(actor, "view_trail", f"{pid} {p.name} hours={hours:g}")
    return {"person": {"id": p.id, "name": p.name, "category": p.category.value, "case_id": p.case_id},
            "hours": hours, "sightings": sightings, "map": site["map"],
            "cameras": [{"id": k, "x": v["x"], "y": v["y"], "label": v.get("label", k)} for k, v in site["cameras"].items()]}


@app.get("/api/site")
def site_map(actor: str = Depends(need("view"))):
    s = site_mod.load_site()
    return {"map": s["map"], "cameras": s["cameras"], "posts": s["posts"], "zones": s["zones"]}


@app.get("/api/handover")
def handover(hours: float = 8.0, since: float | None = None, hub: Hub = Depends(get_hub), actor: str = Depends(need("view"))):
    """Shift handover: cases, events and response times, false alarms, open items, camera outages, staff activity."""
    until = time.time()
    since = since if since is not None else until - max(0.25, min(hours, 72.0)) * 3600
    people = {p.id: {"name": p.name, "category": p.category.value, "case_id": p.case_id} for p in hub.watchlist.people()}
    devices = {d["id"]: d["name"] for d in hub.db.staff_devices()}
    report = build_handover(hub.db, people, since, until, devices)
    report["festival"] = FESTIVAL
    report["prepared_by"] = actor
    hub.db.audit(actor, "handover_report", f"since={since:.0f}")
    return report


@app.get("/handover")
def handover_page():
    return FileResponse(ROOT / "static/handover.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/audit")
def audit(hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    return hub.db.list_audit()


# ---- cameras ----
class CameraIn(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    source: str  # file path, rtsp:// URL or webcam index
    stride: int = 3


def valid_source(src: str) -> bool:
    """Webcam index, network stream URL, or a video file inside data/video (no arbitrary local paths)."""
    src = src.strip()
    if src.isdigit() and int(src) < 16:
        return True
    if src.lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
        return True
    try:
        p = (ROOT / src).resolve() if not Path(src).is_absolute() else Path(src).resolve()
        return p.is_file() and (ROOT / "data/video").resolve() in p.parents
    except OSError:
        return False


@app.get("/api/cameras")
def cameras(hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    return [{"id": c.cam_id, "source": c.source, "status": c.status, "fps": round(c.fps, 1), "vision": c.vision}
            for c in list(hub.cameras.values())]


class VisionIn(BaseModel):
    mode: str = Field(pattern=r"^(off|night|smoke)$")


@app.put("/api/cameras/{cid}/vision")
def set_camera_vision(cid: str, body: VisionIn, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    """Night / smoke enhancement for one camera's live view and face matching (see app/vision.py)."""
    cam = hub.cameras.get(cid)
    if not cam:
        raise HTTPException(404, "no such camera")
    if cam.vision != body.mode:
        cam.set_vision(body.mode)
        hub.db.audit(actor, "camera_vision", f"{cid} {body.mode}")
    return {"id": cid, "vision": cam.vision}


@app.post("/api/cameras", status_code=201)
def add_camera(cam: CameraIn, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    if not valid_source(cam.source):
        raise HTTPException(422, "source must be a webcam index, rtsp/http URL, or a video file under data/video")
    try:
        hub.add_camera(cam.id, cam.source, max(1, min(cam.stride, 30)))
    except ValueError as e:
        raise HTTPException(409, str(e))
    hub.db.audit(actor, "add_camera", f"{cam.id} {cam.source}")
    return {"ok": True}


@app.delete("/api/cameras/{cid}")
def remove_camera(cid: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    if not hub.remove_camera(cid):
        raise HTTPException(404, "no such camera")
    hub.db.audit(actor, "remove_camera", cid)
    return {"ok": True}


@app.get("/stream/{cid}.mjpg")
async def stream(cid: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    cam = hub.cameras.get(cid)
    if not cam:
        raise HTTPException(404, "no such camera")

    async def gen():
        last = -1
        while hub.cameras.get(cid) is cam:   # stop when the camera is removed (or replaced under the same id)
            seq, jpg = cam.latest()
            if seq != last and jpg:
                last = seq
                yield b"--f\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
            await asyncio.sleep(0.5 / STREAM_FPS)   # poll at twice the encode rate: new frames go out promptly

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=f")


@app.websocket("/ws")
async def ws(sock: WebSocket):
    if TOKEN and sock.query_params.get("token") != TOKEN:
        await sock.close(code=4401)
        return
    hub: Hub = sock.app.state.hub
    await sock.accept()
    q = hub.subscribe()

    async def reader():   # notices a closed browser tab at once (not only when the next alert fails to send)
        try:
            while True:
                await sock.receive_text()
        except (WebSocketDisconnect, RuntimeError):
            pass

    async def writer():
        while True:
            await sock.send_json(await q.get())

    tasks = [asyncio.create_task(reader()), asyncio.create_task(writer())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        hub.unsubscribe(q)


# ---- footage search ("find this lost person in recorded video") ----
VIDEO_DIR = ROOT / "data/video"
VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv", ".webm"}


def video_path(name: str) -> Path:
    """Plain filenames inside data/video only: no separators, no traversal."""
    if name != Path(name).name or Path(name).suffix.lower() not in VIDEO_EXT or name.startswith(("_", ".")):
        raise HTTPException(422, "invalid video name")
    p = VIDEO_DIR / name
    if not p.is_file():
        raise HTTPException(404, "no such video")
    return p


@app.get("/api/videos")
def videos(actor: str = Depends(auth)):
    out = []
    files = sorted(VIDEO_DIR.glob("*"), key=lambda p: (not p.name.startswith("synthetic"), p.name)) if VIDEO_DIR.exists() else []
    for p in files:
        if p.suffix.lower() in VIDEO_EXT and not p.name.startswith(("_", ".")) and p.name != "annotated.mp4":
            cap = cv2.VideoCapture(str(p))
            dur = (cap.get(cv2.CAP_PROP_FRAME_COUNT) / (cap.get(cv2.CAP_PROP_FPS) or 25.0)) if cap.isOpened() else 0
            cap.release()
            out.append({"name": p.name, "duration": round(dur, 1)})
    return out


@app.get("/api/videos/{name}/file")
def video_file(name: str, actor: str = Depends(auth)):
    return FileResponse(video_path(name))


@app.post("/api/search", status_code=202)
async def start_search(video: str = Form(...), threshold: float = Form(0.45),
                       files: list[UploadFile] = File(...), hub: Hub = Depends(get_hub),
                       actor: str = Depends(auth)):
    path = video_path(video)
    if not 0.3 <= threshold <= 0.9:
        raise HTTPException(422, "threshold must be between 0.3 and 0.9")
    imgs = await read_images(files)

    def work():   # off the event loop: the face model may be busy with the live cameras
        embs = []
        for name, img in imgs:
            try:
                with hub.engine_lock:
                    embs.append(embedding_from_image(hub.engine, img))
            except EnrolError as e:
                raise HTTPException(422, f"{name}: {e}")
        return hub.search.start(embs, str(path), threshold, owner=actor)
    try:
        job = await run_in_threadpool(work)
    except SearchBusy as e:
        raise HTTPException(429, str(e))
    job.video = path.name
    hub.db.audit(actor, "footage_search", f"job={job.id} video={path.name} photos={len(imgs)} thr={threshold}")
    return {"job": job.id}


@app.get("/api/search/{job_id}")
def search_status(job_id: str, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    job = hub.search.get(job_id)
    if not job:
        raise HTTPException(404, "no such search")
    return job.public()


@app.get("/api/search/{job_id}/thumb/{index}.jpg")
def search_thumb(job_id: str, index: int, hub: Hub = Depends(get_hub), actor: str = Depends(auth)):
    from fastapi.responses import Response
    data = hub.search.thumb(job_id, index)
    if not data:
        raise HTTPException(404, "no such sighting")
    return Response(data, media_type="image/jpeg")
