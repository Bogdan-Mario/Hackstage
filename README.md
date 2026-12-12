# Hackstage – festival safety console

Face recognition on camera feeds that alerts security when an **enrolled** missing person or person of
interest appears. Watchlist-only: faces that don't match are discarded, never stored. Every alert needs
a human to confirm or dismiss it, and every action is audit-logged.

## Run (Windows, Python 3.11 venv in `.venv`)
```
# one-time: build demo data
.venv\Scripts\python.exe scripts\fetch_lfw.py data\lfw            # LFW face dataset (research use)
.venv\Scripts\python.exe scripts\make_synthetic_feed.py 90 3      # synthetic gate video + 3-photo references

# start the console with the demo watchlist + synthetic camera
set HS_DEMO=1
.venv\Scripts\python.exe -m uvicorn app.api:app --port 8765       # open http://localhost:8765
```
Use a port other than 8000 (it is taken on this machine). Optional: `set HS_TOKEN=secret` to require a token.

## Add a real camera
Dashboard has no camera form yet; use the API:
`curl -X POST localhost:8765/api/cameras -H "content-type: application/json" -d "{\"id\":\"webcam\",\"source\":\"0\"}"`
(source = webcam index, video file path, or `rtsp://` URL).

## Find a lost person in recorded footage
Dashboard tab **Find a person**: pick a video from `data/video`, upload 1+ photos, press Search. You get a timeline of
sightings (merged within 3 s), the last-seen time, a thumbnail per sighting and a Watch button that opens the video at
that moment. Results are candidates for a human to check; searches are audit-logged and never stored on disk.
API: `POST /api/search` (multipart `video`, `threshold`, `files[]`) then poll `GET /api/search/{job}`.

## Evaluate
- `scripts/eval_threshold.py data/lfw/people 100` – true/false match rates per threshold (LFW).
- `scripts/run_offline.py data/video/synthetic_gate.mp4 3 [--annotate]` – run + score against ground truth.
- `.venv\Scripts\python.exe -m pytest tests -q` – tests (24).

## Dashboard tabs
**Live monitor** (cameras + alerts to check, with side-by-side photo comparison and Undo) · **Cases** (last seen per person) ·
**Find a person** (footage search) · **Watchlist** (add/remove people) · **Activity log** (audit trail). The "How it works" button re-opens the guide.

## Layout
`app/engine.py` detect+embed (InsightFace) · `matcher.py` watchlist · `pipeline.py` track+debounce+alert ·
`service.py` camera threads · `api.py` FastAPI/WebSocket · `db.py` SQLite · `static/index.html` dashboard.

## GPU note
Driver supports CUDA 12.5, so use `onnxruntime-gpu==1.22.0` with the `nvidia-*-cu12` wheels (see `app/cuda_setup.py`).

## Known limits
Demo uses synthetic composited faces; accuracy on real crowd footage will be lower. Real festival crowd
video rarely has usable faces: deploy at entrances/gates. Possible demographic bias. Legal (GDPR/AI Act)
review is required before any real deployment.
