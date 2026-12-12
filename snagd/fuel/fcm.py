"""Push to the PumpRadar phone apps through Firebase Cloud Messaging (HTTP v1).

Phone apps can't use Web Push, so they register an FCM token instead (Firebase forwards to
Apple's APNs for iPhones). Set FCM_SERVICE_ACCOUNT to the path of the Firebase service
account JSON on the server. No extra Python packages: the OAuth JWT is signed with
`cryptography`, which pywebpush already installs.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time

log = logging.getLogger("snagd.fuel.fcm")
_tok: dict = {}


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _account() -> dict | None:
    p = os.environ.get("FCM_SERVICE_ACCOUNT")
    if not p or not os.path.exists(p):
        return None
    with open(p) as f:
        return json.load(f)


def _access_token(sa: dict, http) -> str:
    if _tok.get("exp", 0) > time.time() + 120:
        return _tok["v"]
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    now = int(time.time())
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps({"iss": sa["client_email"], "scope": "https://www.googleapis.com/auth/firebase.messaging",
                            "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600}).encode())
    key = serialization.load_pem_private_key(sa["private_key"].encode(), password=None)
    sig = _b64(key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256()))
    r = http.post("https://oauth2.googleapis.com/token", timeout=10,
                  data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": f"{head}.{body}.{sig}"})
    r.raise_for_status()
    _tok.update(v=r.json()["access_token"], exp=now + 3500)
    return _tok["v"]


def send(token: str, payload: dict, http=None) -> int:
    """201 sent, 404 token dead (delete it), 0 skipped/failed."""
    sa = _account()
    if not sa:
        log.info("fcm skipped (no FCM_SERVICE_ACCOUNT): %s", payload.get("title"))
        return 0
    if http is None:
        import requests as http
    try:
        msg = {"message": {"token": token,
                           "notification": {"title": payload.get("title", "PumpRadar"), "body": payload.get("body", "")},
                           "data": {"url": str(payload.get("url", ""))},
                           "android": {"collapse_key": payload.get("tag", "pumpradar"), "ttl": "21600s"},
                           "apns": {"headers": {"apns-collapse-id": payload.get("tag", "pumpradar")[:64]}}}}
        r = http.post(f"https://fcm.googleapis.com/v1/projects/{sa['project_id']}/messages:send", json=msg, timeout=10,
                      headers={"Authorization": "Bearer " + _access_token(sa, http)})
        if r.status_code == 200:
            return 201
        if r.status_code == 404 or "UNREGISTERED" in r.text:
            return 404
        log.warning("fcm %s: %s", r.status_code, r.text[:200])
        return 0
    except Exception:
        log.exception("fcm send failed")
        return 0
