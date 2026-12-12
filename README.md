<div align="center">

<img src="docs/assets/vali-logo.svg" width="120" alt="V.A.L.I. logo">

# V.A.L.I.

### Vision AI for Live Intervention

**A privacy-first safety console for festivals and large events.**<br>
It finds people who were deliberately reported missing, spots falls, crowding and abandoned bags on live cameras,
and puts every alert in front of a human who decides what happens next.

[![CI](https://github.com/Bogdan-Mario/Hackstage/actions/workflows/ci.yml/badge.svg)](https://github.com/Bogdan-Mario/Hackstage/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![OpenVINO](https://img.shields.io/badge/Intel%20NPU%20%2F%20GPU-OpenVINO-0071C5?logo=intel&logoColor=white)
![Docker](https://img.shields.io/badge/Docker%20%7C%20Podman-ready-2496ED?logo=docker&logoColor=white)
![Status](https://img.shields.io/badge/status-proof%20of%20concept-orange)

[Quick start](#-quick-start) · [Features](#-features) · [Privacy](#-privacy-by-design) · [Hardware acceleration](#-hardware-acceleration) · [Docs](#-documentation) · [Demo script](DEMO.md)

</div>

> [!WARNING]
> **Proof of concept, built at a hackathon.** Face recognition on public cameras is regulated (GDPR, EU AI Act).
> A legal review is required before any real deployment. The demo data (ChokePoint) shows real people and is
> licensed for **non-commercial use only**.

---

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

### 🔎 Find people
- **Watchlist-only face matching**: only people deliberately enrolled (a missing child, a person of interest) are looked for.
  Every other face is compared in memory and discarded, never stored.
- **Find a person in recorded footage**: upload a few photos, get a timeline of sightings, the last-seen time and a *Watch* button.
- **Cases**: one card per person, "last seen 2 min ago on gate-1", and a **last-seen trail**: every sighting on the
  site map in order, with the snapshots ("last seen at Main gate, coming from Toilets north").
- **ID cards** with height, hair and eye colour, cross-checked against the camera picture.
- **Friend groups**: friends of a confirmed missing person get a phone alert, and can ping each other with consent.

</td>
<td width="50%" valign="top">

### 🚨 Safety analytics (no faces, no names)
- **Falls** and **people lying still**, from body pose.
- **Crowd density** per zone, with heightened watch when a zone fills up.
- **Queues** at toilets, bars and food stands, with "steer people to…" tips.
- **Bags left alone**, **restricted areas**, **tailgating** at doors.
- **Camera tampering** (covered, blurred or moved lens) and **crowd panic** (sudden running).
- Snapshots have heads blurred before they are written.

</td>
</tr>
<tr>
<td valign="top">

### 🧑‍✈️ Operator console
- Live camera wall: maximise a camera, switch with the arrow keys.
- Side-by-side photo comparison, *Same person* / *Not them*, Undo.
- Event queue: acknowledge, dispatch, false alarm, resolve.
- **Dispatch by location**: "Send Ana (First aid post, 21 m)": the nearest free steward's phone gets the job.
- **Shift handover report**: open items, response times, false alarms, outages and who did what, printable.
- **Night** and **Smoke** picture modes for dark or hazy scenes.
- Roles (viewer / operator / admin), audit log of every action.

</td>
<td valign="top">

### 📱 Phones (text only)
- **Staff alerts**: serious events push to a staff phone, which can act on them. Stewards set their post and
  whether they are free; a job sent to them comes first, with *On my way*.
- **Report a problem**: guests scan a QR code, pick a category and a zone. No photo, name or number.
- **Find a friend** inside your own group, answered only if they choose to.
- A tunnel guard keeps the console closed to the public internet.

</td>
</tr>
</table>

<div align="center">
<img src="docs/assets/screenshot-live-monitor.png" alt="The V.A.L.I. live monitor: four camera feeds, a fall on room-1, and face-match alerts waiting for an operator to confirm">
<br><sub>The live monitor: four cameras at full frame rate, a fall on <code>room-1</code>, and face matches waiting for a human to decide.</sub>
</div>

## 🔒 Privacy by design

| Principle | How |
|---|---|
| Look only for people who were reported | Watchlist-only matching; non-matching faces are never stored |
| A human decides | Every alert needs *Same person* / *Not them*; nothing is dispatched by itself |
| Keep as little as possible | Snapshots auto-deleted after 24 h; footage searches are never written to disk |
| Two separate systems | `app/analytics/` may never import a face model; a test fails the build if it does |
| Nothing identifying leaves the console | Phone pushes and dispatch webhooks carry text only; face matches are never pushed |
| Accountability | Every view, confirmation and dispatch is in the audit log |

## 🚀 Quick start

**Requirements:** Linux, macOS or Windows (Git Bash) with [uv](https://docs.astral.sh/uv/) or Python 3.11, **or** Docker / Podman.
The demo data ships with the repository.

```bash
git clone https://github.com/Bogdan-Mario/Hackstage && cd Hackstage

scripts/start.sh python          # bare metal: creates .venv, installs, starts the full demo
scripts/start.sh docker          # or in a container (Docker or Podman): pulls the ghcr.io image, or builds it
```

Open **http://localhost:8765**, type an operator name top-right, and the first face alert appears after about 20 seconds.
The first start downloads the face and pose models (~300 MB).

| Command | What it does |
|---|---|
| `scripts/start.sh python --bg` | Run in the background (log in `data/run/server.log`) |
| `scripts/start.sh python --minimal` | Only the face and fall cameras, for a weak laptop |
| `scripts/start.sh python --lan` | Reachable from other devices on the network |
| `scripts/start.sh docker --intel` | Container on an Intel iGPU (OpenVINO) |
| `scripts/start.sh docker --reset` | Fresh container data |
| `scripts/start.sh status` · `logs` · `stop` | Check, follow, stop whatever the script started |

`scripts/start.sh --help` lists every option. Kubernetes manifests are in [`k8s/`](k8s), and every setup is described in [docs/SETUP.md](docs/SETUP.md).

<details>
<summary><b>Add a real camera</b></summary>

Use the **Add a camera** form in the dashboard, or the API:

```bash
curl -X POST localhost:8765/api/cameras -H "content-type: application/json" -d '{"id":"webcam","source":"0"}'
```

`source` is a webcam index, a video file in `data/video`, or an `rtsp://` URL.
</details>

<details>
<summary><b>Configuration</b></summary>

Settings are environment variables (the project's code name was *Hackstage*, hence the `HS_` prefix). Any variable you set wins over the script's defaults.

| Variable | Default | Meaning |
|---|---|---|
| `HS_DEVICE` | `auto` | `cpu`, `cuda`, `gpu`, `npu`; per model role: `HS_DEVICE_FACE`, `HS_DEVICE_OBJECTS`, `HS_DEVICE_POSE_DET`, `HS_DEVICE_POSE` |
| `HS_FACE_CAMS` | all | Cameras that run face matching (the heaviest job) |
| `HS_TOKEN_VIEWER` / `_OPERATOR` / `_ADMIN` | none | Access tokens per role; with none set, everyone is admin (demo only) |
| `HS_ALERT_T` / `HS_REVIEW_T` | `0.50` / `0.38` | Face match thresholds (strong / weak) |
| `HS_RETENTION_H` | `24` | Hours before alert snapshots are deleted |
| `HS_EVENT_RETENTION_H` / `HS_LOG_RETENTION_H` / `HS_AUDIT_RETENTION_H` | `72` / `72` / `720` | Hours before safety events (and their files), phone and friend notifications, and the audit log are deleted |
| `HS_FESTIVAL` | `Beach, Please!` | Festival name on the console and the friends' phone page |
| `HS_BIND` | `127.0.0.1` | Docker Compose only: the address the port is published on (`0.0.0.0` for the network, set tokens first) |
| `HS_NIGHT_CAMS` / `HS_SMOKE_CAMS` | none | Cameras that start in night or smoke picture mode |
| `HS_STREAM_FPS` | `15` | Frames per second sent to each browser tile |
| `HS_DISPATCH_WEBHOOK` | none | Text-only webhook for dispatched events |

Watcher thresholds live in [`configs/analytics.yaml`](configs/analytics.yaml); zones, restricted areas and doors in `configs/zones.yaml`, `restricted.yaml` and `doors.yaml`.
The site map (camera positions, steward posts, report areas, in metres) is [`configs/site.yaml`](configs/site.yaml); `HS_SITE_CONFIG` points to another one.
</details>

## ⚡ Hardware acceleration

`app/accel.py` picks the fastest device **per model**: NVIDIA CUDA, the **Intel NPU and iGPU** through OpenVINO, or the CPU.
On an Intel Core Ultra laptop the face models run on the NPU and the detectors on the iGPU. `GET /api/health` shows the choice,
and `python scripts/bench_devices.py` times every model on every device.

Full demo (4 cameras), Core Ultra 7 155U laptop, nobody watching:

| | CPU only, before | CPU only, now | **NPU + iGPU** |
|---|---|---|---|
| CPU load (of 1400%) | 1334% | 813% | **120%** |
| Camera fps (gate / crowd) | 23 / 18, video froze | 30 / 30 | **30 / 30** |
| Face check per frame (gate / crowd) | 2.2 s / 6.8 s | 0.4 s / 1.8 s | **24 ms / 46 ms** |
| Memory | ~1.0 GB | 950 MB | **~775 MB** |

On the NPU, face embeddings match the CPU to cosine 0.9998 (alert threshold 0.50).
Intel setup is automatic with `scripts/start.sh python`; the iGPU also needs the OS compute runtime
(`intel-compute-runtime` on Arch, `intel-opencl-icd` on Ubuntu). NVIDIA: `onnxruntime-gpu` (see [docs/SETUP.md](docs/SETUP.md)).

## 🏗️ How it works

```mermaid
flowchart LR
    CAM[Cameras<br>webcam · file · RTSP] --> CW[Camera thread<br>per camera]
    CW -->|newest frame| FACE[Face thread<br>detect + embed]
    FACE --> WL{Watchlist<br>match?}
    WL -->|no| DROP[Discarded]
    WL -->|yes, several sightings| ALERT[Alert]
    CW -->|raw frame| AN[Safety watchers<br>pose · objects · scene]
    AN --> EV[Event queue]
    ALERT --> OP((Operator<br>decides))
    EV --> OP
    OP --> LOG[(Audit log)]
    OP --> PH[Staff phones<br>text only]
    CW -->|only while watched| UI[Browser tiles]
```

The video never waits for analysis: face matching and the watchers run on their own threads and always take the newest frame.

| Path | What lives there |
|---|---|
| `app/engine.py` · `matcher.py` · `pipeline.py` | Face detection + embedding (InsightFace), watchlist, tracking and alerts |
| `app/analytics/` | Falls, density, queues, bags, intrusion, tailgating, tamper, panic, phone alerts (no face code allowed) |
| `app/service.py` · `app/accel.py` · `app/vision.py` | Camera threads, device selection, night / smoke picture modes |
| `app/api.py` · `app/db.py` | FastAPI + WebSocket API, SQLite |
| `static/` | Operator dashboard, phone pages, report page |
| `scripts/` | Start script, benchmarks, evaluation, data tools |
| `tests/` | Tests: face, analytics, API, stability, devices |

## 📊 Honest status

| | Result |
|---|---|
| Face matching, ChokePoint walking clip | 10 of 10 targets found, 0 false alerts |
| Face matching, LFW (100 people, 64k impostor pairs) | 94% of genuine matches at threshold 0.50, 0 false matches |
| Fall detection, GMDCSA-24 | 11 of 16 falls caught, no false alarms on the 2 sleeping clips |
| Crowd density | Runs live; the demo zone's floor area is assumed, not measured |

**Known limits:** real festival crowds rarely show usable faces, so face cameras belong at entrances and gates. There may be
demographic bias. Bag detection misses small or overhead bags. Panic thresholds were tuned on the test clips themselves.
Head blurring in snapshots can miss a person (a crowd snapshot showed one unblurred face), and stored video clips are not blurred yet.

## 🧪 Development

```bash
.venv/bin/python -m pytest tests -q         # all pass; 1 skips unless a real VAPID push key is set
python scripts/bench_devices.py              # per-model speed on each device
HS_WATCHLIST=data/chokepoint/watchlist .venv/bin/python scripts/run_offline.py data/video/chokepoint_P1E_S1_C1.mp4   # score face matching against ground truth
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint (shellcheck, ruff, YAML, compose) and the tests on every push.
On pull requests it also builds the CPU and Intel images, starts the CPU one, and smoke-tests the bare-metal start.

## 📚 Documentation

| Document | Contents |
|---|---|
| [docs/STATUS.md](docs/STATUS.md) | What works today and the known gaps |
| [docs/SETUP.md](docs/SETUP.md) | Docker, Kubernetes, plain Python, GPUs, phones and the public address |
| [DEMO.md](DEMO.md) | The 4-minute demo script |
| [docs/PITCH.md](docs/PITCH.md) | The pitch |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Design decisions and why |
| [docs/LICENCES.md](docs/LICENCES.md) | Every model and dataset, with its licence |

## 🙏 Credits

Built on [InsightFace](https://github.com/deepinsight/insightface) (face models, non-commercial research licence),
[RTMPose / rtmlib](https://github.com/Tau-J/rtmlib) and [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX) (Apache-2.0),
[ONNX Runtime](https://onnxruntime.ai), [OpenVINO](https://github.com/openvinotoolkit/openvino), [OpenCV](https://opencv.org) and [FastAPI](https://fastapi.tiangolo.com).
Demo footage: the [ChokePoint dataset](https://zenodo.org/records/815657) (CC BY-NC 4.0) and
[GMDCSA-24](https://github.com/ekramalam/GMDCSA24-A-Dataset-for-Human-Fall-Detection-in-Videos) (MIT). Full list in [docs/LICENCES.md](docs/LICENCES.md).

## 📄 License

The code is licensed under the [Apache License 2.0](LICENSE). The bundled demo data and
face models have their own **non-commercial** terms (see [docs/LICENCES.md](docs/LICENCES.md)); the published images include the
demo data, so the same terms apply to them.
