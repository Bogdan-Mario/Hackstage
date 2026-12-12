"""Time every model the app uses on every device this machine offers (CPU, CUDA, Intel GPU / NPU via OpenVINO).

usage: python scripts/bench_devices.py [device ...]      e.g.  python scripts/bench_devices.py npu gpu cpu

Use it to choose app/accel.py's AUTO_ORDER on new hardware, or to set HS_DEVICE_<ROLE> per model role.
The models must have been downloaded once (start the app, or run a fall / bag script).
Numbers are milliseconds per inference, batch 1, after warm-up; "load" includes compiling for the device.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import accel   # noqa: E402

import onnxruntime as ort   # noqa: E402

ort.set_default_logger_severity(3)
HOME = Path.home()
MODELS = {   # name: (role, path, input shape used by the app)
    "face detector (SCRFD @480)": ("face", HOME / ".insightface/models/buffalo_l/det_10g.onnx", (1, 3, 480, 480)),
    "face embedder (ArcFace r50)": ("face", HOME / ".insightface/models/buffalo_l/w600k_r50.onnx", (1, 3, 112, 112)),
    "object detector (YOLOX-s @640)": ("objects", Path(__file__).resolve().parents[1] / "models/yolox_s_coco.onnx", (1, 3, 640, 640)),
    "pose person detector (YOLOX-tiny)": ("pose_det", next(iter((HOME / ".cache/rtmlib/hub/checkpoints").glob("yolox_tiny*.onnx")), Path("missing")), (1, 3, 416, 416)),
    "pose keypoints (RTMPose-s)": ("pose", next(iter((HOME / ".cache/rtmlib/hub/checkpoints").glob("rtmpose-s*.onnx")), Path("missing")), (1, 3, 256, 192)),
}


def main() -> None:
    devices = sys.argv[1:] or accel.available()
    print("devices:", ", ".join(devices), "| CPU threads per model:", accel._threads(), "\n")
    print(f"{'model':36s}" + "".join(f"{d:>16s}" for d in devices))
    for name, (role, path, shape) in MODELS.items():
        if not path.exists():
            print(f"{name:36s}  (not downloaded: {path})")
            continue
        row = f"{name:36s}"
        for dev in devices:
            try:
                t = time.time()
                sess = ort.InferenceSession(str(path), **accel.session_kwargs(dev, role))
                load = time.time() - t
                inp = sess.get_inputs()[0]
                x = np.random.rand(*[s if isinstance(s, int) else shape[i] for i, s in enumerate(inp.shape)]).astype(np.float32)
                for _ in range(3):
                    sess.run(None, {inp.name: x})
                n, t = 0, time.time()
                while time.time() - t < 2 and n < 50:
                    sess.run(None, {inp.name: x})
                    n += 1
                row += f"{1000 * (time.time() - t) / n:9.0f} ms ({load:3.1f}s)"[-16:].rjust(16)
            except Exception as e:   # a device that cannot run this model
                row += f"{'failed':>16s}"
                print(f"  {name} on {dev}: {str(e).splitlines()[0][:100]}", file=sys.stderr)
        print(row, flush=True)
    print("\nThe face detector runs at a fixed 480x480 in the app (see app/engine.py), as measured here.")
    if os.environ.get("HS_DEVICE"):
        print("note: HS_DEVICE is set; this script measures the devices given on the command line regardless")


if __name__ == "__main__":
    main()
