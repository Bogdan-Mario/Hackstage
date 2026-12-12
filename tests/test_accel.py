"""Device selection (app/accel.py) and the camera loop's lazy stream encoding (app/service.py). No models needed."""
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from app import accel


@pytest.fixture
def machine(monkeypatch):
    """Pretend the machine has the given devices, and clear any device settings from the environment."""
    for k in ["HS_DEVICE"] + [f"HS_DEVICE_{r.upper()}" for r in accel.ROLES]:
        monkeypatch.delenv(k, raising=False)

    def have(*devices):
        monkeypatch.setattr(accel, "available", lambda: [*devices, "cpu"])
    return have


def test_auto_puts_each_role_on_its_fastest_device(machine):
    machine("npu", "gpu", "openvino-cpu")
    assert accel.candidates("face")[0] == "npu"
    assert accel.candidates("objects")[0] == "gpu"      # ties with the NPU: keeps the NPU free for faces
    assert accel.candidates("pose_det")[0] == "gpu"     # slow on the NPU
    assert accel.candidates("pose")[0] == "npu"
    assert all(accel.candidates(r)[-1] == "cpu" for r in accel.ROLES)


def test_cuda_wins_when_present(machine):
    machine("cuda", "npu", "gpu")
    assert all(accel.candidates(r)[0] == "cuda" for r in accel.ROLES)


def test_cpu_only_machine(machine):
    machine()
    assert all(accel.candidates(r) == ["cpu"] for r in accel.ROLES)


def test_hs_device_cpu_forces_the_cpu(machine, monkeypatch):
    machine("npu", "gpu")
    monkeypatch.setenv("HS_DEVICE", "cpu")
    assert all(accel.candidates(r) == ["cpu"] for r in accel.ROLES)


def test_per_role_override_and_fallback(machine, monkeypatch):
    machine("npu", "gpu")
    monkeypatch.setenv("HS_DEVICE_FACE", "gpu")
    assert accel.candidates("face")[:2] == ["gpu", "npu"]
    monkeypatch.setenv("HS_DEVICE", "cuda")             # not on this machine: falls back to the auto order
    assert accel.candidates("pose")[0] == "npu"


def test_aliases(machine, monkeypatch):
    machine("npu", "gpu")
    monkeypatch.setenv("HS_DEVICE", "intel-gpu")
    assert accel.candidates("face")[0] == "gpu"


def test_session_options_limit_threads_and_spinning(monkeypatch):
    monkeypatch.setenv("HS_ORT_THREADS", "3")
    kw = accel.session_kwargs("cpu")
    assert kw["providers"] == ["CPUExecutionProvider"]
    assert kw["sess_options"].intra_op_num_threads == 3
    assert kw["sess_options"].get_session_config_entry("session.intra_op.allow_spinning") == "0"


def test_openvino_providers_carry_device_and_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(accel, "CACHE_DIR", tmp_path)
    name, opts = accel.session_kwargs("npu")["providers"][0]
    assert name == "OpenVINOExecutionProvider" and opts["device_type"] == "NPU" and opts["cache_dir"] == str(tmp_path)
    _, gpu_face = accel.session_kwargs("gpu", "face")["providers"][0]
    assert gpu_face["precision"] == "FP32"               # face scores stay identical to the CPU on the iGPU


# ---- camera loop: the stream is only encoded while someone watches, and the raw frame is never drawn on ----

@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "clip.avi"
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 25, (320, 240))
    for i in range(50):
        w.write(np.full((240, 320, 3), i * 4, np.uint8))
    w.release()
    return str(path)


def test_stream_is_encoded_only_while_watched(clip, monkeypatch):
    from app.config import CONFIG
    from app.matcher import Watchlist
    from app.service import CameraWorker
    monkeypatch.setenv("HS_FACE_CAMS", "some-other-camera")      # no face engine needed for this camera
    hub = SimpleNamespace(watchlist=Watchlist(CONFIG), on_alert=lambda a: None, config=CONFIG)
    cam = CameraWorker("t", clip, hub)
    cam.start()
    try:
        time.sleep(0.6)
        assert cam.raw_frame()[1] > 5            # frames are read and shared with the watchers
        assert cam._seq == 0                     # nobody watching: no JPEG work at all
        t = time.time()
        while time.time() - t < 0.8:
            seq, jpg = cam.latest()
            time.sleep(0.03)
        assert seq > 3 and jpg[:2] == b"\xff\xd8"
        frame, _ = cam.raw_frame()
        assert frame.shape == (240, 320, 3)
    finally:
        cam.stop_event.set()
        cam.join(2)
