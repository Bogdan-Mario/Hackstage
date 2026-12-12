# Hackstage – festival safety console

Face recognition on camera feeds that alerts security when an **enrolled** missing person or person of
interest appears. Watchlist-only: faces that don't match are discarded, never stored. Every alert needs
a human to confirm or dismiss it, and every action is audit-logged.

## Quick start (Linux, macOS, Git Bash on Windows)
```
scripts/start.sh python          # bare metal: makes the Python 3.11 .venv, installs, runs the full demo (--bg, --minimal, --lan, --port N)
scripts/start.sh docker          # container (Docker or Podman): builds hackstage:demo if missing, compose up (--build, --reset)
scripts/start.sh status | logs | stop
```
`scripts/start.sh --help` lists every option. Any `HS_*` variable you set yourself overrides the script's defaults.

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
The dashboard has an **Add a camera** form, or use the API:
`curl -X POST localhost:8765/api/cameras -H "content-type: application/json" -d "{\"id\":\"webcam\",\"source\":\"0\"}"`
(source = webcam index, video file path, or `rtsp://` URL).

## Night / smoke picture mode
Each camera tile has a **Normal · Night · Smoke** switch (API: `PUT /api/cameras/{id}/vision` with `{"mode": "off|night|smoke"}`).
**Night** brightens dark scenes (adaptive gamma + local contrast) and shows them as green night vision; **Smoke** clears haze
from smoke machines and pyro (dark-channel dehaze) and keeps colours. Face matching uses the enhanced picture; the safety
watchers (tamper, falls, bags, crowd) keep the original one so a filter cannot hide a covered lens. Set at start with
`HS_NIGHT_CAMS=gate-1` / `HS_SMOKE_CAMS=door-crowd`. Code: `app/vision.py`.

## Find a lost person in recorded footage
Dashboard tab **Find a person**: pick a video from `data/video`, upload 1+ photos, press Search. You get a timeline of
sightings (merged within 3 s), the last-seen time, a thumbnail per sighting and a Watch button that opens the video at
that moment. Results are candidates for a human to check; searches are audit-logged and never stored on disk.
API: `POST /api/search` (multipart `video`, `threshold`, `files[]`) then poll `GET /api/search/{job}`.

## Evaluate
- `scripts/eval_threshold.py data/lfw/people 100` – true/false match rates per threshold (LFW).
- `scripts/run_offline.py data/video/synthetic_gate.mp4 3 [--annotate]` – run + score against ground truth.
- `.venv\Scripts\python.exe -m pytest tests -q` – tests (142 pass, 1 skipped when the push key is not set).

## CI (GitHub Actions)
`.github/workflows/ci.yml`: **lint** (shell, YAML, compose) and **test** (pytest, Python 3.11) on every push; **image** (builds the
Docker image and starts it with `scripts/start.sh docker`) and **smoke-python** (`scripts/start.sh python --bg`) on pull requests,
on `main` and by hand. Tests that need the locally built `data/demo` folder skip in CI. The image is never pushed to a registry (CC BY-NC data).

## Dashboard tabs
**Live monitor** (cameras + alerts to check, with side-by-side photo comparison and Undo) · **Cases** (last seen per person) ·
**Find a person** (footage search) · **Watchlist** (ID cards with height, hair, eyes) · **Friend groups** (phone alerts to friends of a confirmed missing person) · **Safety events** (falls, from body pose only) · **Activity log** (audit trail). The "How it works" button re-opens the guide.

## Layout
`app/engine.py` detect+embed (InsightFace) · `matcher.py` watchlist · `pipeline.py` track+debounce+alert ·
`service.py` camera threads · `api.py` FastAPI/WebSocket · `db.py` SQLite · `static/index.html` dashboard.

## Acceleration (NVIDIA, Intel GPU / NPU, CPU)
`app/accel.py` picks a device per model role (face, objects, pose detector, pose keypoints): CUDA if present, else the Intel
NPU / iGPU through OpenVINO, else the CPU. `GET /api/health` shows what each role uses. Override with `HS_DEVICE=cpu|cuda|gpu|npu`
or per role (`HS_DEVICE_FACE=gpu`); `python scripts/bench_devices.py` times every model on every device.
- **Intel** (Core Ultra NPU, Iris Xe / Arc iGPU): `scripts/start.sh python` installs `requirements-intel.txt` (OpenVINO build of
  onnxruntime) by itself when it finds one. The iGPU also needs the OS compute runtime (`pacman -S intel-compute-runtime`,
  `apt install intel-opencl-icd`). Compiled models are cached in `~/.cache/hackstage/openvino` (first start compiles).
- **NVIDIA**: driver supports CUDA 12.5, so use `onnxruntime-gpu==1.22.0` with the `nvidia-*-cu12` wheels (see `app/cuda_setup.py`).

Measured on a Core Ultra 7 155U laptop, full demo (4 cameras, faces on 2), nobody watching:

| | before | CPU only now | NPU + iGPU now |
|---|---|---|---|
| CPU load (of 1400%) | 1334% | 813% | **120%** |
| camera fps (gate / door-crowd) | 23 / 18 | 30 / 30 | **30 / 30** |
| face check per frame (gate / door-crowd) | 2.2 s / 6.8 s | 0.4 s / 1.8 s | **24 ms / 46 ms** |

Memory: ~775 MB resident with the NPU + iGPU (was ~1 GB): the face models are stored as fixed-shape copies in
`~/.cache/hackstage/face-models` (the dynamic batch made the NPU keep a second, lazily compiled copy of the embedder; only
the 2 of 5 models used are loaded), and `MALLOC_ARENA_MAX=2` stops glibc from keeping a memory pool per thread.

Why it got smoother: face matching runs on its own thread per camera (the video never waits for it), browser JPEGs are only
encoded while a tile is open (15 fps, `HS_STREAM_FPS`), and model / OpenCV thread pools are capped (`HS_ORT_THREADS`, `HS_CV_THREADS`)
instead of each grabbing every core. On the NPU, face embeddings match the CPU to cosine 0.9998 (alert threshold 0.50).

## Known limits
Demo uses synthetic composited faces; accuracy on real crowd footage will be lower. Real festival crowd
video rarely has usable faces: deploy at entrances/gates. Possible demographic bias. Legal (GDPR/AI Act)
review is required before any real deployment.

## Two parts, kept separate
1. **Face recognition** (above): missing persons and persons of interest, ID cards, friend groups with phone alerts.
2. **Safety analytics** (`app/analytics/`, from the festival design PDF): falls and people lying still from body pose,
   crowd density per zone, an operator queue (acknowledge / dispatch / false alarm / resolve), roles and camera health.
   **No faces, no names**: `tests/analytics/test_no_faces.py` fails if a face library is imported there.
   Start it with `HS_FALLS=1 HS_FALL_CAMS=room-1 HS_FALL_ZONE=demo` (add `HS_DENSITY=1` for crowd counts per zone from `configs/zones.yaml`) (see `docs/SETUP.md`). Thresholds: `configs/analytics.yaml`.

## Another PC
`docs/SETUP.md`: Docker, Kubernetes or plain Python. Data is downloaded by `scripts/fetch_demo_data.py` (never committed).
Decisions and licences: `docs/DECISIONS.md`, `docs/LICENCES.md`.

## Honest status (proof of concept)
Face matching: 10/10 targets, 0 false alerts on the ChokePoint walking clip. Fall detection: 11 of 16 GMDCSA-24 falls
caught (demo timers), no false alarms on the 2 sleeping clips. Crowd density runs live on the crowded ChokePoint clip (counts people in a zone; the floor size in the demo zone is assumed, not measured; no accuracy figures yet).

## Phones (all optional, all text only)
- **Staff alerts and act-from-phone** (`/s/<token>`): one private link per staff phone. Serious events (falls, person down, panic, bag left, plus fire, medical and lost-child reports) push to the phone with a cooldown and a cap; the page lets staff acknowledge, dispatch, resolve or mark a false alarm. Face matches are never pushed.
- **Report a problem** (`/report`, share it as a QR code with `scripts/report_qr.py`): any guest picks a category and a zone, no photo, name or number; rate limited, repeats merge into one event with a count.
- **Find a friend** (`/m/<token>`, the friend page): ping someone in your own group; their phone buzzes and they choose whether to answer, and only share an area name. Same group only, a cooldown, a cap, a mute switch, deleted after 30 minutes.
- **Public address**: `cloudflared tunnel --url http://localhost:8765`. A guard in `app/api.py` lets a tunnelled request reach only the phone pages; the console stays closed. Setup in `docs/SETUP.md` ("Phones and the public address").

## Crowd rules
Dense zones get closer watching (analysis runs more often, a badge on the camera tile), long queues at toilets, bar and food raise a team alert, and the **Queues** tab (`/venues`) shows which places are quiet or full with a "steer people to" tip. Settings: `crowd` in `configs/analytics.yaml`.
