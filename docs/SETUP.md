# Running Hackstage on another PC

The repo contains code only. The demo data (ChokePoint faces, fall clips) is downloaded on the new PC by one script:
ChokePoint is non-commercial (CC BY-NC 4.0) and shows real people's faces, so it is never committed or put in an image.

## A. Docker (easiest)
```
git clone https://github.com/Bogdan-Mario/Hackstage && cd Hackstage
docker compose run --rm fetch-data      # once, ~750 MB, a few minutes
docker compose up --build               # first start also downloads the face model (~280 MB)
```
Open http://localhost:8765 (give video ~10 s on first load). CPU only; no GPU needed.

## B. Kubernetes (Docker Desktop, minikube, k3s, kind)
```
docker build -t hackstage:demo .
# minikube: minikube image load hackstage:demo      kind: kind load docker-image hackstage:demo
kubectl apply -f k8s/hackstage.yaml
kubectl -n hackstage wait --for=condition=complete job/fetch-data --timeout=30m
kubectl -n hackstage rollout restart deploy/hackstage
kubectl -n hackstage port-forward svc/hackstage 8765:8765
```
Optional secrets (never put them in files): `kubectl -n hackstage create secret generic hackstage-secrets --from-literal=HS_TOKEN_ADMIN=<token>`.
Keep replicas at 1 (SQLite database, in-memory camera state).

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
