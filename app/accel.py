"""Where the neural networks run: NVIDIA (CUDA), Intel GPU / NPU (OpenVINO) or the CPU.

Every model is created through `session_kwargs(device, role)` / `make_session(path, role)`, so one place decides the device.

Roles and what runs in them:
    face      face detector (SCRFD) + face embedder (ArcFace)          app/engine.py
    objects   COCO object detector (YOLOX-s), people and bags          app/analytics/objects.py
    pose_det  person detector of the pose model (YOLOX-tiny)           app/analytics/pose.py
    pose      body keypoints (RTMPose-s)                               app/analytics/pose.py

Choosing a device (environment variables):
    HS_DEVICE=auto        default: the fastest device found, per role (order below)
    HS_DEVICE=cpu         force the CPU everywhere
    HS_DEVICE=cuda|gpu|npu|openvino-cpu   prefer that device everywhere (falls back if it is missing)
    HS_DEVICE_FACE=npu    per-role override (also HS_DEVICE_OBJECTS, HS_DEVICE_POSE_DET, HS_DEVICE_POSE)
    HS_ORT_THREADS=N      CPU threads per model (default: a third of the logical CPUs, at least 2)

"gpu" and "npu" are the Intel iGPU and NPU through onnxruntime's OpenVINO provider (`pip install onnxruntime-openvino`
instead of `onnxruntime`; the iGPU also needs the Intel compute runtime, e.g. `pacman -S intel-compute-runtime` or
`apt install intel-opencl-icd`). Compiled models are cached in ~/.cache/hackstage/openvino, so only the first start
compiles them.

The auto order (AUTO_ORDER below) was measured with scripts/bench_devices.py; rerun it on other hardware.
"""
from __future__ import annotations

import functools
import logging
import os
from pathlib import Path

import app.cuda_setup  # noqa: F401  (registers the pip-installed CUDA DLLs on Windows; must precede onnxruntime)
import onnxruntime as ort

log = logging.getLogger("hackstage.accel")

ROLES = ("face", "objects", "pose_det", "pose")
# Measured on a Core Ultra 7 155U (ms per inference, CPU / Intel GPU / NPU), scripts/bench_devices.py:
#   face detector 65 / 16 / 10, face embedder 224 / 21 / 7, object detector 142 / 16 / 17,
#   pose person detector 47 / 26 / 73, pose keypoints 21 / 8 / 3.
# The NPU wins for the face and keypoint models; the object detector ties, so it goes to the GPU and leaves the NPU to
# the face models; the pose person detector is slow on the NPU.
AUTO_ORDER = {
    "face": ("cuda", "npu", "gpu", "cpu"),
    "objects": ("cuda", "gpu", "npu", "cpu"),
    "pose_det": ("cuda", "gpu", "openvino-cpu", "cpu"),
    "pose": ("cuda", "npu", "gpu", "cpu"),
}
ALIASES = {"intel-gpu": "gpu", "igpu": "gpu", "intel-npu": "npu", "openvino": "gpu", "ov-cpu": "openvino-cpu"}
CACHE_DIR = Path(os.environ.get("HS_OV_CACHE", Path.home() / ".cache" / "hackstage" / "openvino"))

_chosen: dict[str, str] = {}   # role -> device actually used (for /api/health and the startup log)


@functools.lru_cache(maxsize=1)
def available() -> list[str]:
    """Devices this machine can use, best first (asked once: /api/health reports it on every call)."""
    provs = ort.get_available_providers()
    out = []
    if "CUDAExecutionProvider" in provs:
        out.append("cuda")
    if "OpenVINOExecutionProvider" in provs:
        try:
            from onnxruntime.capi import _pybind_state as C
            ov = [d.split(".")[0] for d in C.get_available_openvino_device_ids()]
        except Exception:   # older builds have no device query: assume the CPU plugin only
            ov = ["CPU"]
        out += [d for d, name in (("npu", "NPU"), ("gpu", "GPU"), ("openvino-cpu", "CPU")) if name in ov]
    out.append("cpu")
    return out


def candidates(role: str) -> list[str]:
    """Devices to try for a role, in order. An explicit request comes first, then the auto order as fallback."""
    avail = available()
    want = os.environ.get(f"HS_DEVICE_{role.upper()}") or os.environ.get("HS_DEVICE") or "auto"
    want = ALIASES.get(want.lower(), want.lower())
    if want == "cpu":
        return ["cpu"]
    order = list(AUTO_ORDER[role])
    if want != "auto":
        if want not in avail:
            log.warning("HS_DEVICE %s is not available here (found: %s); choosing automatically", want, ", ".join(avail))
        order = [want] + [d for d in order if d != want]
    return [d for d in order if d in avail] or ["cpu"]


def _threads() -> int:
    # a third of the logical CPUs per model: on a 14-thread laptop, 4 threads used ~25% less CPU than 7 for a ~5% slower
    # face check, because several models and cameras run at the same time
    return int(os.environ.get("HS_ORT_THREADS", max(2, (os.cpu_count() or 4) // 3)))


def _cpu_options() -> ort.SessionOptions:
    so = ort.SessionOptions()
    # Several models and cameras share the CPU: unlimited pools per model (onnxruntime's default) fight each other, and
    # their spin-waiting burns whole cores while idle.
    so.intra_op_num_threads = _threads()
    so.inter_op_num_threads = 1
    so.add_session_config_entry("session.intra_op.allow_spinning", "0")
    so.add_session_config_entry("session.inter_op.allow_spinning", "0")
    return so


def _providers(device: str, role: str | None = None) -> list:
    if device == "cuda":
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]
    if device in ("npu", "gpu", "openvino-cpu"):
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        opts = {"device_type": {"npu": "NPU", "gpu": "GPU", "openvino-cpu": "CPU"}[device], "cache_dir": str(CACHE_DIR)}
        if device == "gpu" and role == "face":
            # the iGPU defaults to FP16, which moved face-match scores by up to 0.012; the NPU kept them within 0.0002
            opts["precision"] = "FP32"
        if device == "openvino-cpu":
            opts["num_of_threads"] = str(_threads())
        return [("OpenVINOExecutionProvider", opts), "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


def session_kwargs(device: str, role: str | None = None) -> dict:
    """Keyword arguments for onnxruntime.InferenceSession (also accepted by insightface's FaceAnalysis)."""
    return {"providers": _providers(device, role), "sess_options": _cpu_options()}


def make_session(path: str | Path, role: str) -> ort.InferenceSession:
    """Create a session on the best device for this role, falling back down the list if a device refuses the model."""
    last: Exception | None = None
    for dev in candidates(role):
        try:
            sess = ort.InferenceSession(str(path), **session_kwargs(dev, role))
            note(role, dev)
            return sess
        except Exception as e:   # e.g. an operator the NPU cannot compile: try the next device
            log.warning("%s: %s failed on %s (%s), trying the next device", role, Path(path).name, dev, str(e).splitlines()[0])
            last = e
    raise RuntimeError(f"no device could load {path}") from last


def note(role: str, device: str) -> None:
    _chosen[role] = device
    log.info("%s models run on %s", role, device)
    print(f"[accel] {role} models run on {device}", flush=True)


def summary() -> dict:
    return {"available": available(), "roles": dict(_chosen)}
