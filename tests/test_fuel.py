"""FillScout: ingest, change alerts, worth-the-drive maths, route corridor, API."""
import os, tempfile

os.environ.setdefault("SNAGD_DB", os.path.join(tempfile.mkdtemp(), "snagd.db"))
os.environ["FUEL_DB"] = os.path.join(tempfile.mkdtemp(), "fuel.db")
os.environ.pop("FUEL_CLIENT_ID", None)

from snagd.fuel import data  # noqa: E402

# Clapham-ish. NEAR is ~0.3 mi away, CHEAP ~2.5 mi away and 4p cheaper, FAR ~9 mi away and 6p cheaper.
ME = (51.4620, -0.1380)
STATIONS = [
    {"node_id": "near", "trading_name": "CLAPHAM ROAD SERVICE STATION", "brand_name": "SHELL",
     "location": {"address_line_1": "1 CLAPHAM ROAD", "city": "LONDON", "postcode": "SW4 1AA", "latitude": 51.4640, "longitude": -0.1340}},
    {"node_id": "cheap", "trading_name": "TESCO BRIXTON", "brand_name": "TESCO", "is_supermarket_service_station": True,
     "location": {"address_line_1": "BRIXTON HILL", "city": "LONDON", "postcode": "SW2 1RW", "latitude": 51.4460, "longitude": -0.1150}},
    {"node_id": "far", "trading_name": "ASDA CROYDON", "brand_name": "ASDA",
     "location": {"address_line_1": "PURLEY WAY", "city": "CROYDON", "postcode": "CR0 4XL", "latitude": 51.3700, "longitude": -0.1100}},
    {"node_id": "closed", "trading_name": "SHUT", "brand_name": "BP", "temporary_closure": True,
     "location": {"latitude": 51.4625, "longitude": -0.1375}},
    {"node_id": "bad", "trading_name": "NOWHERE", "location": {"latitude": 0, "longitude": 0}},
]


def prices(near=152.9, cheap=148.9, far=146.9):
    p = lambda v: [{"fuel_type": "E10", "price": v, "price_change_effective_timestamp": "2026-12-12T08:00:00Z"},
                   {"fuel_type": "B7_STANDARD", "price": v + 6}]
    return [{"node_id": "near", "fuel_prices": p(near)}, {"node_id": "cheap", "fuel_prices": p(cheap)},
            {"node_id": "far", "fuel_prices": p(far)}, {"node_id": "closed", "fuel_prices": p(120.0)}]


def fresh():
    c = data.conn(os.path.join(tempfile.mkdtemp(), "f.db"))
    data.store_stations(c, STATIONS)
    data.store_prices(c, prices())
    return c


def test_ingest_skips_bad_coords_and_marks_closed():
    c = fresh()
    assert c.execute("SELECT COUNT(*) FROM stations").fetchone()[0] == 4
    assert c.execute("SELECT closed FROM stations WHERE node_id='closed'").fetchone()[0] == 1
    assert c.execute("SELECT name, brand FROM stations WHERE node_id='cheap'").fetchone()[:] == ("Tesco Brixton", "TESCO")


def test_price_units_and_junk():
    c = fresh()
    data.store_prices(c, [{"node_id": "near", "fuel_prices": [{"fuel_type": "E10", "price": 1.499},
                                                                {"fuel_type": "E5", "price": 9.99 * 100 * 10}]}])
    assert c.execute("SELECT price FROM prices WHERE node_id='near' AND fuel='E10'").fetchone()[0] == 149.9
    assert not c.execute("SELECT 1 FROM prices WHERE node_id='near' AND fuel='E5'").fetchone()


def test_worth_the_drive():
    c = fresh()
    r = data.nearby(c, *ME, fuel="E10", radius_mi=5, litres=40, mpg=45)
    ids = [s["id"] for s in r["stations"]]
    assert r["baseline"]["id"] == "near" and "closed" not in ids and "far" not in ids    # far is outside 5 mi
    cheap = next(s for s in r["stations"] if s["id"] == "cheap")
    assert ids[0] == "cheap" and cheap["saving"] > 0                                    # 4p x 40L beats ~5 mi of driving
    # filling only 10 litres, the same detour isn't worth it
    r10 = data.nearby(c, *ME, fuel="E10", radius_mi=5, litres=10, mpg=45)
    assert r10["stations"][0]["id"] == "near"
    assert next(s for s in r10["stations"] if s["id"] == "cheap")["saving"] < 0


def test_route_corridor():
    c = fresh()
    line = [(51.4620, -0.1380), (51.4460, -0.1160), (51.4000, -0.1120), (51.3600, -0.1100)]   # Clapham -> Croydon
    r = data.on_route(c, line, fuel="E10", corridor_mi=1.0, litres=40, mpg=45)
    ids = [s["id"] for s in r["stations"]]
    assert set(ids) == {"near", "cheap", "far"} and ids[0] == "far"                     # cheapest, right on the road
    assert r["stations"][0]["saving_vs_worst"] > 0 and r["route_miles"] > 5
    tight = data.on_route(c, [(51.47, -0.30), (51.40, -0.30)], fuel="E10", corridor_mi=0.5)
    assert tight["stations"] == []


def test_change_alerts():
    c = fresh()
    sub = ("https://push.example/abc", "p", "a")
    for node, kind in (("near", "any"), ("cheap", "rise"), ("far", "drop")):
        c.execute("INSERT INTO alerts (endpoint,p256dh,auth,node_id,fuel,kind,created) VALUES (?,?,?,?,?,?,0)", (*sub, node, "E10", kind))
    c.execute("INSERT INTO alerts (endpoint,p256dh,auth,node_id,fuel,kind,created) VALUES ('https://gone','p','a','near','E10','any',0)")
    sent = []
    def push(s, payload):
        sent.append((s["endpoint"], payload["title"], payload["body"]))
        return 410 if s["endpoint"] == "https://gone" else 201
    changes = data.store_prices(c, prices(near=149.9, cheap=146.9, far=146.9))   # near -3p, cheap -2p, far unchanged
    assert sorted((n, round(o - nw, 1)) for n, f, o, nw in changes if f == "E10") == [("cheap", 2.0), ("near", 3.0)]
    n = data.notify_changes(c, changes, push)
    titles = [t for e, t, b in sent if e == sub[0]]
    assert n == 1 and titles == ["⬇️ Petrol down 3.0p"]                      # 'rise' watcher on cheap not pinged
    assert "Clapham Road Service Station: now 149.9p (was 152.9p)" in [b for e, t, b in sent][0]
    assert not c.execute("SELECT 1 FROM alerts WHERE endpoint='https://gone'").fetchone()   # dead device pruned
    assert data.store_prices(c, prices(near=149.9, cheap=146.9, far=146.9)) == []          # no change, no alert


def test_api(monkeypatch):
    from fastapi.testclient import TestClient
    from snagd.webapi import app
    from snagd.fuel import api
    c = fresh()
    monkeypatch.setattr(data, "conn", lambda path=None: c)
    monkeypatch.setattr(api, "_route_line", lambda a, b: ([a, (51.4460, -0.1160), b], "road"))
    t = TestClient(app)
    assert t.get("/fuel/").status_code == 200 and "FillScout" in t.get("/fuel/").text
    assert t.get("/fuel/sw.js").headers["service-worker-allowed"] == "/fuel/"
    assert t.get("/fuel/icon-192.png").status_code == 200
    s = t.get("/fuel/api/status").json()
    assert s["stations"] == 4 and "B7_STANDARD" in s["fuels"]
    r = t.get("/fuel/api/near", params={"lat": ME[0], "lng": ME[1], "fuel": "B7_STANDARD"}).json()
    assert r["stations"][0]["id"] == "cheap" and r["stations"][0]["price"] == 154.9
    assert t.get("/fuel/api/near", params={"lat": 1, "lng": 1, "fuel": "XX"}).status_code == 400
    rt = t.get("/fuel/api/route", params={"from_lat": ME[0], "from_lng": ME[1], "to_lat": 51.37, "to_lng": -0.11}).json()
    assert rt["stations"][0]["id"] == "far" and rt["route"] == "road"
    sub = {"endpoint": "https://push.example/dev1", "keys": {"p256dh": "k", "auth": "a"}}
    assert t.post("/fuel/api/alerts", json={"subscription": sub, "station": "near", "fuel": "E10"}).json() == {"ok": True}
    assert t.post("/fuel/api/alerts", json={"subscription": sub, "station": "nope", "fuel": "E10"}).status_code == 404
    lst = t.post("/fuel/api/alerts/list", json={"endpoint": sub["endpoint"]}).json()
    assert len(lst) == 1 and lst[0]["price"] == 152.9
    t.post("/fuel/api/alerts/delete", json={"endpoint": sub["endpoint"], "station": "near", "fuel": "E10"})
    assert t.post("/fuel/api/alerts/list", json={"endpoint": sub["endpoint"]}).json() == []
    assert t.get("/").status_code == 200                                               # Snagd itself unaffected


def test_client_pages_until_404(monkeypatch):
    class R:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b
        def raise_for_status(self):
            if self.status_code >= 400: raise RuntimeError(self.status_code)
    class S:
        headers = {}
        calls = []
        def post(self, url, **k): return R(200, {"success": True, "data": {"access_token": "t", "expires_in": 3600}})
        def get(self, url, params=None, headers=None, timeout=None):
            self.calls.append(params["batch-number"]); assert headers["Authorization"] == "Bearer t"
            return R(200, [{"node_id": str(params["batch-number"])}]) if params["batch-number"] < 3 else R(404, {})
    monkeypatch.setattr(data.time, "sleep", lambda s: None)
    cl = data.Client("id", "secret", session=S())
    assert [r["node_id"] for r in cl.all("pfs")] == ["1", "2"]


def test_own_domain(monkeypatch):
    from fastapi.testclient import TestClient
    from snagd.webapi import app
    monkeypatch.setenv("FUEL_HOSTS", "fuel.example, www.fuel.example")
    t = TestClient(app, base_url="https://fuel.example")
    home = t.get("/")
    assert home.status_code == 200 and "FillScout" in home.text                 # fuel app at the root
    assert t.get("/api/status").json()["fuels"]["E10"] == "Petrol"             # /api/* maps to /fuel/api/*
    assert t.get("/fuel/api/status").status_code == 200                        # absolute /fuel paths still work
    assert t.get("/privacy.html").status_code == 404                           # Snagd pages hidden there
    assert "FillScout" not in TestClient(app).get("/").text                      # app.snagd.uk unchanged


def test_daily_history_and_csv(monkeypatch, tmp_path):
    import csv, gzip
    c = fresh()                                       # today's first prices
    day = data.uk_day()
    data.store_prices(c, prices(near=150.9))          # near drops 2p
    data.store_prices(c, prices(near=151.9))          # then up 1p
    r = c.execute("SELECT open, close, low, high, changes FROM daily WHERE day=? AND node_id='near' AND fuel='E10'", (day,)).fetchone()
    assert tuple(r) == (152.9, 151.9, 150.9, 152.9, 2)
    assert c.execute("SELECT COUNT(*) FROM daily WHERE day=?", (day,)).fetchone()[0] == 8      # 4 pumps x 2 fuels
    # yesterday's rows get archived once, today's don't
    c.execute("UPDATE daily SET day='2026-12-01' WHERE node_id='far'")
    monkeypatch.setenv("FUEL_ARCHIVE_DIR", str(tmp_path))
    files = data.archive_finished_days(c, today=day)
    assert [f.name for f in files] == ["2026-12-01.csv.gz"] and data.archive_finished_days(c, today=day) == []
    rows = list(csv.DictReader(gzip.open(files[0], "rt")))
    assert len(rows) == 2 and rows[0]["brand"] == "ASDA" and rows[0]["postcode"] == "CR0 4XL" and float(next(r for r in rows if r["fuel"] == "E10")["close"]) == 146.9
    assert data.status(c)["history_from"] == "2026-12-01"


def test_export_needs_key(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from snagd.webapi import app
    c = fresh()
    monkeypatch.setattr(data, "conn", lambda path=None: c)
    monkeypatch.setenv("FUEL_ARCHIVE_DIR", str(tmp_path))
    monkeypatch.setenv("STATUS_KEY", "k" * 32)
    t = TestClient(app)
    assert t.get("/fuel/api/export?key=wrong").status_code == 404
    r = t.get("/fuel/api/export?key=" + "k" * 32)
    assert r.status_code == 200 and r.headers["content-type"] == "application/gzip"
    import gzip
    assert gzip.decompress(r.content).decode().startswith("day,node_id,name")


def _history(c, days, price_fn):
    """Fake `days` of daily rows ending today for near/cheap/far."""
    from datetime import date, timedelta
    end = date.fromisoformat(data.uk_day())
    for i in range(days):
        d = end - timedelta(days=days - 1 - i)
        for node, base in (("near", 152.9), ("cheap", 148.9), ("far", 146.9)):
            p = price_fn(base, d)
            c.execute("INSERT OR REPLACE INTO daily (day,node_id,fuel,open,close,low,high,changes) VALUES (?,?,?,?,?,?,?,0)",
                      (d.isoformat(), node, "E10", p, p, p, p))


def test_week_carries_forward():
    from datetime import date, timedelta
    c = fresh()
    c.execute("DELETE FROM daily")
    today = date.fromisoformat(data.uk_day())
    old = (today - timedelta(days=9)).isoformat()
    mid = (today - timedelta(days=3)).isoformat()
    c.execute("INSERT INTO daily VALUES (?,?,?,?,?,?,?,0)", (old, "near", "E10", 150.9, 150.9, 150.9, 150.9))
    c.execute("INSERT INTO daily VALUES (?,?,?,?,?,?,?,0)", (mid, "near", "E10", 149.9, 148.9, 148.9, 149.9))
    w = data.week(c, "near", "E10")
    assert len(w) == 7 and w[-1]["day"] == today.isoformat()
    assert [d["close"] for d in w] == [150.9, 150.9, 150.9, 148.9, 148.9, 148.9, 148.9]   # carried forward
    assert [d["recorded"] for d in w].count(True) == 1


def test_best_weekday():
    c = fresh()
    c.execute("DELETE FROM daily")
    _history(c, 10, lambda b, d: b)
    assert data.best_weekday(c, *ME, "E10", 10)["ready"] is False                       # not enough history yet
    c.execute("DELETE FROM daily")
    _history(c, 35, lambda b, d: b - (2.0 if d.weekday() == 1 else 0) + (1.0 if d.weekday() == 4 else 0))
    r = data.best_weekday(c, *ME, "E10", 10)
    assert r["ready"] and r["best"] == "Tuesday" and r["worst"] == "Friday" and 2.8 <= r["spread_p"] <= 3.2


def test_forecourt_rivals_and_api(monkeypatch):
    from fastapi.testclient import TestClient
    from snagd.webapi import app
    from snagd.fuel import forecourt
    c = fresh()
    r = forecourt.rivals(c, "near", radius_mi=5, n=8)
    s = r["summary"]["E10"]
    assert r["me"]["id"] == "near" and {x["id"] for x in r["rivals"]} == {"cheap"}     # far is >5mi, closed excluded
    assert s["rank"] == 2 and s["of"] == 2 and s["gap_to_cheapest"] == 4.0 and s["cheapest_rival_id"] == "cheap"
    assert forecourt.find(c, "tesco")[0]["id"] == "cheap" and forecourt.find(c, "SW2 1RW")[0]["id"] == "cheap"
    assert forecourt.find(c, lat=51.4640, lng=-0.1340)[0]["id"] == "near"
    # API on live data
    monkeypatch.setattr(data, "conn", lambda path=None: c)
    t = TestClient(app)
    assert t.get("/fuel/forecourt").status_code == 200
    j = t.get("/fuel/api/fc/rivals", params={"station": "near", "radius": 5}).json()
    assert j["demo"] is False and j["summary"]["E10"]["mine"] == 152.9 and len(j["trend"]["mine"]) == 7
    assert t.get("/fuel/api/fc/rivals", params={"station": "nope"}).status_code == 404
    sub = {"endpoint": "https://push.example/fc", "keys": {"p256dh": "k", "auth": "a"}}
    assert t.post("/fuel/api/fc/watch", json={"subscription": sub, "stations": ["cheap", "far", "bogus"], "fuel": "E10"}).json() == {"watching": 2}
    # lead capture
    sent = []
    import snagd.watchdog as w
    monkeypatch.setattr(w, "notify_owner", lambda t_, b: sent.append((t_, b)))
    assert t.post("/fuel/api/fc/interest", json={"email": "bad@nodot"}).status_code == 400
    assert t.post("/fuel/api/fc/interest", json={"email": "owner@forecourt.co.uk", "name": "Raj", "forecourt": "Shell X"}).json() == {"ok": True}
    assert c.execute("SELECT forecourt FROM fc_interest").fetchone()[0] == "Shell X" and sent and "Raj" in sent[0][1]


def test_forecourt_demo_market(monkeypatch):
    from fastapi.testclient import TestClient
    from snagd.webapi import app
    empty = data.conn(os.path.join(tempfile.mkdtemp(), "empty.db"))
    monkeypatch.setattr(data, "conn", lambda path=None, _o=data.conn: _o(path) if path else empty)
    t = TestClient(app)
    f = t.get("/fuel/api/fc/find", params={"q": "shell"}).json()
    assert f["demo"] is True and f["stations"][0]["name"] == "Shell Clapham Road"
    r = t.get("/fuel/api/fc/rivals", params={"station": f["stations"][0]["id"], "radius": 2}).json()
    assert r["demo"] and r["summary"]["E10"]["rank"] > 1 and len(r["rivals"]) >= 5
    assert sum(1 for d in r["trend"]["mine"] if d["close"]) == 7


def test_signals_and_reports(monkeypatch):
    from fastapi.testclient import TestClient
    from snagd.webapi import app
    from snagd.fuel import api
    c = fresh()
    monkeypatch.setattr(data, "conn", lambda path=None: c)
    api._rate.clear()
    t = TestClient(app)
    t.get("/fuel/api/near", params={"lat": ME[0], "lng": ME[1]})
    t.get("/fuel/api/near", params={"lat": ME[0], "lng": ME[1]})
    t.post("/fuel/api/tap", json={"station": "cheap"})
    t.post("/fuel/api/tap", json={"station": "nope"})                       # unknown: ignored
    d = data.demand(c, ["near", "cheap", "far"])
    assert d["near"]["seen"] == 2 and d["cheap"]["seen"] == 2 and d["cheap"]["directions"] == 1 and d["far"]["seen"] == 0
    assert c.execute("SELECT COUNT(*) FROM signals").fetchone()[0] == 3      # counts only, nothing per user
    assert t.post("/fuel/api/report", json={"kind": "wrong", "station": "near", "price": 149.9}).json() == {"ok": True}
    assert t.post("/fuel/api/report", json={"kind": "missing", "name": "Texaco Wandsworth Rd", "price": 141.9}).json() == {"ok": True}
    assert t.post("/fuel/api/report", json={"kind": "missing", "name": "x"}).status_code == 400
    assert t.post("/fuel/api/report", json={"kind": "wrong", "station": "near", "price": 5}).status_code == 422
    assert c.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 2
    r = t.get("/fuel/api/fc/rivals", params={"station": "near", "radius": 5}).json()
    assert r["demand"]["cheap"]["directions"] == 1
