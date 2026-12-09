"""Keeps paid proxy data (Vinted + Depop) under a monthly budget.

Sources call add() with the bytes each proxied request moved. The engine flushes the
tally to snagd.db once per cycle and asks level() how hard to throttle:

  0  normal
  1  on course for >80% of budget   -> Depop half as often
  2  on course to exceed budget     -> Depop a quarter as often, Vinted every other cycle
  3  budget used up                 -> no Vinted/Depop until next month (eBay carries on)

On whenever SCRAPE_PROXY is set; PROXY_BUDGET_GB defaults to 15 (0 = no budget).

settle() adds hysteresis: once throttled, the level only steps back down when the projection
is comfortably (10%) under the line that triggered it, so slowing Depop down doesn't
immediately "fix" the projection and speed it back up again.
"""
from __future__ import annotations

import calendar
import os
import threading
from datetime import datetime

_lock = threading.Lock()
_pending = 0
HEADER_OVERHEAD = 800          # request + response headers, TLS: proxies bill the whole transfer


def budget_gb() -> float:
    return float(os.environ.get("PROXY_BUDGET_GB") or 15)


def enabled() -> bool:
    return bool(os.environ.get("SCRAPE_PROXY")) and budget_gb() > 0


def add(nbytes: int) -> None:
    global _pending
    if os.environ.get("SCRAPE_PROXY"):
        with _lock:
            _pending += int(nbytes) + HEADER_OVERHEAD


def _month(now: datetime) -> str:
    return now.strftime("%Y-%m")


def flush(conn, now: datetime | None = None) -> None:
    global _pending
    with _lock:
        n, _pending = _pending, 0
    if not n:
        return
    conn.execute("CREATE TABLE IF NOT EXISTS proxy_usage (month TEXT PRIMARY KEY, bytes INTEGER NOT NULL)")
    conn.execute("INSERT INTO proxy_usage VALUES (?, ?) ON CONFLICT(month) DO UPDATE SET bytes = bytes + excluded.bytes",
                 (_month(now or datetime.now()), n))
    conn.commit()


def status(conn, now: datetime | None = None) -> dict:
    now = now or datetime.now()
    conn.execute("CREATE TABLE IF NOT EXISTS proxy_usage (month TEXT PRIMARY KEY, bytes INTEGER NOT NULL)")
    row = conn.execute("SELECT bytes FROM proxy_usage WHERE month=?", (_month(now),)).fetchone()
    used = (row[0] if row else 0) / 1e9
    budget = budget_gb()
    days = calendar.monthrange(now.year, now.month)[1]
    elapsed = (now.day - 1 + (now.hour * 3600 + now.minute * 60) / 86400) / days
    projected = used / elapsed if elapsed >= 2 / days else None     # too noisy in the first 2 days
    level = 0
    if budget and enabled():
        if used >= budget:
            level = 3
        elif projected and projected > budget:
            level = 2
        elif projected and projected > 0.8 * budget:
            level = 1
    return {"used_gb": round(used, 2), "budget_gb": budget,
            "projected_gb": round(projected, 1) if projected else None, "level": level}


def settle(st: dict, prev: int) -> int:
    """Effective level given the raw status and the level we were running at."""
    raw = st["level"]
    if raw >= prev or prev == 3:          # going up, or a new month reset the tally
        return raw
    b, p = st["budget_gb"], st.get("projected_gb") or 0
    line = {1: 0.8 * b, 2: b}[prev]
    return raw if p < 0.9 * line else prev


MESSAGES = {
    0: "Proxy use is back within budget. Full speed on Vinted and Depop.",
    1: "On course for 80%+ of the proxy budget. Checking Depop less often.",
    2: "On course to go over the proxy budget. Depop and Vinted slowed down.",
    3: "Proxy budget used up for this month. Vinted and Depop paused until the 1st; eBay still running.",
}
