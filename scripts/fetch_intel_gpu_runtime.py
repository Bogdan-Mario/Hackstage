"""Download Intel's GPU compute runtime (.deb) for the ACCEL=intel Docker image, checked against pinned SHA-256 digests.

usage: python scripts/fetch_intel_gpu_runtime.py DEST_DIR

Debian 13 (the python:3.11-slim base) does not package intel-opencl-icd / libze-intel-gpu1, so they come from Intel's
GitHub releases. To update: pick a release on https://github.com/intel/compute-runtime/releases, take the IGC version
it names, and copy the new file names and digests from
  gh api repos/intel/compute-runtime/releases/tags/<tag> --jq '.assets[] | "\\(.name) \\(.digest)"'
  gh api repos/intel/intel-graphics-compiler/releases/tags/<igc tag> --jq '.assets[] | "\\(.name) \\(.digest)"'
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

CR = "https://github.com/intel/compute-runtime/releases/download/26.44.40734.8/"
IGC = "https://github.com/intel/intel-graphics-compiler/releases/download/v2.43.9/"
FILES = {
    CR + "intel-opencl-icd_26.44.40734.8-0_amd64.deb": "9d54a23957cb695a9602d389e70d124b3734331a732e7e20074bb6894e221d22",
    CR + "libze-intel-gpu1_26.44.40734.8-0_amd64.deb": "9e0a335ffeee6d38974b275d074ef2a95c48ddddbd507af810418857278e8142",
    CR + "libigdgmm12_22.10.2_amd64.deb": "053fceadb84a1d2f9a30a0d1bc9b16424b3f1a90cc49900fcd80aadcf25c8a4d",
    IGC + "intel-igc-core-2_2.43.9+23453_amd64.deb": "552916f771d8ec69a04e88f7c5a760f29c9cb2302dbf721ebde2144eae94817f",
    IGC + "intel-igc-opencl-2_2.43.9+23453_amd64.deb": "aec09bf2e1f30f6bfb79597a42b3f7d9935c5835c5cfbf863f28ceff48fc88d6",
}


def main() -> None:
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    for url, want in FILES.items():
        path = dest / url.rsplit("/", 1)[1].replace("%2B", "+")
        urllib.request.urlretrieve(url, path)
        got = hashlib.sha256(path.read_bytes()).hexdigest()
        if got != want:
            raise SystemExit(f"checksum mismatch for {path.name}: {got}")
        print(f"ok {path.name} ({path.stat().st_size // 2**20} MB)", flush=True)


if __name__ == "__main__":
    main()
