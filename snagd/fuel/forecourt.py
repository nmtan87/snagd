"""FillScout for forecourts: a station owner's view of the rivals around them.

  find(q)                 forecourts matching a name, brand or postcode
  rivals(id, radius, n)   my prices vs the nearest rivals, per fuel: rank, gap to the
                          cheapest and to the local average, who moved last
  trend(id, ids, fuel)    7 days of my daily price vs the rivals' average

`demo_conn()` is a self-contained sample market (made-up forecourts around Clapham with
two weeks of history) so the page can be shown before live data is switched on.
"""
from __future__ import annotations

import os
import random
import tempfile
from datetime import date, timedelta
from pathlib import Path

from . import data

FUELS = ("E10", "E5", "B7_STANDARD", "B7_PREMIUM")


def find(c, q: str = "", lat: float | None = None, lng: float | None = None, limit: int = 12) -> list:
    q = (q or "").strip()
    if lat is not None and lng is not None:
        rows = c.execute("SELECT * FROM stations WHERE closed=0 AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?",
                         (lat - 0.05, lat + 0.05, lng - 0.08, lng + 0.08)).fetchall()
        rows = sorted(rows, key=lambda r: data.km(lat, lng, r["lat"], r["lng"]))[:limit]
    elif len(q) >= 2:
        like = f"%{q.upper().replace(' ', '%')}%"
        rows = c.execute("""SELECT * FROM stations WHERE closed=0 AND (UPPER(name) LIKE ? OR brand LIKE ?
                            OR REPLACE(postcode,' ','') LIKE REPLACE(?,' ','')) ORDER BY name LIMIT ?""",
                         (like, like, like, limit)).fetchall()
    else:
        return []
    return [{"id": r["node_id"], "name": r["name"], "brand": r["brand"], "address": r["address"],
             "postcode": r["postcode"], "lat": r["lat"], "lng": r["lng"]} for r in rows]


def _prices(c, ids: list) -> dict:
    q = ",".join("?" * len(ids))
    out = {}
    for r in c.execute(f"SELECT node_id, fuel, price, changed_at FROM prices WHERE node_id IN ({q})", ids).fetchall():
        out.setdefault(r["node_id"], {})[r["fuel"]] = {"price": r["price"], "changed_at": r["changed_at"]}
    return out


def rivals(c, station: str, radius_mi: float = 2.0, n: int = 8) -> dict | None:
    me = c.execute("SELECT * FROM stations WHERE node_id=?", (station,)).fetchone()
    if not me:
        return None
    pad = radius_mi * data.MI / 111.0
    near = c.execute("""SELECT * FROM stations WHERE closed=0 AND node_id<>? AND lat BETWEEN ? AND ?
                        AND lng BETWEEN ? AND ?""",
                     (station, me["lat"] - pad, me["lat"] + pad, me["lng"] - pad * 1.7, me["lng"] + pad * 1.7)).fetchall()
    near = [(data.km(me["lat"], me["lng"], r["lat"], r["lng"]), r) for r in near]
    near = sorted([x for x in near if x[0] <= radius_mi * data.MI], key=lambda x: x[0])[:n]
    ids = [station] + [r["node_id"] for _, r in near]
    px = _prices(c, ids)

    def row(r, d):
        return {"id": r["node_id"], "name": r["name"], "brand": r["brand"], "address": r["address"],
                "miles": round(d / data.MI, 1), "supermarket": bool(r["supermarket"]), "prices": px.get(r["node_id"], {})}

    rows = [row(me, 0.0)] + [row(r, d) for d, r in near]
    summary = {}
    for f in FUELS:
        have = [(x["id"], x["prices"][f]["price"]) for x in rows if f in x["prices"]]
        if station not in dict(have) or len(have) < 2:
            continue
        mine = dict(have)[station]
        others = [p for i, p in have if i != station]
        ranked = sorted(p for _, p in have)
        cheapest = min(others)
        cheapest_id = next(i for i, p in have if i != station and p == cheapest)
        last = max(((x["prices"][f].get("changed_at") or "", x["id"]) for x in rows[1:] if f in x["prices"]),
                   default=("", None))
        summary[f] = {"mine": mine, "rank": ranked.index(mine) + 1, "of": len(have),
                      "cheapest_rival": cheapest, "cheapest_rival_id": cheapest_id,
                      "gap_to_cheapest": round(mine - cheapest, 1),
                      "rival_avg": round(sum(others) / len(others), 1),
                      "gap_to_avg": round(mine - sum(others) / len(others), 1),
                      "last_mover": last[1], "last_move_at": last[0] or None}
    return {"me": rows[0], "rivals": rows[1:], "summary": summary, "radius": radius_mi}


def trend(c, station: str, rival_ids: list, fuel: str = "E10") -> dict:
    mine = data.week(c, station, fuel)
    series = [data.week(c, r, fuel) for r in rival_ids]
    avg = []
    for i, d in enumerate(mine):
        vals = [s[i]["close"] for s in series if s[i]["close"] is not None]
        avg.append({"day": d["day"], "weekday": d["weekday"],
                    "rivals": round(sum(vals) / len(vals), 1) if vals else None,
                    "low": min(vals) if vals else None})
    return {"mine": mine, "rivals": avg}


# ---------------- sample market for the demo ----------------

_demo_path = None


def demo_conn():
    """A fixed, made-up market so the page can be demonstrated without live data."""
    global _demo_path
    if _demo_path is None:
        _demo_path = str(Path(tempfile.gettempdir()) / f"fillscout_demo_{os.getpid()}.db")
        Path(_demo_path).unlink(missing_ok=True)
        c = data.conn(_demo_path)
        rnd = random.Random(7)
        names = [("SHELL", "Shell Clapham Road", 0.0, 0.0, 145.9), ("TESCO", "Tesco Brixton", -0.010, 0.012, 136.9),
                 ("SAINSBURY'S", "Sainsbury's Balham", -0.018, -0.012, 137.9), ("BP", "BP Stockwell", 0.009, 0.004, 146.9),
                 ("ESSO", "Esso Clapham Common", -0.004, -0.010, 144.9), ("TEXACO", "Texaco Wandsworth Rd", 0.006, -0.012, 143.9),
                 ("JET", "JET Brixton Hill", -0.016, 0.006, 141.9), ("ASDA", "Asda Clapham Junction", -0.002, -0.026, 135.9),
                 ("BP", "BP Kennington", 0.020, 0.012, 147.9), ("MORRISONS", "Morrisons Streatham", -0.034, 0.002, 136.4)]
        st, pr = [], []
        for i, (brand, name, dlat, dlng, base) in enumerate(names):
            st.append({"node_id": f"demo{i}", "trading_name": name, "brand_name": brand,
                       "is_supermarket_service_station": brand in ("TESCO", "SAINSBURY'S", "ASDA", "MORRISONS"),
                       "location": {"address_line_1": name.split(" ", 1)[1], "city": "London", "postcode": "SW4",
                                    "latitude": 51.4640 + dlat, "longitude": -0.1340 + dlng}})
            pr.append({"node_id": f"demo{i}", "fuel_prices": [
                {"fuel_type": "E10", "price": base, "price_change_effective_timestamp": f"2026-12-1{i % 3}T0{i % 9}:15:00Z"},
                {"fuel_type": "E5", "price": base + 12}, {"fuel_type": "B7_STANDARD", "price": base + 6.5}]})
        data.store_stations(c, st)
        data.store_prices(c, pr)
        today = date.fromisoformat(data.uk_day())
        for i, (_, _, _, _, base) in enumerate(names):
            for k in range(14):
                d = today - timedelta(days=13 - k)
                drift = (13 - k) * 0.12                     # prices easing over the fortnight
                v = round(base + drift + (1.0 if d.weekday() == 4 else 0) + rnd.choice((0, 0, 0.5, -0.5)), 1)
                if k == 13:
                    v = base
                cheap = 140 - base                              # cheaper sites draw more drivers
                for kind, mult in (("seen", 30), ("directions", 2.2), ("watch", 0.25)):
                    n = max(0, int(mult * (6 + cheap * 0.8) * rnd.uniform(0.7, 1.3)))
                    c.execute("INSERT OR REPLACE INTO signals VALUES (?,?,?,?)", (d.isoformat(), f"demo{i}", kind, n))
                for f, add in (("E10", 0), ("E5", 12), ("B7_STANDARD", 6.5)):
                    c.execute("INSERT OR REPLACE INTO daily VALUES (?,?,?,?,?,?,?,0)",
                              (d.isoformat(), f"demo{i}", f, v + add, v + add, v + add, v + add))
    return data.conn(_demo_path)
