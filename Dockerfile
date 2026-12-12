# Hackstage demo image (CPU). Build it with `sh scripts/build_image.sh` (uses the committed files, data included).
# The demo data (ChokePoint, CC BY-NC 4.0, real faces) is non-commercial: keep this image local, never push it to a public registry.
FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgl1 build-essential g++ \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app app
COPY static static
COPY configs configs
COPY scripts scripts
COPY models models
# the demo data goes to a read-only seed folder; scripts/docker_seed.py copies it into the data volume on first start
COPY data /opt/seed/data

# run as a normal user: model downloads (face and pose) go to its home, which is a volume in compose and Kubernetes
RUN useradd --uid 10001 --create-home app && mkdir -p /app/data /home/app/.insightface /home/app/.cache \
    && chown -R app /app /home/app && chmod +x scripts/docker_entrypoint.sh
USER 10001
ENV HOME=/home/app PYTHONUTF8=1 HS_DEVICE=cpu \
    HS_DEMO=1 HS_DB=/app/data/demo.db \
    HS_DEMO_WATCHLIST=data/chokepoint/watchlist \
    HS_DEMO_VIDEO=data/video/chokepoint_P1E_S1_C1.mp4 \
    HS_DEMO_VIDEO2=data/video/fall_reel.mp4 \
    HS_DEMO_VIDEO3=data/video/chokepoint_crowd_P2E_S5_C1.mp4 \
    HS_DEMO_EXTRA="bag-1=data/bags/aboda/video1.avi,tamper-1=data/video/tamper_demo.mp4,panic-1=data/panic/Crowd-Activity-All.avi" \
    HS_FACE_CAMS=gate-1,door-crowd \
    HS_FALLS=1 HS_FALL_CAMS=room-1 HS_FALL_ZONE=demo HS_DENSITY=1 \
    HS_BAGS=1 HS_BAG_CAMS=bag-1 HS_BAG_UNATTENDED_S=10 HS_INTRUSION=1 HS_TAILGATE=1 \
    HS_TAMPER=1 HS_TAMPER_CAMS=tamper-1 HS_PANIC=1 HS_PANIC_CAMS=panic-1
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8765/api/health',timeout=4)"
ENTRYPOINT ["scripts/docker_entrypoint.sh"]
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8765"]
