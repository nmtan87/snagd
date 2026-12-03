"""Keeps Snagd running when nobody's watching.

Every few minutes it checks:
  * poller   - a "Cycle done" line in poller_log.txt recently (start_poller.cmd already
               restarts it if it crashes; this catches it hanging or never starting)
  * web app  - http://localhost:8000 answers; if not, restarts it via start_web.cmd
  * tunnel   - https://app.snagd.uk answers; if not, restarts start_tunnel.cmd
  * sites    - Vinted / eBay / Depop failing on every search in the last 30 min (blocked?)
and pushes a short warning to the owner's phone (OWNER_EMAIL in .env), once per problem,
plus an "all clear" when it recovers. Once a night it backs up snagd.db.

    python -m snagd.watchdog          run forever (start_all.cmd does this)
    python -m snagd.watchdog once     one check, print the result
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("snagd.watchdog")

CHECK_EVERY = 300                 # seconds
POLLER_STALE = 20 * 60            # no finished cycle for this long = problem
SITE_WINDOW = 30 * 60             # look at the last 30 min of poller log for site failures
BACKUP_HOUR = 3                   # nightly backup at 03:xx
KEEP_BACKUPS = 14
STATE = ROOT / "watchdog_state.json"
SOURCES = ("vinted", "ebay", "depop")

_TS = re.compile(r"^(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d) ")


def _env(k, d=""):
    return os.environ.get(k) or d


# ---------------- checks (pure where possible, so they're testable) ----------------

def parse_poller_log(text: str, now: datetime) -> dict:
    """-> {'last_cycle': seconds_ago|None, 'fails': {src: n}, 'oks': {src: n}} over SITE_WINDOW."""
    last_cycle, fails, oks = None, {s: 0 for s in SOURCES}, {s: 0 for s in SOURCES}
    for line in text.splitlines():
        m = _TS.match(line)
        if not m:
            continue
        d, mo, h, mi, s = map(int, m.groups())
        try:
            ts = now.replace(month=mo, day=d, hour=h, minute=mi, second=s, microsecond=0)
        except ValueError:
            continue
        if ts > now:                                # log from last year, e.g. 31/12 read on 01/01
            ts = ts.replace(year=ts.year - 1)
        age = (now - ts).total_seconds()
        if "Cycle done" in line:
            last_cycle = age if last_cycle is None else min(last_cycle, age)
        if age > SITE_WINDOW:
            continue
        if "sites:" in line:                       # engine's per-cycle summary, e.g. vinted=4ok/0fail
            for src, ok, bad in re.findall(r"(\w+)=(\d+)ok/(\d+)fail", line):
                if src in oks:
                    oks[src] += int(ok); fails[src] += int(bad)
    return {"last_cycle": last_cycle, "fails": fails, "oks": oks}


def problems_from(poller: dict, web_ok: bool, tunnel_ok: bool) -> dict:
    """-> {problem_key: human message}. Empty dict = all healthy."""
    p = {}
    if poller["last_cycle"] is None or poller["last_cycle"] > POLLER_STALE:
        mins = "ever" if poller["last_cycle"] is None else f"{int(poller['last_cycle'] // 60)} min"
        p["poller"] = f"Poller hasn't finished a search in {mins}. Is the poller window open?"
    if not web_ok:
        p["web"] = "Web app isn't answering on this PC. Restarting it."
    if not tunnel_ok:
        p["tunnel"] = "app.snagd.uk isn't reachable from outside. Restarting the tunnel."
    for src, n in poller["fails"].items():
        if n >= 3 and poller["oks"].get(src, 0) == 0:
            p[f"site:{src}"] = f"{src.title()} has failed {n} searches in 30 min. Possibly blocked or changed."
    return p


def http_ok(url: str, timeout: int = 10) -> bool:
    import requests
    try:
        return requests.get(url, timeout=timeout).status_code < 500
    except Exception:
        return False


# ---------------- actions ----------------

def notify_owner(title: str, body: str) -> None:
    from . import web_accounts as wa
    from .webpush import send_push
    db = str(ROOT / "snagd.db")
    owner = _env("OWNER_EMAIL")
    sent = 0
    if owner:
        r = wa.connect(db).execute("SELECT id FROM web_accounts WHERE email=?", (owner.lower(),)).fetchone()
        if r:
            sent = send_push(db, r[0], {"title": title, "body": body, "url": "/#/alerts", "tag": "snagd-watchdog"})
    tok, chat = _env("TELEGRAM_BOT_TOKEN"), _env("TELEGRAM_CHAT_ID")
    if tok and chat:
        import requests
        try:
            requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                          json={"chat_id": chat, "text": f"{title}\n{body}"}, timeout=15)
            sent += 1
        except Exception:
            pass
    log.warning("ALERT %s: %s (delivered to %d)", title, body, sent)


def restart(script: str) -> None:
    """Open the .cmd in its own minimised window (Windows only)."""
    if os.name != "nt":                       # server: systemd units, restart allowed via sudoers
        svc = {"start_web.cmd": "snagd-web", "start_tunnel.cmd": "snagd-tunnel"}.get(script)
        if svc:
            subprocess.run(["sudo", "-n", "systemctl", "restart", svc], timeout=60)
        return
    subprocess.Popen(["cmd", "/c", "start", f"Snagd {script}", "/min", "cmd", "/c", str(ROOT / script)],
                     cwd=str(ROOT), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def backup(now: datetime) -> Path | None:
    """Consistent copy of snagd.db (safe while it's in use), keep the last 14 nights."""
    src = ROOT / "snagd.db"
    if not src.exists():
        return None
    out_dir = Path(_env("BACKUP_DIR", str(ROOT / "backups")))
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"snagd-{now:%Y-%m-%d}.db"
    with sqlite3.connect(src) as a, sqlite3.connect(dest) as b:
        a.backup(b)
    for old in sorted(out_dir.glob("snagd-*.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    extra = _env("BACKUP_COPY_DIR")               # e.g. a OneDrive folder, for an off-PC copy
    if extra and Path(extra).exists():
        import shutil
        shutil.copy2(dest, Path(extra) / dest.name)
    return dest


# ---------------- loop ----------------

def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {"open": {}, "last_backup": ""}


def save_state(s: dict) -> None:
    STATE.write_text(json.dumps(s, indent=1))


def check_once(state: dict, now: datetime | None = None, act: bool = True) -> dict:
    now = now or datetime.now()
    logf = ROOT / "poller_log.txt"
    text = logf.read_text(encoding="utf-8", errors="replace")[-400_000:] if logf.exists() else ""
    poller = parse_poller_log(text, now)
    web_ok = http_ok("http://localhost:8000/manifest.webmanifest")
    public = _env("PUBLIC_URL", "https://app.snagd.uk").rstrip("/")
    tunnel_ok = web_ok and (not public.startswith("https://") or http_ok(public + "/manifest.webmanifest"))
    probs = problems_from(poller, web_ok, tunnel_ok)
    if act:
        if "web" in probs:
            restart("start_web.cmd")
        elif "tunnel" in probs:
            restart("start_tunnel.cmd")
        for key, msg in probs.items():                      # new problem -> one alert
            if key not in state["open"]:
                notify_owner("⚠️ Snagd problem", msg)
                state["open"][key] = now.isoformat(timespec="minutes")
        for key in [k for k in state["open"] if k not in probs]:   # recovered -> all clear
            notify_owner("✅ Snagd recovered", f"{key.replace('site:', '').title()} is working again.")
            state["open"].pop(key)
        try:                                                 # hunt auto-stops (reminders, idle pause)
            from . import lifecycle
            r = lifecycle.run(str(ROOT / "snagd.db"))
            if any(r.values()):
                log.info("lifecycle: %s", r)
        except Exception:
            log.exception("lifecycle failed")
        if now.hour == BACKUP_HOUR and state.get("last_backup") != now.strftime("%Y-%m-%d"):
            dest = backup(now)
            state["last_backup"] = now.strftime("%Y-%m-%d")
            log.info("backup written: %s", dest)
    return {"poller": poller, "web_ok": web_ok, "tunnel_ok": tunnel_ok, "problems": probs}


def main() -> None:
    from .config import load_dotenv
    load_dotenv(str(ROOT / ".env"))
    from logging.handlers import RotatingFileHandler
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        datefmt="%d/%m %H:%M:%S",
                        handlers=[logging.StreamHandler(),
                                  RotatingFileHandler(ROOT / "watchdog_log.txt", maxBytes=1_000_000, backupCount=1,
                                                      encoding="utf-8")])
    if len(sys.argv) > 1 and sys.argv[1] == "once":
        r = check_once(load_state(), act=False)
        print(json.dumps(r, indent=1, default=str)); return
    if len(sys.argv) > 1 and sys.argv[1] == "test-alert":
        notify_owner("🧪 Snagd watchdog", "Test alert. If you can read this, warnings will reach you."); return
    log.info("watchdog up: checking every %ds", CHECK_EVERY)
    time.sleep(90)                                   # give the other windows time to start
    while True:
        state = load_state()
        try:
            r = check_once(state)
            log.info("ok" if not r["problems"] else f"problems: {list(r['problems'])}")
        except Exception:
            log.exception("check failed")
        save_state(state)
        time.sleep(CHECK_EVERY)


if __name__ == "__main__":
    main()
