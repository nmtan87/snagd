"""Web-app accounts living in the same snagd.db as the bot's users and hunts.

A web account is mirrored into the engine's `users` table under a synthetic
chat_id far below any real Telegram id (WEB_CHAT_BASE - account_id). That lets the
poller treat web users and Telegram users identically: one hunts table, one
dedupe store, one poll cycle. The RoutingNotifier then sends alerts for those
synthetic ids as phone push instead of Telegram.
"""
from __future__ import annotations

import sqlite3
import threading

WEB_CHAT_BASE = -9_000_000_000_000_000   # Telegram ids never get near this

SCHEMA = """
CREATE TABLE IF NOT EXISTS web_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL COLLATE NOCASE,
    pw_hash TEXT NOT NULL,
    plan TEXT NOT NULL DEFAULT 'free',          -- free | founding
    stripe_customer TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS web_sessions (
    token TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS web_push_subs (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
    endpoint TEXT UNIQUE NOT NULL,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS web_alerts (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
    hunt_id INTEGER,
    hunt_name TEXT NOT NULL,
    uid TEXT NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    price REAL, currency TEXT, size TEXT, brand TEXT,
    url TEXT NOT NULL, image TEXT, comp TEXT,
    ts REAL NOT NULL,
    UNIQUE (account_id, hunt_id, uid)
);
CREATE INDEX IF NOT EXISTS idx_web_alerts ON web_alerts(account_id, ts DESC);
-- A hunt is "primed" once its first full search has run. Until then, matches are
-- listings that were already live: they go to the feed quietly, without a push.
CREATE TABLE IF NOT EXISTS web_reset_tokens (
    token_hash TEXT PRIMARY KEY,               -- sha256 of the emailed token; the token itself is never stored
    account_id INTEGER NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
    expires REAL NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS web_hunt_primed (hunt_id INTEGER PRIMARY KEY, ts REAL NOT NULL);
-- Per-site priming: a site's first *successful* search for a hunt is quiet too, so a site
-- coming back after an outage (or being switched on) doesn't push everything already listed.
CREATE TABLE IF NOT EXISTS web_source_primed (hunt_id INTEGER NOT NULL, source TEXT NOT NULL, ts REAL NOT NULL,
                                              PRIMARY KEY (hunt_id, source));
"""


def chat_id_for(account_id: int) -> int:
    return WEB_CHAT_BASE - int(account_id)


def account_for(chat_id) -> int | None:
    try:
        c = int(chat_id)
    except (TypeError, ValueError):
        return None
    return WEB_CHAT_BASE - c if c < WEB_CHAT_BASE else None


def is_web_chat(chat_id) -> bool:
    return account_for(chat_id) is not None


_local = threading.local()


def connect(path: str) -> sqlite3.Connection:
    """Thread-local autocommit connection (the API serves requests on a threadpool)."""
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = {}
    c = conns.get(path)
    if c is None:
        from .db import HuntDB
        HuntDB(path).close()                       # make sure the engine's tables exist
        c = sqlite3.connect(path, timeout=30, check_same_thread=False, isolation_level=None)
        c.row_factory = sqlite3.Row
        if path != ":memory:":
            c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.executescript(SCHEMA)
        acols = [r[1] for r in c.execute("PRAGMA table_info(web_accounts)")]
        if "last_seen" not in acols:
            c.execute("ALTER TABLE web_accounts ADD COLUMN last_seen REAL")
            c.execute("ALTER TABLE web_accounts ADD COLUMN idle_paused_at REAL")
        # web hunts made before expiry existed: give them a fresh 30 days rather than forever
        import os as _os, time as _t
        c.execute("UPDATE hunts SET expires_at=? WHERE expires_at IS NULL AND chat_id < ?",
                  (_t.time() + int(_os.environ.get("HUNT_DAYS", "14")) * 86400, WEB_CHAT_BASE))
        if "country" not in acols:
            c.execute("ALTER TABLE web_accounts ADD COLUMN country TEXT NOT NULL DEFAULT 'GB'")
        if "initial" not in [r[1] for r in c.execute("PRAGMA table_info(web_alerts)")]:
            c.execute("ALTER TABLE web_alerts ADD COLUMN initial INTEGER NOT NULL DEFAULT 0")
            # hunts that already alerted before this change count as primed
            c.execute("INSERT OR IGNORE INTO web_hunt_primed SELECT DISTINCT hunt_id, MIN(ts) FROM web_alerts "
                      "WHERE hunt_id IS NOT NULL GROUP BY hunt_id")
        alcols = [r[1] for r in c.execute("PRAGMA table_info(web_alerts)")]
        if "clicks" not in alcols:                  # Dec 2026: count taps on alerts (owner tracker)
            c.execute("ALTER TABLE web_alerts ADD COLUMN clicks INTEGER NOT NULL DEFAULT 0")
            c.execute("ALTER TABLE web_alerts ADD COLUMN first_click REAL")
        if not c.execute("SELECT 1 FROM web_source_primed LIMIT 1").fetchone():
            # one-off: sites that have already produced alerts for a hunt count as primed
            c.execute("INSERT OR IGNORE INTO web_source_primed SELECT DISTINCT hunt_id, source, MIN(ts) "
                      "FROM web_alerts WHERE hunt_id IS NOT NULL GROUP BY hunt_id, source")
        conns[path] = c
    return c


def forget_connections() -> None:
    _local.conns = {}
