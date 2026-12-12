"""Create the Web Push (VAPID) key pair once and keep it OUT of the project.

usage: python scripts/make_vapid.py [--print]

On Windows the keys are stored as user environment variables (HS_VAPID_PRIVATE_KEY, HS_VAPID_PUBLIC_KEY, HS_VAPID_SUBJECT),
so every new terminal and every demo start sees them and nothing secret lands in a file or in git. Existing keys are kept
(changing them would make every phone subscribe again). Elsewhere, or with --print, the export lines are printed for you to
put in your secret store / Kubernetes Secret. The private key is never printed on Windows.
"""
import base64
import os
import subprocess
import sys

from cryptography.hazmat.primitives import serialization as s
from py_vapid import Vapid


def new_pair() -> tuple[str, str]:
    v = Vapid()
    v.generate_keys()
    raw = v.private_key.private_numbers().private_value.to_bytes(32, "big")
    pub = v.public_key.public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    return b64(raw), b64(pub)


def set_user_env(name: str, value: str) -> None:
    env = {**os.environ, "HS_TMP_VALUE": value}
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"[Environment]::SetEnvironmentVariable('{name}', $env:HS_TMP_VALUE, 'User')"], env=env, check=True)


def main() -> None:
    show = "--print" in sys.argv
    if os.environ.get("HS_VAPID_PRIVATE_KEY") and os.environ.get("HS_VAPID_PUBLIC_KEY"):
        print("keys already set; public key:", os.environ["HS_VAPID_PUBLIC_KEY"])
        return
    priv, pub = new_pair()
    if sys.platform == "win32" and not show:
        set_user_env("HS_VAPID_PRIVATE_KEY", priv)
        set_user_env("HS_VAPID_PUBLIC_KEY", pub)
        set_user_env("HS_VAPID_SUBJECT", "mailto:security@example.org")
        print("stored as user environment variables. Open a NEW terminal for them to take effect. public key:", pub)
    else:
        print(f"export HS_VAPID_PRIVATE_KEY={priv}\nexport HS_VAPID_PUBLIC_KEY={pub}\nexport HS_VAPID_SUBJECT=mailto:security@example.org")


if __name__ == "__main__":
    main()
