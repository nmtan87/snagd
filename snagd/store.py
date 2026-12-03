"""SQLite-backed 'seen' store so each match is only alerted once."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path


class SeenStore:
    def __init__(self, path: str = "snagd.db"):
        self.path = path
        first = not Path(path).exists() or path == ":memory:"
        self.conn = sqlite3.connect(path)
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS seen (
                uid        TEXT NOT NULL,
                hunt       TEXT NOT NULL,
                source     TEXT,
                title      TEXT,
                first_seen REAL,
                PRIMARY KEY (uid, hunt)
            )
            """
        )
        self.conn.commit()
        self._created = first

    def is_new(self, uid: str, hunt_name: str) -> bool:
        """True if this (listing, hunt) pair has not been recorded yet."""
        cur = self.conn.execute(
            "SELECT 1 FROM seen WHERE uid = ? AND hunt = ? LIMIT 1",
            (uid, hunt_name),
        )
        return cur.fetchone() is None

    def mark(self, uid: str, hunt_name: str, source: str = "", title: str = "") -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO seen (uid, hunt, source, title, first_seen) "
            "VALUES (?, ?, ?, ?, ?)",
            (uid, hunt_name, source, title, time.time()),
        )
        self.conn.commit()

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM seen").fetchone()[0]

    def close(self) -> None:
        self.conn.close()
