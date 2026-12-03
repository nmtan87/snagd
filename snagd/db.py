"""SQLite-backed store for users and their hunts — the multi-user source of truth.

Replaces the single-user `config.yaml` list of hunts. The marketplace poller
(run.py) and the Telegram bot (bot.py) run as separate processes sharing this one
file, so it opens in WAL mode for concurrent read/write.

The per-hunt match config (query, sizes, price band, ...) is stored as one JSON
column via Hunt.to_dict()/from_dict(); id and chat_id are real columns because we
query and join on them. The legacy `seen` table (dedupe) still lives in store.py;
here the dedupe key is the globally-unique hunt id.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Optional

from .models import Hunt


class HuntDB:
    def __init__(self, path: str = "snagd.db"):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        # WAL lets the bot write while the poller reads, in separate processes.
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                chat_id     INTEGER PRIMARY KEY,
                username    TEXT,
                created_at  REAL,
                active      INTEGER NOT NULL DEFAULT 1,
                paused      INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS hunts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id     INTEGER NOT NULL REFERENCES users(chat_id),
                name        TEXT NOT NULL,
                config      TEXT NOT NULL,   -- JSON of Hunt.to_dict()
                active      INTEGER NOT NULL DEFAULT 1,
                created_at  REAL
            );
            CREATE INDEX IF NOT EXISTS idx_hunts_chat ON hunts(chat_id);

            CREATE TABLE IF NOT EXISTS bot_meta (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        # Auto-stop columns (added Dec 2026): expires_at NULL = never (Telegram/YAML hunts);
        # reminded = "still hunting?" push sent; found_at = user tapped "Got it".
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(hunts)")]
        for col, decl in (("expires_at", "REAL"), ("reminded", "INTEGER NOT NULL DEFAULT 0"), ("found_at", "REAL")):
            if col not in cols:
                self.conn.execute(f"ALTER TABLE hunts ADD COLUMN {col} {decl}")
        self.conn.commit()

    # ---- users --------------------------------------------------------------

    def upsert_user(self, chat_id: int, username: str = "") -> None:
        """Record a user on first contact; refresh their username on later ones.

        Re-activates a previously deactivated user without touching their paused
        flag or hunts.
        """
        self.conn.execute(
            """
            INSERT INTO users (chat_id, username, created_at, active)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(chat_id) DO UPDATE SET
                username = excluded.username,
                active = 1
            """,
            (int(chat_id), username or "", time.time()),
        )
        self.conn.commit()

    def get_user(self, chat_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM users WHERE chat_id = ?", (int(chat_id),)
        ).fetchone()

    def set_paused(self, chat_id: int, paused: bool) -> None:
        self.conn.execute(
            "UPDATE users SET paused = ? WHERE chat_id = ?",
            (1 if paused else 0, int(chat_id)),
        )
        self.conn.commit()

    def set_active(self, chat_id: int, active: bool) -> None:
        self.conn.execute(
            "UPDATE users SET active = ? WHERE chat_id = ?",
            (1 if active else 0, int(chat_id)),
        )
        self.conn.commit()

    # ---- hunts --------------------------------------------------------------

    def add_hunt(self, chat_id: int, hunt: Hunt) -> int:
        """Persist a hunt for a user, returning its new globally-unique id."""
        cur = self.conn.execute(
            "INSERT INTO hunts (chat_id, name, config, active, created_at) "
            "VALUES (?, ?, ?, 1, ?)",
            (int(chat_id), hunt.name, json.dumps(hunt.to_dict()), time.time()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_hunts(self, chat_id: int, include_inactive: bool = False) -> list[Hunt]:
        """All of one user's hunts (active only by default), each with id set."""
        sql = "SELECT * FROM hunts WHERE chat_id = ?"
        if not include_inactive:
            sql += " AND active = 1"
        sql += " ORDER BY id"
        rows = self.conn.execute(sql, (int(chat_id),)).fetchall()
        return [self._row_to_hunt(r) for r in rows]

    def delete_hunt(self, chat_id: int, hunt_id: int) -> bool:
        """Delete one of a user's hunts. Returns False if it wasn't theirs/found.

        Scoped by chat_id so a user can never delete someone else's hunt.
        """
        cur = self.conn.execute(
            "DELETE FROM hunts WHERE id = ? AND chat_id = ?",
            (int(hunt_id), int(chat_id)),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def all_active_hunts(self) -> list[Hunt]:
        """Every hunt the poller should run this cycle: active hunts belonging to
        active, non-paused users. Each Hunt has id and chat_id populated, so the
        engine knows where to route the alert and what to dedupe on.
        """
        rows = self.conn.execute(
            """
            SELECT h.* FROM hunts h
            JOIN users u ON u.chat_id = h.chat_id
            WHERE h.active = 1 AND u.active = 1 AND u.paused = 0
              AND (h.expires_at IS NULL OR h.expires_at > ?)
            ORDER BY h.chat_id, h.id
            """, (time.time(),)
        ).fetchall()
        return [self._row_to_hunt(r) for r in rows]

    def count_hunts(self, chat_id: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM hunts WHERE chat_id = ? AND active = 1",
            (int(chat_id),),
        ).fetchone()[0]

    @staticmethod
    def _row_to_hunt(r: sqlite3.Row) -> Hunt:
        d = json.loads(r["config"])
        d["id"] = r["id"]
        d["chat_id"] = r["chat_id"]
        return Hunt.from_dict(d)

    # ---- bot bookkeeping ----------------------------------------------------

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute(
            "SELECT value FROM bot_meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO bot_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
