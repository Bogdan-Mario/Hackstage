# syntax=docker/dockerfile:1
# Hackstage demo image. Build it with `sh scripts/build_image.sh` or `scripts/start.sh docker` (committed files, data included).
# The demo data (ChokePoint, CC BY-NC 4.0, real faces) is non-commercial: credit the authors, no commercial use.
# CI publishes it to ghcr.io; publishing from a public repository is temporarily allowed (see .github/workflows/ci.yml).
#
#   ACCEL=cpu    (default) plain onnxruntime, runs anywhere
#   ACCEL=intel  onnxruntime-openvino + the Intel GPU compute runtime: models run on an Intel iGPU passed in with
#                --device /dev/dri (see the app-intel service in docker-compose.yml). The NPU's user-space driver is not
#                packaged for Debian, so in a container the NPU is not used.
ARG PYTHON_IMAGE=python:3.11-slim

# ---- build stage: compilers and pip live only here ----
FROM ${PYTHON_IMAGE} AS build
ARG ACCEL=cpu
RUN apt-get update && apt-get install -y --no-install-recommends build-essential g++ && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt requirements-intel.txt requirements.lock ./
# 1. onnxruntime and onnxruntime-openvino ship the same module: keep exactly one.
# 2. rtmlib and insightface pull in opencv-python and opencv-contrib-python next to the headless build: three copies of
#    the same cv2 module (~250 MB). Keep only the headless one (no GUI in a container).
# 3. Tests are not part of the image.
# requirements.lock pins every package to the version CI tested (pip constraints: it limits versions, it adds nothing).
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt -c requirements.lock \
    && if [ "$ACCEL" = intel ]; then pip uninstall -y onnxruntime && pip install --force-reinstall -r requirements-intel.txt -c requirements.lock; fi \
    && CV=$(pip show opencv-python-headless | sed -n 's/^Version: //p') \
    && pip uninstall -y opencv-python opencv-contrib-python opencv-python-headless \
    && pip install --no-deps "opencv-python-headless==$CV" \
    && pip uninstall -y pytest iniconfig pluggy \
    && find /opt/venv -name '__pycache__' -prune -exec rm -rf {} + \
    && python -c "import cv2, onnxruntime, insightface, rtmlib; print('cv2', cv2.__version__, onnxruntime.get_available_providers())"

# ---- Intel GPU runtime, ACCEL=intel only (Debian 13 does not package it; see scripts/fetch_intel_gpu_runtime.py) ----
FROM ${PYTHON_IMAGE} AS gpu-debs
ARG ACCEL=cpu
COPY scripts/fetch_intel_gpu_runtime.py /fetch.py
RUN mkdir /debs && if [ "$ACCEL" = intel ]; then python /fetch.py /debs; fi

# ---- runtime stage ----
FROM ${PYTHON_IMAGE}
ARG ACCEL=cpu
COPY --from=gpu-debs /debs /tmp/debs
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 \
    && if [ "$ACCEL" = intel ]; then apt-get install -y --no-install-recommends ocl-icd-libopencl1 libze1 /tmp/debs/*.deb; fi \
    && rm -rf /var/lib/apt/lists/* /tmp/debs \
    && useradd --uid 10001 --create-home app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app

# big and rarely changing first, code last: a code change rebuilds only the last small layers
COPY models models
# the demo data goes to a read-only seed folder; scripts/docker_seed.py copies it into the data volume on first start
COPY data /opt/seed/data
COPY configs configs
COPY scripts scripts
COPY static static
COPY app app

# model downloads (face and pose) and the compiled-model cache go to the app user's home, which is a volume
RUN mkdir -p /app/data /home/app/.insightface /home/app/.cache && chown -R app /app/data /home/app && chmod +x scripts/docker_entrypoint.sh
USER 10001
ENV PATH=/opt/venv/bin:$PATH HOME=/home/app PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2 HS_DEVICE=auto \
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
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8765/api/health',timeout=4)"
ENTRYPOINT ["scripts/docker_entrypoint.sh"]
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8765"]
