"""Proprietary price-observation store — the compounding comp database.

Every time we observe a listing (in the probe now, the ingester later) we record a
row keyed by its uid. Re-seeing the same listing updates last_seen / last_price /
times_seen, so over time we accumulate, per item_key, the real distribution of what
things list (and eventually sell) for. THIS is the moat: data that compounds with
time and that competitors can't fork.

What this MVP captures: the asking-price distribution + each listing's lifespan
(first_seen..last_seen, times_seen). What it does NOT yet capture: the true SOLD
signal — knowing a listing sold (vs was delisted) and at what price needs per-item
status re-checks (Vinted exposes a sold status). `mark_stale()` only flags listings
we've stopped seeing as 'gone' (an approximation, NOT a confirmed sale). Capturing
real solds is the key follow-up that turns noisy asks into true value.
"""

from __future__ import annotations

import sqlite3
import statistics
import time
from typing import Optional


class ObservationStore:
    def __init__(self, path: str = "comps.db"):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS listings (
                uid         TEXT PRIMARY KEY,   -- 'vinted:12345'
                source      TEXT,
                brand       TEXT,
                item_key    TEXT,               -- normalised comp bucket, e.g. 'zimmermann:dress'
                title       TEXT,
                size        TEXT,
                currency    TEXT,
                first_price REAL,
                last_price  REAL,
                min_price   REAL,
                first_seen  REAL,
                last_seen   REAL,
                times_seen  INTEGER NOT NULL DEFAULT 1,
                status      TEXT NOT NULL DEFAULT 'active',  -- active | gone (gone != confirmed sold)
                url         TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_listings_item_key ON listings(item_key);
            CREATE INDEX IF NOT EXISTS idx_listings_last_seen ON listings(last_seen);
            """
        )
        self.conn.commit()

    def _upsert(self, o: dict, now: float) -> None:
        row = self.conn.execute(
            "SELECT min_price FROM listings WHERE uid = ?", (o["uid"],)
        ).fetchone()
        price = o.get("price")
        if row is None:
            self.conn.execute(
                "INSERT INTO listings (uid, source, brand, item_key, title, size, currency, "
                "first_price, last_price, min_price, first_seen, last_seen, times_seen, status, url) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,'active',?)",
                (o["uid"], o.get("source"), o.get("brand"), o.get("item_key"),
                 o.get("title"), o.get("size") or "", o.get("currency") or "",
                 price, price, price, now, now, o.get("url")),
            )
        else:
            prev_min = row["min_price"]
            new_min = prev_min
            if price is not None:
                new_min = price if prev_min is None else min(prev_min, price)
            self.conn.execute(
                "UPDATE listings SET last_price = ?, min_price = ?, last_seen = ?, "
                "times_seen = times_seen + 1, status = 'active', title = ?, size = ?, url = ? "
                "WHERE uid = ?",
                (price, new_min, now, o.get("title"), o.get("size") or "", o.get("url"), o["uid"]),
            )

    def record_many(self, observations: list[dict], now: Optional[float] = None) -> int:
        """Record/refresh a batch of observed listings. Each dict needs at least
        uid; ideally source/brand/item_key/title/size/price/currency/url."""
        now = time.time() if now is None else now
        for o in observations:
            self._upsert(o, now)
        self.conn.commit()
        return len(observations)

    def comp_range(self, item_key: str) -> Optional[dict]:
        """Accumulated asking-price distribution for a comp bucket."""
        prices = [r["last_price"] for r in self.conn.execute(
            "SELECT last_price FROM listings WHERE item_key = ? AND last_price IS NOT NULL",
            (item_key,),
        ).fetchall()]
        if not prices:
            return None
        prices.sort()
        return {"n": len(prices), "min": prices[0],
                "median": statistics.median(prices), "max": prices[-1]}

    def percentile_of(self, item_key: str, price: float) -> Optional[int]:
        """Where a given price sits within the bucket (0 = cheapest seen). The
        'where does your grail sit on the scale' signal, in embryo."""
        prices = [r["last_price"] for r in self.conn.execute(
            "SELECT last_price FROM listings WHERE item_key = ? AND last_price IS NOT NULL",
            (item_key,),
        ).fetchall()]
        if not prices or price is None:
            return None
        below = sum(1 for p in prices if p < price)
        return round(100 * below / len(prices))

    def mark_stale(self, older_than_days: float = 7.0, now: Optional[float] = None) -> int:
        """Flag active listings we haven't seen in a while as 'gone'. NOTE: gone is
        an approximation of sold — a listing can vanish from a feed without selling.
        Real sold capture needs per-item status re-checks (follow-up)."""
        now = time.time() if now is None else now
        cutoff = now - older_than_days * 86400
        cur = self.conn.execute(
            "UPDATE listings SET status = 'gone' WHERE status = 'active' AND last_seen < ?",
            (cutoff,),
        )
        self.conn.commit()
        return cur.rowcount

    def total(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]

    def close(self) -> None:
        self.conn.close()
