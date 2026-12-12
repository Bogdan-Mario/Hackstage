"""Make pip-installed NVIDIA CUDA/cuDNN DLLs visible to onnxruntime-gpu on Windows.

Import this BEFORE onnxruntime. Safe no-op on machines without the nvidia wheels.
"""
import os
import sys
from pathlib import Path


def register() -> None:
    if sys.platform != "win32":
        return
    for base in map(Path, sys.path):
        nv = base / "nvidia"
        if not nv.is_dir():
            continue
        for bindir in list(nv.glob("*/bin")) + list(nv.glob("*/bin/x86_64")):
            os.add_dll_directory(str(bindir))
            os.environ["PATH"] = str(bindir) + os.pathsep + os.environ.get("PATH", "")
        return


register()
