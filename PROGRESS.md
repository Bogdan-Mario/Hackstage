# Hackstage – progress (last updated Sat 2026-12-12, evening)

**Deadline: Sunday 2026-12-13 at 10:00.** Hackathon, judged, festival theme "Beach Please!". Team of four.

## What it is
Face recognition on camera feeds that alerts security when an **enrolled** missing person or person of
interest appears. Watchlist-only matching: non-matching faces are discarded, never stored. A human confirms
every alert. Everything is audit-logged.

## Done (142 tests passing)
- **Beyond the face system** (see README "Two parts" and "Phones"): falls, crowd density with heightened watch, bags, restricted areas, tailgating, camera tamper, sudden dispersal (panic), queue rules and the Queues tab, an operator event queue, staff phone alerts with act-from-phone, a guest problem-report page, find-a-friend pings, Dockerfile and Kubernetes files (never run).

## Done earlier (face system)
- Engine: InsightFace (SCRFD + ArcFace buffalo_l) on the GPU, quality gates, watchlist matcher (cosine, 0.50 alert / 0.38 review).
- Pipeline: tracker + debounce (2 strong sightings) + 30 s cooldown per person per camera.
- API (FastAPI) + SQLite + WebSocket: persons, alerts (confirm / dismiss / undo), cameras, MJPEG stream, stats, cases, audit, optional token (`HS_TOKEN`).
- Footage search: scan a video for a photo, timeline of sightings, last-seen, Watch button.
- Dashboard (`static/index.html`): Live monitor, Cases, Find a person, Watchlist, Activity log. Side-by-side photo compare, Undo, held "N new alerts" bar, toasts, guide.
- Demo data: LFW faces with neutral aliases + synthetic gate video over a Mixkit festival clip (`scripts/make_synthetic_feed.py`).
- Docs: `README.md` (run + layout), `DEMO.md` (4-minute judge script).

## Numbers to quote
- LFW, 100 people / 64k impostor comparisons: at threshold 0.50, 94% of genuine matches found, 0 false matches (best impostor 0.31).
- Synthetic gate video: 5 of 6 targets found, 0 false alerts among 45 bystanders, alerts about 0.6 s after appearing (one took 5.6 s).
- Miss: SUSPECT-02 (hard photo, score 0.29). Left in on purpose as an honest result.
- Footage search: MISSING-01 truly on screen 45.4–52.0 s, found 46.0–51.2 s, no false sightings.
- Speed: ~29 fps single camera offline; ~10–11 fps per camera with two cameras live.
- Real festival stock footage had almost no usable faces → pitch = cameras at entrances/gates.

## How to run
```
set HS_DEMO=1
.venv\Scripts\python.exe -m uvicorn app.api:app --port 8765     # http://localhost:8765  (port 8000 is taken on this PC)
.venv\Scripts\python.exe -m pytest tests -q
```
Data folders (`data/lfw`, `data/video`, `data/demo`) are generated; see README "Run" to rebuild them.

## Gotchas
- Python 3.11 venv at `.venv` (system Python is 3.13; insightface/onnx need 3.11).
- GPU: driver 555 = CUDA 12.5 → `onnxruntime-gpu==1.22.0` + `nvidia-*-cu12` wheels (`app/cuda_setup.py`). Newer onnxruntime fails (error 801).
- Keep ONE dashboard browser tab open: extra tabs with live video streams froze Chrome.
- Edit text files from Python with `PYTHONUTF8=1` / `encoding="utf-8"` (default Windows encoding corrupted `index.html` once).
- Real public-figure LFW photos must never be labelled suspect/missing by real name: demo uses aliases (`SUSPECT-01` …).

## Ideas for tomorrow (pick by value)
1. Record 2–3 short **consented** webcam clips with the team; try webcam source `0` in the camera form. Most convincing for judges.
2. Rehearse `DEMO.md` end to end on the presentation laptop (GPU speed, port, one tab).
3. Pitch slide: privacy design + the numbers above + honest limits (synthetic data, bias, legal review GDPR / EU AI Act).
4. Stretch: last-seen map across cameras, push/SMS notification to staff, fairness check on more faces, dashboard polish for narrow screens.
5. **Freeze features around 18:00** and keep the last hours for fixes and rehearsal.

## Not done / known limits
- Demo uses synthetic composited faces; accuracy on real crowd video will be lower.
- No tests for the browser UI (checked manually); full search flow tested via API, not by uploading in the browser.
- Docker image and Kubernetes were written but never built or run.
- Phone features need HTTPS (Cloudflare quick tunnel; the address changes on each start). Staff alerts were tested on one iPhone 15 only.
