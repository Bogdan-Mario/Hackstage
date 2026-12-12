# Hackstage demo image (CPU). Data and model caches live in volumes: see docker-compose.yml and k8s/.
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
COPY tests tests

ENV PYTHONUTF8=1 \
    HS_DEMO=1 \
    HS_DB=/app/data/demo.db \
    HS_DEMO_WATCHLIST=data/chokepoint/watchlist \
    HS_DEMO_VIDEO=data/video/chokepoint_P1E_S1_C1.mp4 \
    HS_DEMO_VIDEO2=data/video/fall_reel.mp4 \
    HS_FALLS=1 HS_FALL_CAMS=room-1 HS_FALL_ZONE=demo
EXPOSE 8765
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8765"]
