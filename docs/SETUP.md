# Running Hackstage on another PC

Start with the checklist below, then pick A (Docker), B (Kubernetes) or C (plain Python). Section C is the one that has been
run end to end on the team's Windows PC; A has been run end to end with Podman on Linux (via `scripts/start.sh docker`); B is written and syntax-checked but has not been run.

**Shortcut:** `scripts/start.sh python` (C) or `scripts/start.sh docker` (A) does the steps below for you; `scripts/start.sh --help` lists the options.

## What the full demo needs (checklist)

**Already in the repo after `git clone`** (committed on purpose, about 470 MB): `data/demo_seed.db` (a copy of the demo database),
`data/video/*` (ChokePoint-derived walking/crowd clips, the fall reel, the tamper demo), `data/falls/*` (GMDCSA-24 clips, MIT),
`data/chokepoint/{id,gt,watchlist}` (ID cards and the watchlist photos), the demo alert snapshots in `data/snapshots/`, and
`models/yolox_s_coco.onnx` (object detector, Apache-2.0). ChokePoint is CC BY-NC 4.0 and shows real faces: non-commercial use, give credit.

**Not in the repo, you must install or download:**
| what | how | needed for |
|---|---|---|
| Python **3.11** (not 3.12/3.13: insightface and onnxruntime wheels) | python.org or `uv python install 3.11` | everything |
| Python packages | `python -m venv .venv` then `.venv/Scripts/pip install -r requirements.txt` | everything |
| Face model (InsightFace buffalo_l, ~280 MB) | downloads itself on first start into `~/.insightface` | face matching |
| Pose models (RTMPose-s + YOLOX-tiny, rtmlib) | download themselves on first fall/density run into `~/.cache/rtmlib` | falls, crowd density |
| ABODA bag clips (no licence file: local testing only, never commit) | `data/bags/aboda/video1.avi` from github.com/kevinlin311tw/ABODA (raw `video1.avi` to `video11.avi`) | the `bag-1` demo camera |
| UMN crowd-escape video (licence unconfirmed: local only) | `data/panic/Crowd-Activity-All.avi` from the Internet Archive copy of `mha.cs.umn.edu/Movies/Crowd-Activity-All.avi` | the `panic-1` demo camera |
| Raw ChokePoint frames (2.4 GB, only to rebuild clips) | `python scripts/fetch_demo_data.py` | rebuilding data, not for running |
| Docker Desktop (only for options A and B) | docker.com | containers; Kubernetes can be enabled in its settings |

A demo camera whose video file is missing is skipped silently; the rest still runs.

**Optional GPU (NVIDIA)**: `pip uninstall onnxruntime` then `pip install onnxruntime-gpu==1.22.0 nvidia-cublas-cu12 nvidia-cudnn-cu12 nvidia-cuda-runtime-cu12 nvidia-cuda-nvrtc-cu12 nvidia-cufft-cu12 nvidia-curand-cu12 nvidia-nvjitlink-cu12`
(install only one of onnxruntime / onnxruntime-gpu, they share a module name). `app/cuda_setup.py` registers the DLL folder; no CUDA toolkit install is needed.
The models use the GPU by default and fall back to the CPU by themselves; `HS_DEVICE=cpu` forces the CPU. A 1660 Ti with driver 555 works with these wheels.

**Optional Intel GPU / NPU (Core Ultra, Iris Xe, Arc)**: `scripts/start.sh python` does it automatically (`--no-intel` to skip). By hand:
`pip uninstall onnxruntime` then `pip install -r requirements-intel.txt`; for the iGPU also install the compute runtime
(Arch `intel-compute-runtime`, Ubuntu `intel-opencl-icd`). `GET /api/health` lists the device per model; see the README "Acceleration" section.
The Docker image stays CPU-only.

**Speed tip**: face matching is the heaviest job and cameras share one engine. `HS_FACE_CAMS` limits it to the cameras that need it (empty = every camera). On the dev PC this took six cameras from ~4 fps to ~29 fps. A game on the same GPU (e.g. World of Warcraft) slows everything: close it before a demo.

**Hardware**: six cameras with all watchers is heavy (about 12 CPU cores busy on the dev PC). Close games, Docker Desktop and extra browser tabs, keep ONE dashboard tab open, and
use fewer cameras on a weaker PC (leave cameras out of `HS_DEMO_EXTRA`, or restrict watchers with `HS_BAG_CAMS`, `HS_TAMPER_CAMS`, `HS_PANIC_CAMS`, `HS_FALL_CAMS`).

**Run the full demo (plain Python, one line each variable; PowerShell: `$env:NAME="value"`)**
```
HS_DEMO=1 HS_DB=data/demo_run.db HS_DEMO_WATCHLIST=data/chokepoint/watchlist
HS_DEMO_VIDEO=data/video/chokepoint_P1E_S1_C1.mp4        # gate-1: faces
HS_DEMO_VIDEO2=data/video/fall_reel.mp4                   # room-1: falls
HS_DEMO_VIDEO3=data/video/chokepoint_crowd_P2E_S5_C1.mp4  # door-crowd: density, restricted area, tailgating
HS_DEMO_EXTRA="bag-1=data/bags/aboda/video1.avi,tamper-1=data/video/tamper_demo.mp4,panic-1=data/panic/Crowd-Activity-All.avi"
HS_FACE_CAMS=gate-1,door-crowd                            # face matching only where it is needed (big speed-up)
HS_FALLS=1 HS_FALL_CAMS=room-1 HS_FALL_ZONE=demo HS_DENSITY=1
HS_BAGS=1 HS_BAG_CAMS=bag-1 HS_BAG_UNATTENDED_S=10 HS_INTRUSION=1 HS_TAILGATE=1
HS_TAMPER=1 HS_TAMPER_CAMS=tamper-1 HS_PANIC=1 HS_PANIC_CAMS=panic-1
python -m uvicorn app.api:app --port 8765
python scripts/seed_groups.py                              # friend groups, once the app is up
```
Use a **fresh `HS_DB` for each run** (old alerts pile up otherwise). To start from the saved demo state instead, copy `data/demo_seed.db` to your `HS_DB` path
(Windows only: its snapshot paths use backslashes). Port 8000 may be taken on some PCs; the demo uses 8765.
`HS_DEMO_VIDEO*` and `HS_DEMO_EXTRA` paths are relative to the repo root. Watcher settings live in `configs/analytics.yaml`; areas in `configs/restricted.yaml`, doors in `configs/doors.yaml`, density zones in `configs/zones.yaml`.
Tokens (`HS_TOKEN_VIEWER/OPERATOR/ADMIN`) are never stored in files; with none set, everyone is admin (demo only).

**Known gaps (be honest with the judges):** bag detection misses small or overhead bags; panic thresholds were tuned on the UMN clips; intrusion and tailgating have only been tried on ChokePoint doorway footage;
the density floor size is an assumption; the Docker image and compose file have been run with Podman on Linux, but no Kubernetes cluster run yet; there are no stored face-blurred video clips yet, only blurred snapshots.

## A. Docker or Podman (no Python install needed)
Shortest: `scripts/start.sh docker` (pulls the image, starts, waits for health, seeds friend groups; `--intel` for an Intel iGPU, `--reset` for fresh data,
`--pull` for the newest published image, `--build` to build it here instead).

**Published images.** CI pushes both images from every green `main` (and `v*` tags) to GitHub's registry:
`ghcr.io/bogdan-mario/hackstage:latest` (CPU) and `:latest-intel` (Intel iGPU), plus `:sha-<commit>` tags. `docker-compose.yml` uses them.
If the package is private, pulling needs a GitHub login with access to the repository, once per machine:
```
gh auth refresh -s read:packages                                         # give the gh token the package scope
gh auth token | docker login ghcr.io -u <your GitHub user> --password-stdin   # podman login works the same
git clone https://github.com/Bogdan-Mario/Hackstage && cd Hackstage
docker compose up -d app                # pulls ~1.1 GB, open http://localhost:8765 (first start downloads the face model, ~280 MB)
docker compose run --rm seed-groups     # once the app is healthy: friend groups
```
Without a login `scripts/start.sh docker` builds the image here from the committed files (not from your working folder, which may hold old
databases), and so does `docker compose build app` / `sh scripts/build_image.sh`. `HS_IMAGE` / `HS_IMAGE_INTEL` pick another tag or a local image.
Reset to a clean demo: `docker compose --profile intel down -v`. The image keeps a read-only copy of the data (`/opt/seed/data`); on first start `scripts/docker_seed.py`
copies it into the data volume and creates the database from `demo_seed.db` (fixing its Windows paths). The bag and panic cameras are skipped in the container
(the ABODA and UMN clips are not redistributable); fall, face, crowd, intrusion, tailgating and tamper cameras all run. To add them, mount the clips at `data/bags/aboda/` and `data/panic/`.
**Licence**: ChokePoint is CC BY-NC 4.0 with real faces: non-commercial use only, credit the authors. The team decided to
publish from the public repository **temporarily**; the publish job only warns. To go back to private-only, see the header of `.github/workflows/ci.yml`.

How the image and compose file are set up:
- **Two-stage build**: compilers and pip stay in the build stage; the runtime has one OpenCV (headless) instead of three and no pytest
  (2.2 GB -> 1.1 GB). Code is copied last, so a code change rebuilds only small layers. pip downloads are cached between builds (BuildKit / Buildah).
- **`ACCEL=intel`** (`docker build --build-arg ACCEL=intel .`, or `scripts/start.sh docker --intel`): OpenVINO build of
  onnxruntime plus the Intel GPU runtime; the `app-intel` service (profile `intel`) passes `/dev/dri` in. The NPU is not used in a container
  (its user-space driver is not packaged for Debian).
- **Compose hardening**: read-only root filesystem (writes go to the volumes and a `/tmp` tmpfs), all capabilities dropped, no privilege escalation,
  `init`, a 4 GB memory limit (`HS_MEM_LIMIT`), rotated logs, and a health check in the compose file (Podman ignores the image's HEALTHCHECK).
- `.dockerignore` keeps run databases, LFW data and the ABODA / UMN clips out even when building from a working folder (`docker compose build`).

## B. Kubernetes (Docker Desktop, minikube, kind, k3s)
Files: `k8s/hackstage.yaml` (namespace, config, two volumes, deployment, service, network policy), `k8s/seed-groups-job.yaml`, `k8s/ingress.yaml` (optional).
```
sh scripts/build_image.sh
# minikube: minikube image load hackstage:demo        kind: kind load docker-image hackstage:demo        Docker Desktop (Kubernetes enabled): nothing to do
kubectl apply -f k8s/hackstage.yaml
kubectl -n hackstage rollout status deploy/hackstage --timeout=15m     # first start downloads the face model
kubectl apply -f k8s/seed-groups-job.yaml                              # friend groups (waits for the app by itself)
kubectl -n hackstage port-forward svc/hackstage 8765:8765              # http://localhost:8765
```
Settings (face cameras, bag timer, device) are in the `hackstage-config` ConfigMap: edit, apply, then `kubectl -n hackstage rollout restart deploy/hackstage`.
Tokens and the dispatch webhook go in a Secret, never in a file: `kubectl -n hackstage create secret generic hackstage-secrets --from-literal=HS_TOKEN_ADMIN=<token> ...` (names in the manifest header).
Reset: `kubectl delete ns hackstage` (also removes the volumes). It needs about 2 CPU cores and 3 GB RAM free; one replica only (SQLite, in-memory camera state).
The pod runs as a non-root user with no extra privileges and a network policy that only admits the same namespace and an nginx ingress. For a GPU node you would need an NVIDIA
base image and the `nvidia.com/gpu` resource: not done, the Kubernetes setup is CPU only.
**Status:** the images are built, tested in CI and published to GHCR; the manifests parse, but a cluster run has not been done yet.

## C. No Docker
```
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt     # Linux/Mac: .venv/bin/pip
python scripts/fetch_demo_data.py
HS_DEMO=1 HS_DB=data/demo.db HS_DEMO_WATCHLIST=data/chokepoint/watchlist HS_DEMO_VIDEO=data/video/chokepoint_P1E_S1_C1.mp4 \
HS_DEMO_VIDEO2=data/video/fall_reel.mp4 HS_FALLS=1 HS_FALL_CAMS=room-1 HS_FALL_ZONE=demo uvicorn app.api:app --port 8765
```
With an NVIDIA GPU, install `onnxruntime-gpu` instead of `onnxruntime` for speed.

## Notes
- The crowded ChokePoint clips (`door-crowd` camera) are not fetched automatically; add them by hand if wanted.
- Face alerts and friend-group demo data are created in the dashboard or with `scripts/seed_groups.py` after the app is up.

## Phones and the public address (optional)
Needs: `pywebpush` and `segno` (in `requirements.txt`), `cloudflared` (free, no account: `winget install Cloudflare.cloudflared`), and push keys.
1. Keys: `python scripts/make_vapid.py` creates `HS_VAPID_PUBLIC_KEY`, `HS_VAPID_PRIVATE_KEY`, `HS_VAPID_SUBJECT` as user environment variables (never in a file; open a new terminal after). Changing them makes every phone subscribe again.
2. Start the app with `HS_PHONE_ALERTS=1` (optionally `HS_PHONE_CONSOLE_FIRST_S=10` to shorten the 30 s console-first wait for a demo).
3. Tunnel: `cloudflared tunnel --no-autoupdate --url http://localhost:8765` prints an `https://….trycloudflare.com` address. It changes on every start. Only the phone pages are reachable through it (`/s/`, `/m/`, `/report`, their `/api/` parts and `/sw.js`); everything else answers 404.
4. Staff phone: `POST /api/staff-devices` returns a private `/s/<token>` link; open it on the phone (iPhone: Safari, Share, Add to Home Screen, open from the icon, Allow alerts). Revoke with `DELETE /api/staff-devices/<id>`.
5. Friends: `python scripts/seed_groups.py`, then open a member's `/m/<token>` link on each phone. Guests: `python scripts/report_qr.py https://<tunnel address>` makes the QR code for `/report`.
Settings: `phone_alerts`, `reports`, `friend_ping`, `crowd` in `configs/analytics.yaml`. After the demo: stop the tunnel and delete the staff device.
