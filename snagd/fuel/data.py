"""UK fuel prices from the government Fuel Finder scheme.

Every forecourt must report price changes within 30 minutes. The API is bulk-only
(no "near me" search), so we pull the whole country (~8,000 stations, ~17 batches of
500) into a small SQLite file and search it locally.

  POST /api/v1/oauth/generate_access_token   {client_id, client_secret} -> data.access_token (1h)
  GET  /api/v1/pfs?batch-number=N             station details + lat/long
  GET  /api/v1/pfs/fuel-prices?batch-number=N prices in pence per litre by fuel type
  The batch after the last returns 404. Limit ~30 requests/min, one at a time.

Keys come from the Fuel Finder developer portal (GOV.UK One Login) and go in .env as
FUEL_CLIENT_ID / FUEL_CLIENT_SECRET. Data is under the Open Government Licence.
"""
from __future__ import annotations

import json
import string
import logging
import math
import os
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger("snagd.fuel")

BASE = "https://www.fuel-finder.service.gov.uk/api/v1"
FUELS = {"E10": "Petrol", "E5": "Super petrol", "B7_STANDARD": "Diesel", "B7_PREMIUM": "Super diesel"}
PRICE_EVERY = 15 * 60          # prices refresh (retailers report within 30 min)
STATIONS_EVERY = 6 * 3600      # station list changes rarely
MI = 1.609344                  # km per mile
ROAD_FACTOR = 1.3              # roads are ~30% longer than a straight line

SCHEMA = """
CREATE TABLE IF NOT EXISTS stations (
    node_id TEXT PRIMARY KEY, name TEXT, brand TEXT, address TEXT, postcode TEXT,
    lat REAL, lng REAL, motorway INTEGER DEFAULT 0, supermarket INTEGER DEFAULT 0,
    closed INTEGER DEFAULT 0, updated REAL);
CREATE INDEX IF NOT EXISTS idx_st_lat ON stations(lat);
CREATE TABLE IF NOT EXISTS prices (
    node_id TEXT NOT NULL, fuel TEXT NOT NULL, price REAL NOT NULL, changed_at TEXT, seen REAL,
    PRIMARY KEY (node_id, fuel));
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY, node_id TEXT, fuel TEXT, old REAL, new REAL, ts REAL);
CREATE INDEX IF NOT EXISTS idx_changes ON changes(node_id, fuel, ts);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY, endpoint TEXT NOT NULL, p256dh TEXT NOT NULL, auth TEXT NOT NULL,
    node_id TEXT NOT NULL, fuel TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'any', created REAL,
    UNIQUE (endpoint, node_id, fuel));
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
-- Anonymous driver demand per forecourt per day: how often it was shown, tapped for
-- directions, or watched. Counts only: no user, device or location is stored.
CREATE TABLE IF NOT EXISTS signals (
    day TEXT NOT NULL, node_id TEXT NOT NULL, kind TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, node_id, kind));
-- Driver reports: a price that's wrong at the pump, or a forecourt missing from the data.
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY, node_id TEXT, name TEXT, fuel TEXT, price REAL, kind TEXT NOT NULL,
    note TEXT, lat REAL, lng REAL, ts REAL NOT NULL, status TEXT NOT NULL DEFAULT 'new');
CREATE TABLE IF NOT EXISTS fc_interest (
    id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT, forecourt TEXT, phone TEXT, note TEXT, ts REAL);
-- One row per pump, fuel and UK calendar day: the long-run price history (the API only
-- serves live prices, so nobody has this unless they keep it).
CREATE TABLE IF NOT EXISTS daily (
    day TEXT NOT NULL, node_id TEXT NOT NULL, fuel TEXT NOT NULL,
    open REAL, close REAL, low REAL, high REAL, changes INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, node_id, fuel));
CREATE INDEX IF NOT EXISTS idx_daily_node ON daily(node_id, fuel, day);
-- MOT reminders: one per device. Holds the due date and the car's make only, never the plate.
CREATE TABLE IF NOT EXISTS mot_reminders (
    endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL DEFAULT '', auth TEXT NOT NULL DEFAULT '',
    due TEXT NOT NULL, label TEXT, sent30 INTEGER NOT NULL DEFAULT 0, sent7 INTEGER NOT NULL DEFAULT 0, created REAL);
"""


_UPPER = {"BP", "JET", "EG", "MFG", "SGN", "MSA", "UK", "BWOC", "MRH", "DCI", "M1", "M4", "M6", "M25", "A1", "A3"}


def nice(text: str) -> str:
    """'BP WANDSWORTH' -> 'BP Wandsworth', "SAINSBURY'S" -> "Sainsbury's"."""
    out = []
    for w in (text or "").split():
        lw = w.lower()
        out.append(w.upper() if w.upper() in _UPPER else string.capwords(lw))
    return " ".join(out)


def uk_day(ts: float | None = None) -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(ts or time.time(), ZoneInfo("Europe/London")).strftime("%Y-%m-%d")


def db_path() -> str:
    return os.environ.get("FUEL_DB") or str(Path(__file__).resolve().parents[2] / "fuel.db")


_local = threading.local()


def conn(path: str | None = None) -> sqlite3.Connection:
    path = path or db_path()
    cache = getattr(_local, "c", None) or {}
    _local.c = cache
    c = cache.get(path)
    if c is None:
        c = sqlite3.connect(path, timeout=30, check_same_thread=False, isolation_level=None)
        c.row_factory = sqlite3.Row
        if path != ":memory:":
            c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        for col in ("amenities TEXT", "hours TEXT"):            # added Dec 2026
            try:
                c.execute(f"ALTER TABLE stations ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        cache[path] = c
    return c


def meta(c, k, v=None):
    if v is None:
        r = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else None
    c.execute("INSERT INTO meta (k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


# ---------------- Fuel Finder client ----------------

class Client:
    def __init__(self, client_id: str, client_secret: str, session=None):
        import requests
        self.id, self.secret = client_id, client_secret
        self.s = session or requests.Session()
        self.s.headers.update({"Accept": "application/json", "User-Agent": "Snagd-Fuel/1.0 (hello@snagd.uk)"})
        self.token, self.token_exp, self.last = None, 0.0, 0.0

    def _auth(self):
        if self.token and time.time() < self.token_exp - 60:
            return
        body = json.dumps({"client_id": self.id, "client_secret": self.secret})
        r = self.s.post(f"{BASE}/oauth/generate_access_token", data=body, timeout=30,
                        headers={"Content-Type": "application/json", "Content-Length": str(len(body))})
        r.raise_for_status()
        d = r.json()["data"]
        self.token, self.token_exp = d["access_token"], time.time() + int(d.get("expires_in", 3600))

    def _get(self, path: str, batch: int):
        self._auth()
        wait = 2.2 - (time.time() - self.last)          # stay under ~30 requests/minute
        if wait > 0:
            time.sleep(wait)
        for attempt in range(4):
            self.last = time.time()
            r = self.s.get(f"{BASE}/{path}", params={"batch-number": batch}, timeout=60,
                           headers={"Authorization": f"Bearer {self.token}"})
            if r.status_code == 404:
                return None                                  # past the last batch
            if r.status_code == 401 and attempt == 0:
                self.token = None; self._auth(); continue
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(5 * (attempt + 1)); continue
            r.raise_for_status()
            d = r.json()
            return d.get("data", d) if isinstance(d, dict) else d
        raise RuntimeError(f"Fuel Finder {path} batch {batch} kept failing")

    def all(self, path: str) -> list:
        out = []
        for b in range(1, 60):
            rows = self._get(path, b)
            if not rows:
                break
            out.extend(rows)
        return out


# ---------------- ingest ----------------

# Facilities as the government data names them (nested yes/no flags), mapped to short labels.
AMENITY_LABELS = [("toilet", "WC"), ("adblue", "AdBlue"), ("car_wash", "Car wash"), ("jet_wash", "Car wash"),
                  ("lpg", "LPG"), ("air", "Air"), ("water", "Water"), ("ev", "EV charging"), ("charg", "EV charging"),
                  ("shop", "Shop"), ("atm", "Cash machine"), ("cash_machine", "Cash machine"),
                  ("food", "Food"), ("coffee", "Coffee"), ("hot_drink", "Coffee"), ("hgv", "HGV")]
HDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _flags(obj, prefix=""):
    """Every truthy leaf of a nested amenities object, as key paths; also plain string lists."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _flags(v, f"{prefix}{k}.")
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, str):
                yield v.lower()
            else:
                yield from _flags(v, prefix)
    elif obj is True or (isinstance(obj, str) and obj.strip().upper() in ("TRUE", "YES", "Y", "1")):
        yield prefix.rstrip(".").lower()


def amenity_tags(raw) -> list:
    out = []
    for key in _flags(raw or {}):
        leaf = key.split(".")[-1]
        for needle, label in AMENITY_LABELS:
            if needle == "air" and not (leaf.startswith("air") or "_air" in leaf):
                continue
            if needle == "ev" and not (leaf == "ev" or leaf.startswith("ev_") or "_ev_" in leaf):
                continue
            if needle in leaf and label not in out:
                out.append(label)
                break
    order = [lbl for _, lbl in AMENITY_LABELS]
    return sorted(out, key=order.index)


def _hhmm(t):
    t = str(t or "")[:5]
    return t if len(t) == 5 and t[2] == ":" else None


def opening_hours(raw) -> dict | None:
    """{'monday': '24h' | ['06:00','22:00'] | None, ...} from the government opening_times block."""
    usual = (raw or {}).get("usual_days") if isinstance(raw, dict) else None
    if not isinstance(usual, dict):
        return None
    out = {}
    for d in HDAYS:
        v = usual.get(d) or {}
        if v.get("is_24_hours") in (True, "TRUE", "true", 1):
            out[d] = "24h"
            continue
        o, cl = _hhmm(v.get("open_time") or v.get("open")), _hhmm(v.get("close_time") or v.get("close"))
        out[d] = [o, cl] if o and cl and not (o == cl == "00:00") else None
    return out if any(out.values()) else None


def hours_now(hours: dict | None, now=None) -> dict:
    """Today's hours and whether it's open right now, in UK time."""
    if not hours:
        return {}
    import datetime as _dt
    from zoneinfo import ZoneInfo
    t = now or _dt.datetime.now(ZoneInfo("Europe/London"))
    if all(v == "24h" for v in hours.values()):
        return {"open24": True, "open_now": True, "today": "Open 24 hours"}
    today = hours.get(HDAYS[t.weekday()])
    if today is None:
        return {"open24": False, "open_now": None, "today": None}
    if today == "24h":
        return {"open24": False, "open_now": True, "today": "Open 24 hours today"}
    o, cl = today
    hm = t.strftime("%H:%M")
    is_open = (o <= hm < cl) if o < cl else (hm >= o or hm < cl)     # overnight hours
    return {"open24": False, "open_now": is_open, "today": f"{o}–{cl}"}


def store_stations(c, rows: list) -> int:
    now = time.time()
    n = 0
    for s in rows:
        loc = s.get("location") or {}
        try:
            lat, lng = float(loc.get("latitude")), float(loc.get("longitude"))
        except (TypeError, ValueError):
            continue
        if not (49 < lat < 61.5 and -8.8 < lng < 2.1):      # bad coordinates
            continue
        addr = ", ".join(string.capwords(x.strip().lower()) for x in (loc.get("address_line_1"), loc.get("address_line_2"),
                                                      loc.get("city")) if x and x.strip())
        closed = bool(s.get("temporary_closure") or s.get("permanent_closure"))
        tags, hrs = amenity_tags(s.get("amenities")), opening_hours(s.get("opening_times"))
        c.execute("""INSERT INTO stations (node_id,name,brand,address,postcode,lat,lng,motorway,supermarket,closed,updated,
                     amenities,hours)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(node_id) DO UPDATE SET name=excluded.name,
                     brand=excluded.brand, address=excluded.address, postcode=excluded.postcode, lat=excluded.lat,
                     lng=excluded.lng, motorway=excluded.motorway, supermarket=excluded.supermarket,
                     closed=excluded.closed, updated=excluded.updated, amenities=excluded.amenities, hours=excluded.hours""",
                  (s["node_id"], nice((s.get("trading_name") or "").strip()), (s.get("brand_name") or "").strip().upper(),
                   addr, (loc.get("postcode") or "").upper(), lat, lng, int(bool(s.get("is_motorway_service_station"))),
                   int(bool(s.get("is_supermarket_service_station"))), int(closed), now,
                   json.dumps(tags) if tags else None, json.dumps(hrs) if hrs else None))
        n += 1
    meta(c, "stations_at", now)
    return n


def store_prices(c, rows: list) -> list:
    """Upsert prices; returns the real changes [(node_id, fuel, old, new)]."""
    now, changes = time.time(), []
    day = uk_day(now)
    c.execute("BEGIN")
    try:
        for s in rows:
            for fp in s.get("fuel_prices") or []:
                fuel, price = fp.get("fuel_type"), fp.get("price")
                if fuel not in FUELS or price is None:
                    continue
                price = float(price)
                if price < 20:                                # some report £/litre
                    price *= 100
                if not 80 <= price <= 300:                    # typos, test values
                    continue
                old = c.execute("SELECT price FROM prices WHERE node_id=? AND fuel=?", (s["node_id"], fuel)).fetchone()
                c.execute("""INSERT INTO prices (node_id,fuel,price,changed_at,seen) VALUES (?,?,?,?,?)
                             ON CONFLICT(node_id,fuel) DO UPDATE SET price=excluded.price,
                             changed_at=excluded.changed_at, seen=excluded.seen""",
                          (s["node_id"], fuel, price, fp.get("price_change_effective_timestamp")
                           or fp.get("price_last_updated"), now))
                moved = bool(old and abs(old[0] - price) >= 0.05)
                if moved:
                    c.execute("INSERT INTO changes (node_id,fuel,old,new,ts) VALUES (?,?,?,?,?)",
                              (s["node_id"], fuel, old[0], price, now))
                    changes.append((s["node_id"], fuel, old[0], price))
                c.execute("""INSERT INTO daily (day,node_id,fuel,open,close,low,high,changes) VALUES (?,?,?,?,?,?,?,0)
                             ON CONFLICT(day,node_id,fuel) DO UPDATE SET close=excluded.close,
                             low=MIN(low, excluded.low), high=MAX(high, excluded.high),
                             changes=changes + ?""",
                          (day, s["node_id"], fuel, price, price, price, price, int(moved)))
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    meta(c, "prices_at", now)
    return changes


# ---------------- daily archive ----------------

CSV_COLS = ["day", "node_id", "name", "brand", "postcode", "lat", "lng", "supermarket", "motorway",
            "fuel", "open", "close", "low", "high", "changes"]


def write_daily_csv(c, day: str, out_dir: str | Path) -> Path:
    """Gzipped CSV of every pump's prices for one day, e.g. fuel_daily/2026-12-12.csv.gz.
    Small (a few hundred KB) and permanent: the database can be rebuilt from these."""
    import csv
    import gzip
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    dest = out / f"{day}.csv.gz"
    rows = c.execute("""SELECT d.day, d.node_id, s.name, s.brand, s.postcode, s.lat, s.lng, s.supermarket, s.motorway,
                               d.fuel, d.open, d.close, d.low, d.high, d.changes
                        FROM daily d LEFT JOIN stations s ON s.node_id=d.node_id WHERE d.day=?
                        ORDER BY s.postcode, d.node_id, d.fuel""", (day,)).fetchall()
    tmp = dest.with_suffix(".tmp")
    with gzip.open(tmp, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLS)
        w.writerows([tuple(r) for r in rows])
    tmp.replace(dest)
    return dest


def archive_dir() -> Path:
    return Path(os.environ.get("FUEL_ARCHIVE_DIR") or Path(db_path()).parent / "fuel_daily")


def archive_finished_days(c, today: str | None = None) -> list:
    """Write a CSV for every finished day that doesn't have one yet."""
    today = today or uk_day()
    done = []
    for (day,) in c.execute("SELECT DISTINCT day FROM daily WHERE day < ? ORDER BY day", (today,)).fetchall():
        if not (archive_dir() / f"{day}.csv.gz").exists():
            done.append(write_daily_csv(c, day, archive_dir()))
    return done


# ---------------- alerts ----------------

def _push(sub: dict, payload: dict) -> int:
    """Web Push to one device. Returns HTTP-ish status: 201 ok, 410 gone, 0 skipped/failed."""
    pub, priv = os.environ.get("VAPID_PUBLIC_KEY"), os.environ.get("VAPID_PRIVATE_KEY")
    if not (pub and priv):
        log.info("fuel push skipped (no VAPID keys): %s", payload.get("title"))
        return 0
    from pywebpush import WebPushException, webpush
    try:
        webpush(subscription_info=sub, data=json.dumps(payload), vapid_private_key=priv,
                vapid_claims={"sub": os.environ.get("VAPID_CONTACT", "mailto:hello@snagd.uk")},
                ttl=6 * 3600, headers={"Urgency": "normal"})
        return 201
    except WebPushException as e:
        return getattr(e.response, "status_code", 0) or 0


def notify_changes(c, changes: list, push=_push) -> int:
    sent = 0
    for node, fuel, old, new in changes:
        kinds = ("any", "drop") if new < old else ("any", "rise")
        subs = c.execute(f"SELECT * FROM alerts WHERE node_id=? AND fuel=? AND kind IN ({','.join('?' * len(kinds))})",
                         (node, fuel, *kinds)).fetchall()
        if not subs:
            continue
        st = c.execute("SELECT name, brand FROM stations WHERE node_id=?", (node,)).fetchone()
        where = (st["name"] if st else "Your station") or "Your station"
        arrow = "⬇️" if new < old else "⬆️"
        payload = {"title": f"{arrow} {FUELS[fuel]} {'down' if new < old else 'up'} {abs(new - old):.1f}p",
                   "body": f"{where}: now {new:.1f}p (was {old:.1f}p)", "url": f"/fuel/#station={node}",
                   "tag": f"fuel-{node}-{fuel}"}
        for s in subs:
            code = _call_push(push, s, payload)
            if code in (404, 410):
                c.execute("DELETE FROM alerts WHERE endpoint=?", (s["endpoint"],))
            elif code and code < 300:
                sent += 1
    return sent


def _call_push(push, s, payload):
    """Phone apps register as endpoint "fcm:<token>"; browsers use Web Push."""
    if s["endpoint"].startswith("fcm:"):
        if push is _push:
            from . import fcm
            return fcm.send(s["endpoint"][4:], payload)
        return push({"endpoint": s["endpoint"], "keys": {}}, payload)
    return push({"endpoint": s["endpoint"], "keys": {"p256dh": s["p256dh"], "auth": s["auth"]}}, payload)


def mot_reminders(c, today: str | None = None, push=_push) -> int:
    """Nudge drivers 30 and 7 days before their MOT is due. Run once a day or more (idempotent)."""
    import datetime as dt
    d0 = dt.date.fromisoformat(today or uk_day())
    sent = 0
    for r in c.execute("SELECT * FROM mot_reminders").fetchall():
        try:
            days = (dt.date.fromisoformat(r["due"]) - d0).days
        except ValueError:
            continue
        col = "sent7" if days <= 7 else "sent30" if days <= 30 else None
        if days < 0:
            c.execute("DELETE FROM mot_reminders WHERE endpoint=?", (r["endpoint"],))
            continue
        if not col or r[col]:
            continue
        car = r["label"] or "your car"
        payload = {"title": f"MOT due in {days} day{'s' if days != 1 else ''}",
                   "body": f"The MOT on {car} runs out on {dt.date.fromisoformat(r['due']):%-d %B}. Book it in.",
                   "url": "/fuel/#car", "tag": "fillscout-mot"}
        code = _call_push(push, r, payload)
        if code in (404, 410):
            c.execute("DELETE FROM mot_reminders WHERE endpoint=?", (r["endpoint"],))
        elif code and code < 300:
            c.execute(f"UPDATE mot_reminders SET {col}=1{', sent30=1' if col == 'sent7' else ''} WHERE endpoint=?",
                      (r["endpoint"],))
            sent += 1
    return sent


# ---------------- background refresh ----------------

def refresh(client: Client, c=None, push=_push) -> dict:
    c = c or conn()
    out = {}
    if meta(c, "amenities_v") != "1":          # one-off: refetch forecourts so facilities/hours fill in now
        meta(c, "stations_at", 0)
        meta(c, "amenities_v", "1")
    if time.time() - float(meta(c, "stations_at") or 0) > STATIONS_EVERY:
        out["stations"] = store_stations(c, client.all("pfs"))
    changes = store_prices(c, client.all("pfs/fuel-prices"))
    out["changes"] = len(changes)
    out["alerts_sent"] = notify_changes(c, changes, push)
    out["archived"] = [p.name for p in archive_finished_days(c)]
    if meta(c, "mot_day") != uk_day() and time.localtime().tm_hour >= 9:
        out["mot_sent"] = mot_reminders(c, push=push)
        meta(c, "mot_day", uk_day())
    return out


_started = False


def start_poller() -> bool:
    """One background thread inside the web process (uvicorn runs a single worker)."""
    global _started
    cid, sec = os.environ.get("FUEL_CLIENT_ID"), os.environ.get("FUEL_CLIENT_SECRET")
    if _started or not (cid and sec):
        return False
    _started = True

    def loop():
        client = Client(cid, sec)
        while True:
            t = time.time()
            try:
                r = refresh(client)
                log.info("fuel refresh: %s in %.0fs", r, time.time() - t)
            except Exception:
                log.exception("fuel refresh failed")
            time.sleep(max(60, PRICE_EVERY - (time.time() - t)))

    threading.Thread(target=loop, name="fuel-poller", daemon=True).start()
    return True


# ---------------- geometry + search ----------------

def km(lat1, lng1, lat2, lng2) -> float:
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lng2 - lng1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


def _rows_in_box(c, lat, lng, radius_km, fuel):
    dlat = radius_km / 111.0
    dlng = radius_km / (111.0 * max(0.2, math.cos(lat * math.pi / 180)))
    return c.execute("""SELECT s.*, p.price, p.changed_at FROM stations s JOIN prices p ON p.node_id=s.node_id
                        WHERE p.fuel=? AND s.closed=0 AND s.lat BETWEEN ? AND ? AND s.lng BETWEEN ? AND ?""",
                     (fuel, lat - dlat, lat + dlat, lng - dlng, lng + dlng)).fetchall()


def trip_cost(price_p, litres, extra_km, mpg):
    """£ for a fill-up including the fuel burned on the extra driving."""
    l_per_km = 4.54609 / (mpg * MI)                     # UK gallon
    return (price_p / 100) * (litres + extra_km * l_per_km)


def nearby(c, lat, lng, fuel="E10", radius_mi=5.0, litres=40.0, mpg=45.0, limit=40) -> dict:
    """Stations within radius, each with what a fill-up really costs including the
    round trip there, compared with the nearest station."""
    radius_km = radius_mi * MI
    rows = []
    for r in _rows_in_box(c, lat, lng, radius_km, fuel):
        if not 90 <= r["price"] <= 300:                       # typos like 300p or 15p never make the list
            continue
        d = km(lat, lng, r["lat"], r["lng"]) * ROAD_FACTOR
        if d <= radius_km * ROAD_FACTOR:
            rows.append((d, r))
    if not rows:
        return {"stations": [], "baseline": None}
    rows.sort(key=lambda x: x[0])
    near_d, near = rows[0]
    base_cost = trip_cost(near["price"], litres, 2 * near_d, mpg)
    sane = [r["price"] for _, r in rows if SANE[0] <= r["price"] <= SANE[1]]
    avg = round(sum(sane) / len(sane), 1) if sane else None
    out = []
    for d, r in rows:
        cost = trip_cost(r["price"], litres, 2 * d, mpg)
        out.append({**_station(r), "miles": round(d / MI, 1), "price": r["price"],
                    "fill_cost": round(cost, 2), "saving": round(base_cost - cost, 2),
                    "extra_miles": round(2 * (d - near_d) / MI, 1),
                    "vs_avg": round(r["price"] - avg, 1) if avg is not None else None})
    out.sort(key=lambda s: (s["fill_cost"], s["miles"]))
    return {"stations": out[:limit], "local_avg": avg, "local_n": len(sane),
            "baseline": {**_station(near), "price": near["price"], "miles": round(near_d / MI, 1)}}


# Shop on site, read from the forecourt's trading name (the government data has no shop-brand field).
SHOPS = [("little waitrose", "Little Waitrose"), ("waitrose", "Little Waitrose"), ("m&s", "M&S Food"),
         ("m & s", "M&S Food"), ("marks & spencer", "M&S Food"), ("marks and spencer", "M&S Food"),
         ("asda express", "Asda Express"), ("asda", "Asda"), ("tesco express", "Tesco Express"), ("tesco", "Tesco"),
         ("sainsbury", "Sainsbury's"), ("morrisons daily", "Morrisons Daily"), ("morrisons", "Morrisons"),
         ("co-op", "Co-op"), ("coop", "Co-op"), ("co op", "Co-op"), ("spar", "Spar"), ("londis", "Londis"),
         ("budgens", "Budgens"), ("nisa", "Nisa"), ("costcutter", "Costcutter"), ("one stop", "One Stop"),
         ("premier", "Premier"), ("mace", "Mace"), ("centra", "Centra"), ("lidl", "Lidl"), ("aldi", "Aldi")]
SUPERMARKET_BRANDS = {"ASDA": "Asda", "TESCO": "Tesco", "SAINSBURY'S": "Sainsbury's", "SAINSBURYS": "Sainsbury's",
                      "MORRISONS": "Morrisons", "WAITROSE": "Waitrose", "CO-OP": "Co-op"}


def shop_name(name, brand, supermarket=False):
    import re
    n = f" {(name or '').lower()} "
    for needle, label in SHOPS:
        if re.search(r"(?<![a-z])" + re.escape(needle) + r"(?![a-z])", n):
            return label
    if supermarket:
        return SUPERMARKET_BRANDS.get((brand or "").upper())   # don't guess a shop for unknown brands
    return None


def _station(r) -> dict:
    keys = r.keys()
    tags = json.loads(r["amenities"]) if "amenities" in keys and r["amenities"] else []
    hrs = json.loads(r["hours"]) if "hours" in keys and r["hours"] else None
    return {"id": r["node_id"], "name": r["name"], "brand": r["brand"], "address": r["address"],
            "postcode": r["postcode"], "lat": r["lat"], "lng": r["lng"], "updated": r["changed_at"],
            "motorway": bool(r["motorway"]), "supermarket": bool(r["supermarket"]),
            "facilities": tags, "shop": shop_name(r["name"], r["brand"], bool(r["supermarket"])), **hours_now(hrs)}


def _point_seg_km(p, a, b):
    """Distance from p to segment ab and how far along the route (km) the nearest point is."""
    lat0 = math.radians((a[0] + b[0]) / 2)
    sx, sy = 111.32 * math.cos(lat0), 110.57
    ax, ay, bx, by = a[1] * sx, a[0] * sy, b[1] * sx, b[0] * sy
    px, py = p[1] * sx, p[0] * sy
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy), t * math.sqrt(L2)


def on_route(c, line: list, fuel="E10", corridor_mi=1.0, litres=40.0, mpg=45.0, limit=30) -> dict:
    """Stations within `corridor_mi` of the route line [(lat, lng), ...]. The detour is
    there-and-back from the road, so the cheapest *real* fill-up wins, not just the
    cheapest price."""
    if len(line) < 2:
        return {"stations": []}
    step = max(1, len(line) // 400)                       # thin long OSRM geometries
    pts = line[::step] + ([line[-1]] if (len(line) - 1) % step else [])
    corr_km = corridor_mi * MI
    lats, lngs = [p[0] for p in pts], [p[1] for p in pts]
    pad = corr_km / 111.0
    cand = c.execute("""SELECT s.*, p.price, p.changed_at FROM stations s JOIN prices p ON p.node_id=s.node_id
                        WHERE p.fuel=? AND s.closed=0 AND s.lat BETWEEN ? AND ? AND s.lng BETWEEN ? AND ?""",
                     (fuel, min(lats) - pad, max(lats) + pad, min(lngs) - pad * 1.8, max(lngs) + pad * 1.8)).fetchall()
    seg_start = [0.0]
    for i in range(1, len(pts)):
        seg_start.append(seg_start[-1] + km(*pts[i - 1], *pts[i]))
    out = []
    for r in cand:
        best, along = 1e9, 0.0
        for i in range(1, len(pts)):
            d, t = _point_seg_km((r["lat"], r["lng"]), pts[i - 1], pts[i])
            if d < best:
                best, along = d, seg_start[i - 1] + t
        if best <= corr_km:
            detour = 2 * best * ROAD_FACTOR
            out.append({**_station(r), "price": r["price"], "off_route_miles": round(best * ROAD_FACTOR / MI, 1),
                        "miles_along": round(along / MI, 1), "fill_cost": round(trip_cost(r["price"], litres, detour, mpg), 2)})
    if not out:
        return {"stations": [], "route_miles": round(seg_start[-1] / MI, 1)}
    worst = max(s["fill_cost"] for s in out)
    for s in out:
        s["saving_vs_worst"] = round(worst - s["fill_cost"], 2)
    out.sort(key=lambda s: (s["fill_cost"], s["miles_along"]))
    return {"stations": out[:limit], "route_miles": round(seg_start[-1] / MI, 1)}


DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def week(c, node_id: str, fuel: str, today: str | None = None) -> list:
    """The last 7 UK days for one pump: [{day, weekday, close, low, high}], oldest first.
    Days with no record are carried forward from the last known price (prices persist)."""
    from datetime import date, timedelta
    end = date.fromisoformat(today or uk_day())
    start = end - timedelta(days=6)
    rows = {r["day"]: r for r in c.execute(
        "SELECT day, close, low, high FROM daily WHERE node_id=? AND fuel=? AND day BETWEEN ? AND ?",
        (node_id, fuel, start.isoformat(), end.isoformat())).fetchall()}
    prev = c.execute("SELECT close FROM daily WHERE node_id=? AND fuel=? AND day < ? ORDER BY day DESC LIMIT 1",
                     (node_id, fuel, start.isoformat())).fetchone()
    last, out = (prev[0] if prev else None), []
    for i in range(7):
        d = start + timedelta(days=i)
        r = rows.get(d.isoformat())
        if r:
            last = r["close"]
        out.append({"day": d.isoformat(), "weekday": DAYS[d.weekday()][:3],
                    "close": r["close"] if r else last, "low": r["low"] if r else last,
                    "high": r["high"] if r else last, "recorded": bool(r)})
    return out


def best_weekday(c, lat, lng, fuel="E10", radius_mi=5.0, weeks=8, min_days=21) -> dict | None:
    """Which day of the week is usually cheapest around here. Each pump's daily price is
    compared with that pump's own average over the window, so a cheap supermarket
    reporting on some days and not others can't skew it. None until there's enough history."""
    from datetime import date, timedelta
    since = (date.fromisoformat(uk_day()) - timedelta(weeks=weeks)).isoformat()
    ids = [r["node_id"] for r in _rows_in_box(c, lat, lng, radius_mi * MI, fuel)
           if km(lat, lng, r["lat"], r["lng"]) <= radius_mi * MI]
    if not ids:
        return None
    q = ",".join("?" * len(ids))
    rows = c.execute(f"""SELECT d.day, d.close - a.avg AS dev FROM daily d
                         JOIN (SELECT node_id, AVG(close) avg FROM daily WHERE fuel=? AND day>=? AND node_id IN ({q})
                               GROUP BY node_id) a ON a.node_id=d.node_id
                         WHERE d.fuel=? AND d.day>=? AND d.node_id IN ({q})""",
                     (fuel, since, *ids, fuel, since, *ids)).fetchall()
    days = {r["day"] for r in rows}
    if len(days) < min_days:
        return {"ready": False, "days_recorded": len(days), "days_needed": min_days}
    by = {i: [] for i in range(7)}
    for r in rows:
        by[date.fromisoformat(r["day"]).weekday()].append(r["dev"])
    avg = {i: sum(v) / len(v) for i, v in by.items() if v}
    best, worst = min(avg, key=avg.get), max(avg, key=avg.get)
    return {"ready": True, "best": DAYS[best], "worst": DAYS[worst],
            "spread_p": round(avg[worst] - avg[best], 1), "stations": len(ids), "days_recorded": len(days),
            "by_day": {DAYS[i][:3]: round(v, 2) for i, v in sorted(avg.items())}}


SIGNALS = ("seen", "directions", "watch")


def bump(c, node_ids, kind: str, day: str | None = None) -> None:
    if kind not in SIGNALS or not node_ids:
        return
    day = day or uk_day()
    c.executemany("""INSERT INTO signals (day,node_id,kind,n) VALUES (?,?,?,1)
                     ON CONFLICT(day,node_id,kind) DO UPDATE SET n=n+1""", [(day, i, kind) for i in node_ids])


def demand(c, node_ids: list, days: int = 7) -> dict:
    """{node_id: {seen, directions, watch}} summed over the last `days` UK days."""
    from datetime import date, timedelta
    if not node_ids:
        return {}
    since = (date.fromisoformat(uk_day()) - timedelta(days=days - 1)).isoformat()
    q = ",".join("?" * len(node_ids))
    out = {i: {k: 0 for k in SIGNALS} for i in node_ids}
    for r in c.execute(f"SELECT node_id, kind, SUM(n) FROM signals WHERE day>=? AND node_id IN ({q}) GROUP BY node_id, kind",
                       (since, *node_ids)).fetchall():
        out[r[0]][r[1]] = r[2]
    return out


def status(c) -> dict:
    first = c.execute("SELECT MIN(day) FROM daily").fetchone()[0]
    return {"stations": c.execute("SELECT COUNT(*) FROM stations").fetchone()[0],
            "history_from": first,
            "prices_at": float(meta(c, "prices_at") or 0) or None,
            "live": bool(os.environ.get("FUEL_CLIENT_ID"))}


# ---------------- dashboard: national / local averages, favourites ----------------

DASH_FUELS = ("E10", "B7_STANDARD")
SANE = (100.0, 250.0)          # pence; drops typos and dead feeds from the averages


def _day_avg(c, day: str, fuel: str):
    r = c.execute("SELECT AVG(close), COUNT(*) FROM daily WHERE day=? AND fuel=? AND close BETWEEN ? AND ?",
                  (day, fuel, *SANE)).fetchone()
    return round(r[0], 1) if r and r[1] > 50 else None


def averages(c, lat=None, lng=None, radius_mi=1.0) -> dict:
    """National average now (with change vs yesterday and last week) and, given a position, the local picture."""
    import datetime as _dt
    today = _dt.date.fromisoformat(uk_day())
    fresh = time.time() - 3 * 86400
    out = {"national": {}, "local": None}
    for f in DASH_FUELS:
        r = c.execute("""SELECT AVG(p.price), COUNT(*), MIN(p.price) FROM prices p JOIN stations s ON s.node_id=p.node_id
                         WHERE p.fuel=? AND s.closed=0 AND p.price BETWEEN ? AND ? AND p.seen>?""",
                      (f, *SANE, fresh)).fetchone()
        if not r or not r[1]:
            continue
        avg = round(r[0], 1)
        y = _day_avg(c, (today - _dt.timedelta(days=1)).isoformat(), f)
        w = _day_avg(c, (today - _dt.timedelta(days=7)).isoformat(), f)
        out["national"][f] = {"avg": avg, "n": r[1], "vs_yesterday": round(avg - y, 1) if y else None,
                              "vs_week": round(avg - w, 1) if w else None}
    if lat is not None and lng is not None:
        # start tight (1 mile in town) and widen only until there are at least 3 forecourts to average
        for r_ in [radius_mi] + [x for x in (2.0, 3.0, 5.0, 10.0) if x > radius_mi]:
            n = sum(1 for r in _rows_in_box(c, lat, lng, r_ * MI, "E10") if km(lat, lng, r["lat"], r["lng"]) <= r_ * MI)
            if n >= 3:
                break
        radius_mi = r_
        loc = {"radius_mi": radius_mi, "fuels": {}, "area": None}
        nearest = None
        for f in DASH_FUELS:
            rows = [r for r in _rows_in_box(c, lat, lng, radius_mi * MI, f)
                    if SANE[0] <= r["price"] <= SANE[1] and km(lat, lng, r["lat"], r["lng"]) <= radius_mi * MI]
            if not rows:
                continue
            avg = sum(r["price"] for r in rows) / len(rows)
            cheap = min(rows, key=lambda r: r["price"])
            nat = out["national"].get(f, {}).get("avg")
            loc["fuels"][f] = {"avg": round(avg, 1), "n": len(rows), "vs_national": round(avg - nat, 1) if nat else None,
                               "cheapest": {**_station(cheap), "price": cheap["price"]}}
            for r in rows:
                d = km(lat, lng, r["lat"], r["lng"])
                if nearest is None or d < nearest[0]:
                    nearest = (d, r)
        if nearest and nearest[1]["postcode"]:
            loc["area"] = nearest[1]["postcode"].split(" ")[0]
        out["local"] = loc
    return out


def favourites(c, ids: list, fuel: str) -> list:
    """Current price of each saved forecourt, with the change since yesterday's close."""
    import datetime as _dt
    yday = (_dt.date.fromisoformat(uk_day()) - _dt.timedelta(days=1)).isoformat()
    out = []
    for i in ids[:30]:
        r = c.execute("""SELECT s.*, p.price, p.changed_at FROM stations s LEFT JOIN prices p
                         ON p.node_id=s.node_id AND p.fuel=? WHERE s.node_id=?""", (fuel, i)).fetchone()
        if not r:
            continue
        y = c.execute("SELECT close FROM daily WHERE day=? AND node_id=? AND fuel=?", (yday, i, fuel)).fetchone()
        price = r["price"]
        out.append({**_station(r), "price": price, "closed": bool(r["closed"]),
                    "vs_yesterday": round(price - y[0], 1) if (price is not None and y and y[0]) else None})
    return out
