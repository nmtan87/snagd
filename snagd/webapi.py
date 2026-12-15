"""Snagd web app API: sign-up, hunts, alerts feed, push, Stripe.

It writes straight into the engine's snagd.db (users + hunts tables), so the
existing poller (run.py --loop) runs web users' hunts with the full matcher:
synonyms, Depop, colour flags, market/comp lines. Alerts reach web users as
phone push via snagd.webpush.RoutingNotifier.

    uvicorn snagd.webapi:app --port 8000
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import web_accounts as wa
from .config import load_dotenv
from .countries import COUNTRIES, info as country_info
from .models import Hunt
from .webpush import send_push

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(str(ROOT / ".env"))

WEB = ROOT / "web"
SESSION_DAYS = 60
SITES = ("ebay", "vinted", "depop")
SEED_EXCLUDE = ["kids", "baby", "boys", "girls", "dupe", "inspired", "replica"]


def env(k, d=""):
    return os.environ.get(k) or d


def db_path() -> str:
    return env("SNAGD_DB", str(ROOT / "snagd.db"))


def conn():
    return wa.connect(db_path())


def hunt_days() -> int:
    return int(env("HUNT_DAYS", "14"))


def plan_limit(plan: str) -> int:
    return int(env("PAID_HUNTS", "10")) if plan == "founding" else int(env("FREE_HUNTS", "5"))


app = FastAPI(title="Snagd", docs_url=None, redoc_url=None)


# ---------------- auth ----------------

def hash_pw(pw: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${salt.hex()}${hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()}"


def check_pw(pw: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
        return hmac.compare_digest(got, h)
    except Exception:
        return False


_attempts: dict = defaultdict(deque)


def throttle(request: Request, limit: int = 10, window: int = 600) -> None:
    q, now = _attempts[request.client.host if request.client else "?"], time.time()
    while q and q[0] < now - window:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
    q.append(now)


def start_session(resp: Response, account_id: int) -> None:
    token = secrets.token_urlsafe(32)
    conn().execute("INSERT INTO web_sessions VALUES (?,?,?)", (token, account_id, time.time() + SESSION_DAYS * 86400))
    resp.set_cookie("snagd", token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax",
                    secure=env("PUBLIC_URL").startswith("https://"), path="/")


def current(request: Request) -> dict:
    token = request.cookies.get("snagd")
    r = token and conn().execute("""SELECT a.* FROM web_sessions s JOIN web_accounts a ON a.id=s.account_id
                                    WHERE s.token=? AND s.expires>?""", (token, time.time())).fetchone()
    if not r:
        raise HTTPException(401, "Log in first.")
    u = dict(r)
    u["chat_id"] = wa.chat_id_for(u["id"])
    if not u.get("last_seen") or u["last_seen"] < time.time() - 3600:
        conn().execute("UPDATE web_accounts SET last_seen=?, idle_paused_at=NULL WHERE id=?", (time.time(), u["id"]))
    return u


# ---------------- schemas ----------------

class Creds(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=8, max_length=200)
    country: str | None = None

    @field_validator("email")
    @classmethod
    def _e(cls, v):
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("Enter a valid email.")
        return v


def _clean(v):
    out = []
    for w in v:
        w = str(w).strip()[:40]
        if w and w.lower() not in (x.lower() for x in out):
            out.append(w)
    return out[:12]


class HuntIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    query: str = Field(min_length=2, max_length=100)
    must: list[str] = []
    exclude: list[str] = []
    sizes: list[str] = []
    colors: list[str] = []
    max_price: float = Field(gt=0, le=10000)
    min_price: float | None = Field(default=None, ge=0, le=10000)
    sites: list[str] = list(SITES)
    active: bool = True

    @field_validator("min_price")
    @classmethod
    def _mn(cls, v, info):
        mx = info.data.get("max_price")
        if v is not None and mx is not None and v >= mx:
            raise ValueError("Min price must be below max price.")
        return v or None

    @field_validator("must", "exclude", "sizes", "colors")
    @classmethod
    def _w(cls, v):
        return _clean(v)

    @field_validator("sites")
    @classmethod
    def _s(cls, v):
        v = [s.lower() for s in v if s.lower() in SITES]
        if not v:
            raise ValueError("Pick at least one site.")
        return [s for s in SITES if s in v]

    def to_hunt(self, country: str = "GB") -> Hunt:
        query, sizes, colors = tidy_query(self.query, self.sizes, self.colors)
        return Hunt.from_dict({
            "name": self.name.strip(), "query": query, "require_all": [m for m in self.must
                                                                       if m.lower() not in {x.lower() for x in sizes + colors}],
            "exclude": sorted(set(x.lower() for x in self.exclude) | set(SEED_EXCLUDE)),
            "sizes": with_aliases(sizes), "colors": colors, "max_price": self.max_price,
            "min_price": self.min_price, "sources": self.sites, "country": country,
        })


SIZE_WORDS = {"xxs", "xs", "s", "m", "l", "xl", "xxl", "small", "medium", "large"}
COLOUR_WORDS = {"black", "navy", "blue", "green", "olive", "khaki", "brown", "tan", "beige", "cream", "white",
                "grey", "gray", "red", "burgundy", "orange", "yellow", "pink", "purple"}


SIZE_ALIASES = {"XS": ["Extra Small"], "S": ["Small"], "M": ["Medium"], "L": ["Large"],
                "XL": ["Extra Large"], "XXL": ["2XL"]}


def with_aliases(sizes: list) -> list:
    """The matcher treats short sizes strictly (so 'M' never matches inside a word),
    which means 'Medium' wouldn't count as M. Store both, as the YAML hunts did."""
    out = []
    for s in sizes:
        for v in [s] + SIZE_ALIASES.get(s.upper(), []):
            if v.lower() not in [x.lower() for x in out]:
                out.append(v)
    return out


def tidy_query(query: str, sizes: list, colors: list):
    """'Patagonia Gillet M Navy' -> query 'Patagonia Gillet', sizes +M, colours +navy.
    Sites search the query literally, so size/colour words in it hide most listings."""
    keep, sizes, colors = [], list(sizes), list(colors)
    for w in query.split():
        lw = w.lower()
        if lw in SIZE_WORDS and len(query.split()) > 1:
            if lw.upper() not in [x.upper() for x in sizes]:
                sizes.append(w.upper() if len(lw) <= 3 else w.title())
        elif lw in COLOUR_WORDS and len(query.split()) > 1:
            if lw not in [x.lower() for x in colors]:
                colors.append(lw)
        else:
            keep.append(w)
    return " ".join(keep) or query.strip(), sizes, colors


def hunt_out(row) -> dict:
    d = json.loads(row["config"])
    return {"id": row["id"], "name": d["name"], "query": d["query"], "must": d.get("require_all", []),
            "exclude": [x for x in d.get("exclude", []) if x not in SEED_EXCLUDE],
            "sizes": [x for x in d.get("sizes", []) if x not in sum(SIZE_ALIASES.values(), [])],
            "colors": d.get("colors", []), "max_price": d.get("max_price"),
            "min_price": d.get("min_price"), "sites": d.get("sources", []), "active": bool(row["active"]),
            "expires_at": row["expires_at"], "found_at": row["found_at"],
            "state": ("found" if row["found_at"] and not row["active"] else
                      "expired" if row["expires_at"] and row["expires_at"] < time.time() else
                      "on" if row["active"] else "paused")}


# ---------------- account ----------------

@app.post("/api/signup")
def signup(body: Creds, request: Request, response: Response):
    throttle(request)
    c = conn()
    try:
        country = (body.country or "GB").upper()
        cur = c.execute("INSERT INTO web_accounts (email, pw_hash, created_at, country) VALUES (?,?,?,?)",
                        (body.email, hash_pw(body.password), time.time(), country if country in COUNTRIES else "GB"))
    except Exception:
        raise HTTPException(409, "That email already has an account. Log in instead.")
    acct = cur.lastrowid
    c.execute("INSERT OR IGNORE INTO users (chat_id, username, created_at, active) VALUES (?,?,?,1)",
              (wa.chat_id_for(acct), body.email, time.time()))
    start_session(response, acct)
    return {"ok": True}


@app.post("/api/login")
def login(body: Creds, request: Request, response: Response):
    throttle(request)
    r = conn().execute("SELECT * FROM web_accounts WHERE email=?", (body.email,)).fetchone()
    if not r or not check_pw(body.password, r["pw_hash"]):
        raise HTTPException(401, "Wrong email or password.")
    start_session(response, r["id"])
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    if t := request.cookies.get("snagd"):
        conn().execute("DELETE FROM web_sessions WHERE token=?", (t,))
    response.delete_cookie("snagd", path="/")
    return {"ok": True}


@app.get("/api/me")
def me(u: dict = Depends(current)):
    c = conn()
    n = c.execute("SELECT COUNT(*) FROM hunts WHERE chat_id=? AND active=1", (u["chat_id"],)).fetchone()[0]
    dev = c.execute("SELECT COUNT(*) FROM web_push_subs WHERE account_id=?", (u["id"],)).fetchone()[0]
    link = env("STRIPE_PAYMENT_LINK")
    ci = country_info(u.get("country"))
    return {"email": u["email"], "plan": u["plan"], "country": ci["code"], "country_name": ci["name"],
            "currency": ci["currency"], "symbol": ci["symbol"],
            "country_sites": [s for s in SITES if (s != "ebay" or ci["ebay"]) and (s != "depop" or ci["depop"])],
            "countries": [{"code": k, "name": v[0]} for k, v in COUNTRIES.items()], "hunt_limit": plan_limit(u["plan"]), "active_hunts": n,
            "devices": dev, "vapid_public_key": env("VAPID_PUBLIC_KEY") or None, "sites": list(SITES),
            "hunt_days": hunt_days(),
            "checkout_url": (f"{link}?{urlencode({'client_reference_id': u['id'], 'prefilled_email': u['email']})}"
                             if link and u["plan"] != "founding" else None)}


class AccountIn(BaseModel):
    country: str


@app.put("/api/account")
def update_account(body: AccountIn, u: dict = Depends(current)):
    code = body.country.upper()
    if code not in COUNTRIES:
        raise HTTPException(422, "Pick a country from the list.")
    c = conn()
    c.execute("UPDATE web_accounts SET country=? WHERE id=?", (code, u["id"]))
    for r in c.execute("SELECT id, config FROM hunts WHERE chat_id=?", (u["chat_id"],)).fetchall():
        d = json.loads(r["config"])
        if d.get("country") != code:
            d["country"] = code
            c.execute("UPDATE hunts SET config=? WHERE id=?", (json.dumps(d), r["id"]))
            c.execute("DELETE FROM web_source_primed WHERE hunt_id=?", (r["id"],))  # new market: quiet first pass
    return {"ok": True}


# ---------------- password reset ----------------

RESET_MINUTES = 60


def send_email(to: str, subject: str, html: str, text: str) -> bool:
    """Resend (resend.com) if RESEND_API_KEY is set; otherwise write to reset_links_log.txt
    so you can test the flow locally before email is set up."""
    key = env("RESEND_API_KEY")
    if not key:
        with open(ROOT / "reset_links_log.txt", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%d/%m %H:%M')}  to={to}  {text}\n")
        return True
    import requests
    try:
        r = requests.post("https://api.resend.com/emails", timeout=15,
                          headers={"Authorization": f"Bearer {key}"},
                          json={"from": env("EMAIL_FROM", "Snagd <hello@snagd.uk>"), "to": [to],
                                "subject": subject, "html": html, "text": text})
        return r.ok
    except Exception:
        return False


class ForgotIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=8, max_length=200)


@app.post("/api/password/forgot")
def forgot(body: ForgotIn, request: Request):
    throttle(request, limit=5)
    r = conn().execute("SELECT id, email FROM web_accounts WHERE email=?", (body.email.strip().lower(),)).fetchone()
    if r:
        token = secrets.token_urlsafe(32)
        conn().execute("INSERT INTO web_reset_tokens VALUES (?,?,?,0)",
                       (hashlib.sha256(token.encode()).hexdigest(), r["id"], time.time() + RESET_MINUTES * 60))
        link = f"{env('PUBLIC_URL', 'http://localhost:8000').rstrip('/')}/#/reset/{token}"
        send_email(r["email"], "Reset your Snagd password",
                   f'<p>Someone asked to reset the password for your Snagd account.</p>'
                   f'<p><a href="{link}">Choose a new password</a> (link works for {RESET_MINUTES} minutes).</p>'
                   f'<p>If that wasn\'t you, ignore this email. Your password hasn\'t changed.</p>',
                   f"Reset your Snagd password: {link} (works for {RESET_MINUTES} minutes). "
                   f"If that wasn't you, ignore this email.")
    # same answer either way, so the form can't be used to discover who has an account
    return {"ok": True}


@app.post("/api/password/reset")
def reset(body: ResetIn, request: Request, response: Response):
    throttle(request)
    c = conn()
    h = hashlib.sha256(body.token.encode()).hexdigest()
    r = c.execute("SELECT * FROM web_reset_tokens WHERE token_hash=?", (h,)).fetchone()
    if not r or r["used"] or r["expires"] < time.time():
        raise HTTPException(400, "That reset link has expired or was already used. Ask for a new one.")
    c.execute("UPDATE web_reset_tokens SET used=1 WHERE token_hash=?", (h,))
    c.execute("UPDATE web_accounts SET pw_hash=? WHERE id=?", (hash_pw(body.password), r["account_id"]))
    c.execute("DELETE FROM web_sessions WHERE account_id=?", (r["account_id"],))   # sign out everywhere else
    start_session(response, r["account_id"])
    return {"ok": True}


class DeleteIn(BaseModel):
    password: str


@app.post("/api/account/delete")
def delete_account(body: DeleteIn, request: Request, response: Response, u: dict = Depends(current)):
    """Erase everything about this user (UK GDPR right to erasure). Password-confirmed."""
    throttle(request)
    if not check_pw(body.password, u["pw_hash"]):
        raise HTTPException(401, "That password isn't right.")
    c = conn()
    hunt_ids = [r["id"] for r in c.execute("SELECT id FROM hunts WHERE chat_id=?", (u["chat_id"],)).fetchall()]
    for hid in hunt_ids:
        c.execute("DELETE FROM seen WHERE hunt=?", (str(hid),))
        c.execute("DELETE FROM web_source_primed WHERE hunt_id=?", (hid,))
        c.execute("DELETE FROM web_hunt_primed WHERE hunt_id=?", (hid,))
    c.execute("DELETE FROM hunts WHERE chat_id=?", (u["chat_id"],))
    c.execute("DELETE FROM users WHERE chat_id=?", (u["chat_id"],))
    for t in ("web_alerts", "web_push_subs", "web_sessions", "web_reset_tokens"):
        try:
            c.execute(f"DELETE FROM {t} WHERE account_id=?", (u["id"],))
        except Exception:
            pass                                    # table may not exist yet
    c.execute("DELETE FROM web_accounts WHERE id=?", (u["id"],))
    response.delete_cookie("snagd", path="/")
    return {"ok": True, "stripe_customer": bool(u.get("stripe_customer"))}


# ---------------- hunts ----------------

def _own(hid: int, u: dict):
    r = conn().execute("SELECT * FROM hunts WHERE id=? AND chat_id=?", (hid, u["chat_id"])).fetchone()
    if not r:
        raise HTTPException(404, "Hunt not found.")
    return r


def _check_limit(u: dict, exclude_id=None):
    n = conn().execute("SELECT COUNT(*) FROM hunts WHERE chat_id=? AND active=1 AND id IS NOT ? "
                       "AND (expires_at IS NULL OR expires_at > ?)",
                       (u["chat_id"], exclude_id, time.time())).fetchone()[0]
    lim = plan_limit(u["plan"])
    if n >= lim:
        raise HTTPException(402, f"Free accounts run {lim} hunts at a time. Founding members run "
                                 f"{plan_limit('founding')}." if u["plan"] != "founding"
                            else f"You're at the {lim}-hunt limit.")


@app.get("/api/hunts")
def list_hunts(u: dict = Depends(current)):
    c = conn()
    rows = c.execute("SELECT * FROM hunts WHERE chat_id=? ORDER BY created_at DESC, id DESC", (u["chat_id"],)).fetchall()
    counts = dict(c.execute("SELECT hunt_id, COUNT(*) FROM web_alerts WHERE account_id=? GROUP BY hunt_id",
                            (u["id"],)).fetchall())
    return [{**hunt_out(r), "alerts": counts.get(r["id"], 0)} for r in rows]


@app.post("/api/hunts")
def create_hunt(h: HuntIn, u: dict = Depends(current)):
    if h.active:
        _check_limit(u)
    hunt = h.to_hunt(u["country"])
    cur = conn().execute("INSERT INTO hunts (chat_id, name, config, active, created_at, expires_at) VALUES (?,?,?,?,?,?)",
                         (u["chat_id"], hunt.name, json.dumps(hunt.to_dict()), int(h.active), time.time(),
                          time.time() + hunt_days() * 86400))
    return hunt_out(_own(cur.lastrowid, u))


@app.put("/api/hunts/{hid}")
def update_hunt(hid: int, h: HuntIn, u: dict = Depends(current)):
    old = _own(hid, u)
    expired = bool(old["expires_at"] and old["expires_at"] < time.time())
    restarting = h.active and (not old["active"] or expired)
    if restarting:
        _check_limit(u, exclude_id=hid)
    hunt = h.to_hunt(u["country"])
    before = json.loads(old["config"])
    if any(before.get(k) != v for k, v in hunt.to_dict().items() if k != "name") or (h.active and not old["active"]):
        conn().execute("DELETE FROM web_source_primed WHERE hunt_id=?", (hid,))  # new criteria: quiet first pass again
    conn().execute("UPDATE hunts SET name=?, config=?, active=? WHERE id=? AND chat_id=?",
                   (hunt.name, json.dumps(hunt.to_dict()), int(h.active), hid, u["chat_id"]))
    if restarting:
        conn().execute("UPDATE hunts SET expires_at=?, reminded=0, found_at=NULL WHERE id=?",
                       (time.time() + hunt_days() * 86400, hid))
    return hunt_out(_own(hid, u))


@app.post("/api/hunts/{hid}/extend")
def extend_hunt(hid: int, u: dict = Depends(current)):
    """Another HUNT_DAYS (also used by the 'Still hunting?' push)."""
    old = _own(hid, u)
    if not old["active"] or (old["expires_at"] and old["expires_at"] < time.time()):
        _check_limit(u, exclude_id=hid)
    conn().execute("UPDATE hunts SET active=1, expires_at=?, reminded=0, found_at=NULL WHERE id=?",
                   (time.time() + hunt_days() * 86400, hid))
    return hunt_out(_own(hid, u))


@app.post("/api/hunts/{hid}/found")
def found_hunt(hid: int, u: dict = Depends(current)):
    """'Got it': the user snagged the piece, so stop searching for it."""
    _own(hid, u)
    conn().execute("UPDATE hunts SET active=0, found_at=? WHERE id=?", (time.time(), hid))
    return hunt_out(_own(hid, u))


@app.delete("/api/hunts/{hid}")
def delete_hunt(hid: int, u: dict = Depends(current)):
    _own(hid, u)
    conn().execute("DELETE FROM hunts WHERE id=? AND chat_id=?", (hid, u["chat_id"]))
    return {"ok": True}


# ---------------- alerts + push ----------------

@app.get("/api/alerts")
def alerts(limit: int = 50, u: dict = Depends(current)):
    rows = conn().execute("""SELECT id, hunt_id, hunt_name, source AS site, title, price, size, brand, url, image,
                             comp, ts, initial, currency FROM web_alerts WHERE account_id=? ORDER BY ts DESC LIMIT ?""",
                          (u["id"], max(1, min(limit, 200)))).fetchall()
    return [dict(r) for r in rows]


class PushSub(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: dict[str, str]


@app.post("/api/push/subscribe")
def subscribe(sub: PushSub, u: dict = Depends(current)):
    if not {"p256dh", "auth"} <= sub.keys.keys():
        raise HTTPException(400, "Bad subscription.")
    conn().execute("""INSERT INTO web_push_subs (account_id, endpoint, p256dh, auth, created_at) VALUES (?,?,?,?,?)
                      ON CONFLICT(endpoint) DO UPDATE SET account_id=excluded.account_id,
                      p256dh=excluded.p256dh, auth=excluded.auth""",
                   (u["id"], sub.endpoint, sub.keys["p256dh"], sub.keys["auth"], time.time()))
    return {"ok": True}


@app.post("/api/push/test")
def push_test(u: dict = Depends(current)):
    return {"sent": send_push(db_path(), u["id"], {"title": "🎯 Snagd is watching",
            "body": "This is what an alert looks like. Tap to open.", "url": "/#/alerts", "tag": "test"})}


# ---------------- Stripe ----------------

def verify_stripe(payload: bytes, header: str, secret: str, tolerance: int = 300) -> bool:
    try:
        t = int(dict(p.split("=", 1) for p in header.split(",") if "=" in p)["t"])
        sigs = [p.split("=", 1)[1] for p in header.split(",") if p.startswith("v1=")]
    except Exception:
        return False
    if abs(time.time() - t) > tolerance:
        return False
    exp = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(exp, s) for s in sigs)


def enforce_limit(account_id: int) -> None:
    """After a downgrade, keep the oldest N hunts running and pause the rest."""
    r = conn().execute("SELECT plan FROM web_accounts WHERE id=?", (account_id,)).fetchone()
    if not r:
        return
    ids = [x[0] for x in conn().execute("SELECT id FROM hunts WHERE chat_id=? AND active=1 ORDER BY created_at, id",
                                        (wa.chat_id_for(account_id),)).fetchall()]
    for hid in ids[plan_limit(r["plan"]):]:
        conn().execute("UPDATE hunts SET active=0 WHERE id=?", (hid,))


@app.post("/api/stripe/webhook")
async def stripe_webhook(request: Request):
    payload, secret = await request.body(), env("STRIPE_WEBHOOK_SECRET")
    if not secret or not verify_stripe(payload, request.headers.get("stripe-signature", ""), secret):
        raise HTTPException(400, "Bad signature.")
    ev = json.loads(payload)
    obj = ev.get("data", {}).get("object", {})
    c = conn()
    if ev.get("type") == "checkout.session.completed" and str(obj.get("client_reference_id", "")).isdigit():
        c.execute("UPDATE web_accounts SET plan='founding', stripe_customer=? WHERE id=?",
                  (obj.get("customer"), int(obj["client_reference_id"])))
    elif ev.get("type") == "customer.subscription.deleted":
        for r in c.execute("SELECT id FROM web_accounts WHERE stripe_customer=?", (obj.get("customer"),)).fetchall():
            c.execute("UPDATE web_accounts SET plan='free' WHERE id=?", (r["id"],))
            enforce_limit(r["id"])
    return {"received": True}


# ---------------- status (for the owner / Claude) ----------------

_EMAIL = __import__("re").compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


@app.get("/api/status")
def status(key: str = ""):
    """Health at a glance. Guarded by STATUS_KEY (a long random string in .env); counts only,
    no personal data; emails in log lines are masked."""
    want = env("STATUS_KEY")
    if not want or not hmac.compare_digest(key, want):
        raise HTTPException(404, "Not found.")
    import subprocess
    from datetime import datetime
    from . import watchdog
    c = conn()
    now = time.time()
    logf = ROOT / "poller_log.txt"
    text = logf.read_text(encoding="utf-8", errors="replace")[-300_000:] if logf.exists() else ""
    poller = watchdog.parse_poller_log(text, datetime.now())
    tail = [_EMAIL.sub("<email>", l) for l in text.splitlines()[-40:]]
    try:
        commit = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%h %cd %s", "--date=iso"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        commit = ""
    wd = {}
    try:
        wd = json.loads((ROOT / "watchdog_state.json").read_text())
    except Exception:
        pass
    q = lambda sql, *a: c.execute(sql, a).fetchone()[0]
    return {
        "time": datetime.now().isoformat(timespec="seconds"), "version": commit,
        "poller": {"last_cycle_seconds_ago": poller["last_cycle"],
                   "sites_last_30min": {k: {"ok": poller["oks"][k], "failed": poller["fails"][k]} for k in poller["oks"]}},
        "watchdog": {"open_problems": wd.get("open", {}), "last_backup": wd.get("last_backup")},
        "proxy_budget": __import__("snagd.proxy_budget", fromlist=["x"]).status(c),
        "counts": {"accounts": q("SELECT COUNT(*) FROM web_accounts"),
                   "accounts_with_alerts_on": q("SELECT COUNT(DISTINCT account_id) FROM web_push_subs"),
                   "active_hunts": q("SELECT COUNT(*) FROM hunts WHERE active=1"),
                   "alerts_24h": q("SELECT COUNT(*) FROM web_alerts WHERE ts>? AND initial=0", now - 86400),
                   "signups_7d": q("SELECT COUNT(*) FROM web_accounts WHERE created_at>?", now - 7 * 86400)},
        "poller_log_tail": tail,
    }


# ---------------- click tracking + owner tracker ----------------

@app.get("/go/{aid}")
def go(aid: int):
    """Alert links (push + feed) come through here: count the tap, then on to the listing.
    Redirects only to the URL stored for that alert, so it can't be used as an open redirect."""
    c = conn()
    r = c.execute("SELECT url FROM web_alerts WHERE id=?", (aid,)).fetchone()
    if not r or not str(r["url"]).startswith(("https://", "http://")):
        return RedirectResponse("/#/alerts", status_code=302)
    c.execute("UPDATE web_alerts SET clicks=clicks+1, first_click=COALESCE(first_click, ?) WHERE id=?",
              (time.time(), aid))
    return RedirectResponse(r["url"], status_code=302)


def tracker_data(c) -> dict:
    """Everything the owner tracker shows: one entry per account, newest first."""
    owner = env("OWNER_EMAIL").lower()
    accts = []
    for a in c.execute("SELECT * FROM web_accounts ORDER BY created_at DESC").fetchall():
        a = dict(a)
        hunts = []
        for h in c.execute("SELECT config, active, created_at FROM hunts WHERE chat_id=? ORDER BY created_at",
                           (wa.chat_id_for(a["id"]),)).fetchall():
            d = json.loads(h["config"])
            hunts.append({"name": d.get("name", ""), "query": d.get("query", ""), "sizes": d.get("sizes", []),
                          "colors": d.get("colors", []), "max_price": d.get("max_price"),
                          "sites": d.get("sources", []), "active": bool(h["active"])})
        st = c.execute("""SELECT COUNT(*) n, SUM(clicks>0) opened, MAX(ts) last FROM web_alerts
                          WHERE account_id=? AND initial=0""", (a["id"],)).fetchone()
        accts.append({
            "email": a["email"], "owner": a["email"].lower() == owner, "country": a.get("country") or "GB",
            "plan": a["plan"], "signed_up": a["created_at"], "last_seen": a.get("last_seen"),
            "alerts_on": bool(c.execute("SELECT 1 FROM web_push_subs WHERE account_id=?", (a["id"],)).fetchone()),
            "hunts": hunts, "alerts": st["n"] or 0, "opened": st["opened"] or 0, "last_alert": st["last"]})
    recent = [dict(r) for r in c.execute(
        """SELECT w.ts, a.email, w.hunt_name, w.source, w.title, w.price, w.currency, w.url, w.clicks
           FROM web_alerts w JOIN web_accounts a ON a.id=w.account_id
           WHERE w.initial=0 ORDER BY w.ts DESC LIMIT 40""").fetchall()]
    return {"accounts": accts, "recent": recent}


@app.get("/api/tracker")
def tracker(key: str = ""):
    """Owner-only page: who signed up, what they're hunting, which alerts they opened.
    Guarded by STATUS_KEY like /api/status."""
    want = env("STATUS_KEY")
    if not want or not hmac.compare_digest(key, want):
        raise HTTPException(404, "Not found.")
    import html
    from datetime import datetime
    d = tracker_data(conn())
    e = lambda x: html.escape(str(x if x is not None else ""))
    when = lambda t: datetime.fromtimestamp(t).strftime("%d %b %H:%M") if t else "—"
    users = [a for a in d["accounts"] if not a["owner"]]
    tot_alerts = sum(a["alerts"] for a in users); tot_open = sum(a["opened"] for a in users)
    rows = []
    for a in d["accounts"]:
        hunts = "".join(
            f"<li>{'' if h['active'] else '<s>'}<b>{e(h['name'])}</b> <span class=m>"
            f"{e(', '.join(h['sizes']) or 'any size')} · {e(', '.join(h['colors']) or 'any colour')} · "
            f"max {e(h['max_price']) if h['max_price'] else '—'} · {e('/'.join(h['sites']))}</span>"
            f"{'' if h['active'] else '</s> (paused)'}</li>" for h in a["hunts"]) or "<li class=m>No hunts yet</li>"
        rate = f"{round(100 * a['opened'] / a['alerts'])}%" if a["alerts"] else "—"
        rows.append(f"""<div class=card><div class=top><b>{e(a['email'])}</b>{' <span class=tag>you</span>' if a['owner'] else ''}
          <span class=m>{e(a['country'])} · {e(a['plan'])}</span></div>
          <div class=m>Signed up {when(a['signed_up'])} · last seen {when(a['last_seen'])} ·
          alerts {'<b class=ok>on</b>' if a['alerts_on'] else '<b class=bad>off</b>'}</div>
          <ul>{hunts}</ul>
          <div>Alerts sent <b>{a['alerts']}</b> · opened <b>{a['opened']}</b> ({rate}) · last alert {when(a['last_alert'])}</div></div>""")
    rec = "".join(
        f"<tr><td>{when(r['ts'])}</td><td>{e(r['email'].split('@')[0])}</td><td>{e(r['hunt_name'])}</td>"
        f"<td>{e(r['source'])}</td><td><a href='{e(r['url'])}' target=_blank rel=noopener>{e(r['title'][:60])}</a></td>"
        f"<td>{e(r['price'])}</td><td>{'✅' if r['clicks'] else ''}</td></tr>" for r in d["recent"])
    page = f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=robots content=noindex><title>Snagd tracker</title><style>
body{{font:14px system-ui,sans-serif;background:#fbfaf7;color:#1a1a1a;margin:0;padding:16px;max-width:900px}}
h1{{color:#1f2d4a;margin:0 0 4px}}.m{{color:#5b5e63;font-size:13px}}.card{{background:#fff;border:1px solid #e6e3dc;
border-radius:12px;padding:12px;margin:10px 0}}.top{{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}}
ul{{margin:6px 0;padding-left:18px}}.tag{{background:#f4f1ea;border-radius:6px;padding:1px 6px;font-size:12px}}
.ok{{color:#1a7f37}}.bad{{color:#b42318}}table{{border-collapse:collapse;width:100%;font-size:13px}}
td{{border-top:1px solid #e6e3dc;padding:6px 4px;vertical-align:top}}.kpi{{display:flex;gap:16px;flex-wrap:wrap;margin:8px 0}}
.kpi div{{background:#fff;border:1px solid #e6e3dc;border-radius:10px;padding:8px 12px}}.kpi b{{font-size:20px;display:block}}</style>
<h1>Snagd tracker</h1><div class=m>{datetime.now():%d %b %Y %H:%M} · excludes your own account in the totals</div>
<div class=kpi><div><b>{len(users)}</b>sign-ups</div><div><b>{sum(a['alerts_on'] for a in users)}</b>alerts on</div>
<div><b>{sum(len(a['hunts']) for a in users)}</b>hunts</div><div><b>{tot_alerts}</b>alerts sent</div>
<div><b>{tot_open}</b>opened{f' ({round(100 * tot_open / tot_alerts)}%)' if tot_alerts else ''}</div></div>
{''.join(rows)}<h2>Latest alerts</h2><table>{rec or '<tr><td class=m>None yet</td></tr>'}</table>"""
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


# ---------------- front end ----------------

@app.get("/sw.js")
def sw():
    return FileResponse(WEB / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/")
def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


@app.exception_handler(Exception)
async def _unhandled(request, exc):
    import logging, traceback
    logging.getLogger("snagd.web").error("%s %s failed:\n%s", request.method, request.url.path, traceback.format_exc())
    return JSONResponse({"error": "Server error. It's been logged."}, status_code=500)


@app.exception_handler(HTTPException)
async def _err(_, exc):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def _val(_, exc):
    e = exc.errors()
    return JSONResponse({"error": (e[0].get("msg", "") if e else "Check the form.").replace("Value error, ", "")},
                        status_code=422)


# FillScout (fuel prices) lives under /fuel; its poller only runs once Fuel Finder keys are in .env
from .fuel import api as fuel_api, data as fuel_data  # noqa: E402
app.include_router(fuel_api.router)
from .fuel import mcp as fuel_mcp  # noqa: E402
app.include_router(fuel_mcp.router)


@app.middleware("http")
async def _fuel_own_domain(request: Request, call_next):
    """On the fuel app's own domain (FUEL_HOSTS in .env, e.g. 'fillscout.co.uk,www.fillscout.co.uk'),
    serve the fuel app at the root and keep Snagd's pages out of sight."""
    hosts = {h.strip().lower() for h in (env("FUEL_HOSTS") or "fillscout.co.uk,www.fillscout.co.uk").split(",") if h.strip()}
    host = (request.headers.get("host") or "").split(":")[0].lower()
    if hosts and host in hosts and not request.url.path.startswith("/fuel"):
        request.scope["path"] = "/fuel" + (request.url.path if request.url.path != "/" else "/")
    return await call_next(request)


# The FillScout phone apps load their pages locally and call the API from these origins.
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
app.add_middleware(CORSMiddleware, allow_origins=["capacitor://localhost", "https://localhost", "http://localhost"],
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type"], max_age=86400)


@app.on_event("startup")
def _fuel_poller():
    fuel_data.start_poller()


if WEB.exists():
    app.mount("/", StaticFiles(directory=WEB), name="web")
