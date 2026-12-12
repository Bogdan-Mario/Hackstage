# Licences of what we use

| item | use | licence | note |
|---|---|---|---|
| InsightFace buffalo_l | face recognition module only | models for non-commercial research | not used by app/analytics |
| ChokePoint dataset | demo video + ID photos | CC BY-NC 4.0 | non-commercial, credit authors |
| LFW | stranger pool for look-alike test | research use | |
| DigiFace-1M | tried, dropped | see source | |
| OpenCV, NumPy, SciPy, FastAPI, PyYAML | analytics + app | BSD / MIT / Apache | |
| RTMPose-s + YOLOX (via rtmlib) | body pose + person boxes | Apache-2.0 | downloaded to ~/.cache/rtmlib, not in repo |
| GMDCSA-24 (6 clips in data/falls, not in repo) | demo fall clips | MIT (confirmed on the GitHub repo) | credit Alam et al. |
| OmniFall, CAUCAFall | planned fall test data | check each before use | not downloaded |
| ShanghaiTech, UCF-QNRF, JHU-Crowd++, NWPU-Crowd | planned density data | check each before use | not downloaded |
| Ultralytics YOLO | not used | AGPL-3.0 | ask first |
| Le2i fall dataset | not used | non-commercial | ask first |
| YOLOX-s and YOLOX-m, COCO-trained (models/yolox_*_coco.onnx, not in repo) | people and bags for the bag and intrusion watchers | Apache-2.0 (Megvii YOLOX, official 0.1.1rc0 release) | download from the YOLOX GitHub release |
| PETS 2006 (first ~43 s of camera 1 of S2, local only) | negative test: busy station, no bag left in that part | free for academic research, copyright ISCAPS consortium (stated on the PETS page) | rebuilt from a truncated Internet Archive copy; not redistributed |
| ABODA, 11 clips (local only) | bag-watcher tests | no licence file in the GitHub repo | local testing only, never committed or redistributed; ask the authors before any wider use |
| UMN crowd-activity video (local only) | sudden-dispersal test (11 escape events) | licence not confirmed (UMN page not reachable) | local testing only, not redistributed |
| Tamper demo clip (data/video/tamper_demo.mp4) | camera-tamper test with known truth | derived from ChokePoint (CC BY-NC 4.0) | tampering simulated by scripts/make_tamper_demo.py |
| pywebpush, py-vapid | web push to phones | MPL-2.0 | used unmodified as libraries |
| http-ece | push payload encryption | MIT | |
| segno | QR code for the report page | BSD-3-Clause | |
| cloudflared (Cloudflare quick tunnel) | temporary public HTTPS address | Apache-2.0 | a tool we run, not part of the repo; sends traffic through Cloudflare |
