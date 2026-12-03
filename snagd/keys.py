"""Web Push (VAPID) keys.
    python -m snagd.keys            print a new pair
    python -m snagd.keys --write    fill VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY in .env if blank
"""
import base64
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def new_pair():
    k = ec.generate_private_key(ec.SECP256R1())
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    pub = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64(pub), b64(k.private_numbers().private_value.to_bytes(32, "big"))


def write(env=Path(".env")):
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    if any(l.startswith("VAPID_PRIVATE_KEY=") and l.split("=", 1)[1].strip() for l in lines):
        print("VAPID keys already set in .env"); return
    pub, priv = new_pair()
    vals = {"VAPID_PUBLIC_KEY": pub, "VAPID_PRIVATE_KEY": priv}
    out = [f"{l.split('=',1)[0]}={vals.pop(l.split('=',1)[0])}" if l.split("=", 1)[0] in vals else l for l in lines]
    out += [f"{k}={v}" for k, v in vals.items()]
    env.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("VAPID keys written to .env")


if __name__ == "__main__":
    if "--write" in sys.argv:
        write()
    else:
        print("VAPID_PUBLIC_KEY=%s\nVAPID_PRIVATE_KEY=%s" % new_pair())
