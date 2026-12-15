"""HTTP side of the fuel app, mounted under /fuel by the Snagd web app.

  GET  /fuel/                     the page
  GET  /fuel/api/near             cheapest real fill-up within X miles
  GET  /fuel/api/route            cheapest real fill-up along a drive
  GET  /fuel/api/geocode?q=       postcode or place -> lat/lng (postcodes.io, then OSM Nominatim)
  POST /fuel/api/alerts           watch a station: push when its price moves
  POST /fuel/api/alerts/list      this device's watches
  POST /fuel/api/alerts/delete
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import data

STATIC = Path(__file__).parent / "static"
router = APIRouter(prefix="/fuel")
UA = {"User-Agent": "Snagd-Fuel/1.0 (hello@snagd.uk)", "Accept": "application/json"}
_geo_cache: dict = {}
MAX_ALERTS_PER_DEVICE = 10


def _fuel(f: str) -> str:
    if f not in data.FUELS:
        raise HTTPException(400, "Unknown fuel type.")
    return f


def _http():
    import requests
    return requests


# ---------------- pages ----------------

@router.get("/")
def page():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


VENDOR = {"maplibre-gl.js": "application/javascript", "maplibre-gl.css": "text/css"}


@router.get("/vendor/{name}")
def vendor(name: str):
    if name not in VENDOR:
        raise HTTPException(404)
    return FileResponse(STATIC / "vendor" / name, media_type=VENDOR[name],
                        headers={"Cache-Control": "public, max-age=2592000, immutable"})


@router.get("/sw.js")
def sw():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/fuel/"})


@router.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@router.get("/icon-{size}.png")
def icon(size: str):
    if not re.fullmatch(r"(maskable-)?\d{3}", size):
        raise HTTPException(404)
    f = STATIC / f"icon-{size}.png"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


# ---------------- data ----------------

@router.get("/privacy")
def privacy():
    return FileResponse(STATIC / "privacy.html", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/api/status")
def status():
    from . import vehicle
    return {**data.status(data.conn()), "fuels": data.FUELS,
            "vapid_public_key": os.environ.get("VAPID_PUBLIC_KEY") or None,
            "plate_lookup": vehicle.enabled()}


@router.get("/api/near")
def near(lat: float, lng: float, fuel: str = "E10", radius: float = 5, litres: float = 40, mpg: float = 45):
    c = data.conn()
    res = data.nearby(c, lat, lng, _fuel(fuel), max(0.5, min(radius, 25)),
                      max(5, min(litres, 150)), max(10, min(mpg, 120)))
    data.bump(c, [s["id"] for s in res["stations"][:10]], "seen")
    return res


def _route_line(a, b) -> tuple[list, str]:
    """Driving route from OSRM's public server; straight line if it's unavailable."""
    try:
        url = (f"https://router.project-osrm.org/route/v1/driving/{a[1]},{a[0]};{b[1]},{b[0]}"
               "?overview=full&geometries=geojson")
        r = _http().get(url, headers=UA, timeout=15)
        r.raise_for_status()
        coords = r.json()["routes"][0]["geometry"]["coordinates"]
        return [(y, x) for x, y in coords], "road"
    except Exception:
        n = 50
        return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)], "straight"


@router.get("/api/route")
def route(from_lat: float, from_lng: float, to_lat: float, to_lng: float, fuel: str = "E10",
          corridor: float = 1.0, litres: float = 40, mpg: float = 45):
    if data.km(from_lat, from_lng, to_lat, to_lng) > 900:
        raise HTTPException(400, "That trip is too long.")
    line, kind = _route_line((from_lat, from_lng), (to_lat, to_lng))
    res = data.on_route(data.conn(), line, _fuel(fuel), max(0.2, min(corridor, 5)),
                        max(5, min(litres, 150)), max(10, min(mpg, 120)))
    data.bump(data.conn(), [s["id"] for s in res["stations"][:10]], "seen")
    step = max(1, len(line) // 150)
    return {**res, "route": kind, "line": [[round(p[0], 5), round(p[1], 5)] for p in line[::step]]}


POSTCODE = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?\s*(\d[A-Z]{2})?$", re.I)


@router.get("/api/geocode")
def geocode(q: str):
    q = q.strip()
    if not 2 <= len(q) <= 80:
        raise HTTPException(400, "Enter a postcode or place.")
    key = q.lower()
    if key in _geo_cache and _geo_cache[key][0] > time.time() - 86400:
        return _geo_cache[key][1]
    req, out = _http(), None
    try:
        if POSTCODE.match(q):
            full = " " in q.strip() or len(q.replace(" ", "")) > 4
            path = "postcodes" if full else "outcodes"
            r = req.get(f"https://api.postcodes.io/{path}/{q.replace(' ', '')}", headers=UA, timeout=10)
            if r.ok:
                d = r.json()["result"]
                out = {"lat": d["latitude"], "lng": d["longitude"], "label": d.get("postcode") or d.get("outcode")}
        if out is None:
            hits = suggest_places(q, None, None, req)
            if hits:
                out = {"lat": hits[0]["lat"], "lng": hits[0]["lng"], "label": hits[0]["label"]}
        if out is None:
            r = req.get("https://nominatim.openstreetmap.org/search", headers=UA, timeout=10,
                        params={"q": q, "format": "json", "limit": 1, "countrycodes": "gb"})
            if r.ok and r.json():
                d = r.json()[0]
                out = {"lat": float(d["lat"]), "lng": float(d["lon"]), "label": d["display_name"].split(",")[0]}
    except Exception:
        raise HTTPException(502, "Couldn't look that up just now. Try a postcode.")
    if out is None:
        raise HTTPException(404, "Couldn't find that. Try a postcode.")
    _geo_cache[key] = (time.time(), out)
    return out


_sug_cache: dict = {}
PHOTON = os.environ.get("PHOTON_URL", "https://photon.komoot.io/api/")
UK_BBOX = "-8.7,49.8,1.9,60.9"


def _label(p: dict) -> tuple[str, str]:
    """Photon properties -> (main line, sub line) like a maps app: 'Morrisons' / 'Clapham, London SW4 9...'."""
    name = p.get("name") or " ".join(x for x in (p.get("housenumber"), p.get("street")) if x)
    area = p.get("district") or p.get("locality") or p.get("city") or p.get("county") or ""
    street = p.get("street") if p.get("name") else ""
    sub = ", ".join(x for x in (street, area, p.get("postcode")) if x and x != name)
    return name or area, sub


def suggest_places(q: str, lat: float | None, lng: float | None, http=None) -> list:
    """Place suggestions as you type: shops, streets, towns and postcodes, nearest first when we know where you are."""
    q = q.strip()
    if not 2 <= len(q) <= 80:
        return []
    key = (q.lower(), round(lat or 0, 1), round(lng or 0, 1))
    hit = _sug_cache.get(key)
    if hit and hit[0] > time.time() - 86400:
        return hit[1]
    req = http or _http()
    out: list = []
    try:
        if POSTCODE.match(q):
            r = req.get(f"https://api.postcodes.io/postcodes/{q.replace(' ', '')}/autocomplete", headers=UA, timeout=6,
                        params={"limit": 5})
            pcs = (r.json().get("result") or []) if r.ok else []
            if pcs:
                b = req.post("https://api.postcodes.io/postcodes", json={"postcodes": pcs}, headers=UA, timeout=6)
                for item in (b.json().get("result") or []) if b.ok else []:
                    d = item.get("result")
                    if d:
                        out.append({"label": d["postcode"], "sub": d.get("admin_ward") or d.get("admin_district") or "",
                                    "lat": d["latitude"], "lng": d["longitude"]})
        if len(out) < 3:
            params = {"q": q, "limit": 8, "lang": "en", "bbox": UK_BBOX}
            if lat is not None and lng is not None:
                params.update(lat=round(lat, 3), lon=round(lng, 3), location_bias_scale=0.3, zoom=12)
            r = req.get(PHOTON, params=params, headers=UA, timeout=6)
            seen = {o["label"] + o["sub"] for o in out}
            for f in (r.json().get("features") or []) if r.ok else []:
                pr = f.get("properties") or {}
                if pr.get("countrycode", "GB").upper() != "GB":
                    continue
                main, sub = _label(pr)
                lng_, lat_ = f["geometry"]["coordinates"][:2]
                if main and main + sub not in seen:
                    seen.add(main + sub)
                    out.append({"label": main, "sub": sub, "lat": lat_, "lng": lng_})
        # "Morrisons Clapham": a shop name plus a place. Find the place, then the shop near it.
        words = q.split()
        first = words[0].lower() if words else ""
        if len(words) >= 2 and not any(o["label"].lower().startswith(first) for o in out):
            for k in range(len(words) - 1, 0, -1):
                what, where = " ".join(words[:k]), " ".join(words[k:])
                r = req.get(PHOTON, params={"q": where, "limit": 1, "lang": "en", "bbox": UK_BBOX}, headers=UA, timeout=6)
                fs = (r.json().get("features") or []) if r.ok else []
                if not fs:
                    continue
                plng, plat = fs[0]["geometry"]["coordinates"][:2]
                r = req.get(PHOTON, headers=UA, timeout=6, params={"q": what, "limit": 10, "lang": "en", "bbox": UK_BBOX,
                            "lat": plat, "lon": plng, "location_bias_scale": 0.1, "zoom": 14})
                near = []
                for f in (r.json().get("features") or []) if r.ok else []:
                    pr = f.get("properties") or {}
                    flng, flat = f["geometry"]["coordinates"][:2]
                    if pr.get("countrycode", "GB").upper() == "GB" and data.km(plat, plng, flat, flng) < 6:
                        main, sub = _label(pr)
                        near.append((data.km(plat, plng, flat, flng), {"label": main, "sub": sub, "lat": flat, "lng": flng}))
                if near:
                    merged, seen2 = [], set()
                    for o in [o for _, o in sorted(near, key=lambda x: x[0])] + out:
                        if o["label"] + o["sub"] not in seen2:
                            seen2.add(o["label"] + o["sub"]); merged.append(o)
                    out = merged
                    break
    except Exception:
        return out[:6]
    out = out[:6]
    _sug_cache[key] = (time.time(), out)
    if len(_sug_cache) > 5000:
        _sug_cache.clear()
    return out


@router.get("/api/suggest")
def suggest(q: str, request: Request, lat: float | None = None, lng: float | None = None):
    if _limited(request, "suggest", 600):
        return []
    return suggest_places(q, lat, lng)


# ---------------- alerts ----------------

class Sub(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: dict[str, str] = {}


def _check_sub(sub: Sub) -> None:
    """Browsers send a Web Push subscription; the phone apps send "fcm:<Firebase token>"."""
    web = sub.endpoint.startswith("https://") and "p256dh" in sub.keys and "auth" in sub.keys
    app = sub.endpoint.startswith("fcm:") and 20 < len(sub.endpoint) < 600
    if not (web or app):
        raise HTTPException(400, "Bad push subscription.")


class AlertIn(BaseModel):
    subscription: Sub
    station: str = Field(max_length=100)
    fuel: str
    kind: str = "any"          # any | drop | rise


@router.post("/api/alerts")
def add_alert(a: AlertIn):
    c = data.conn()
    if a.kind not in ("any", "drop", "rise"):
        raise HTTPException(400, "Bad alert type.")
    if not c.execute("SELECT 1 FROM stations WHERE node_id=?", (a.station,)).fetchone():
        raise HTTPException(404, "Station not found.")
    _check_sub(a.subscription)
    n = c.execute("SELECT COUNT(*) FROM alerts WHERE endpoint=?", (a.subscription.endpoint,)).fetchone()[0]
    if n >= MAX_ALERTS_PER_DEVICE:
        raise HTTPException(400, f"You can watch up to {MAX_ALERTS_PER_DEVICE} stations.")
    c.execute("""INSERT INTO alerts (endpoint,p256dh,auth,node_id,fuel,kind,created) VALUES (?,?,?,?,?,?,?)
                 ON CONFLICT(endpoint,node_id,fuel) DO UPDATE SET kind=excluded.kind, p256dh=excluded.p256dh,
                 auth=excluded.auth""",
              (a.subscription.endpoint, a.subscription.keys.get("p256dh", ""), a.subscription.keys.get("auth", ""),
               a.station, _fuel(a.fuel), a.kind, time.time()))
    data.bump(c, [a.station], "watch")
    return {"ok": True}


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=1000)


@router.post("/api/alerts/list")
def list_alerts(e: Endpoint):
    rows = data.conn().execute("""SELECT a.node_id, a.fuel, a.kind, s.name, s.brand, s.address, s.lat, s.lng, p.price
                                  FROM alerts a LEFT JOIN stations s ON s.node_id=a.node_id
                                  LEFT JOIN prices p ON p.node_id=a.node_id AND p.fuel=a.fuel
                                  WHERE a.endpoint=? ORDER BY a.created""", (e.endpoint,)).fetchall()
    return [dict(r) for r in rows]


class DelIn(BaseModel):
    endpoint: str = Field(max_length=1000)
    station: str
    fuel: str


@router.post("/api/alerts/delete")
def del_alert(d: DelIn):
    data.conn().execute("DELETE FROM alerts WHERE endpoint=? AND node_id=? AND fuel=?", (d.endpoint, d.station, d.fuel))
    return {"ok": True}


@router.get("/api/history")
def history(station: str, fuel: str = "E10", days: int = 14):
    rows = data.conn().execute("SELECT old, new, ts FROM changes WHERE node_id=? AND fuel=? AND ts>? ORDER BY ts",
                               (station, _fuel(fuel), time.time() - max(1, min(days, 90)) * 86400)).fetchall()
    return [dict(r) for r in rows]


@router.get("/api/export")
def export(key: str = "", day: str = ""):
    """Owner-only download of one day's prices for every pump (STATUS_KEY from .env)."""
    import hmac
    want = os.environ.get("STATUS_KEY")
    if not want or not hmac.compare_digest(key, want):
        raise HTTPException(404, "Not found.")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        day = data.uk_day()
    f = data.archive_dir() / f"{day}.csv.gz"
    if day == data.uk_day() or not f.exists():          # today (or a missing file): build it now
        f = data.write_daily_csv(data.conn(), day, data.archive_dir())
    return FileResponse(f, media_type="application/gzip", filename=f"fuel-prices-{day}.csv.gz",
                        headers={"Cache-Control": "no-store"})


@router.get("/api/week")
def week(station: str, fuel: str = "E10"):
    return data.week(data.conn(), station, _fuel(fuel))


@router.get("/api/weekday")
def weekday(lat: float, lng: float, fuel: str = "E10", radius: float = 5):
    return data.best_weekday(data.conn(), lat, lng, _fuel(fuel), max(1, min(radius, 25))) or {"ready": False}


# ---------------- forecourt owners (FillScout for forecourts) ----------------

from . import forecourt  # noqa: E402


def _fc_conn(demo: int):
    c = data.conn()
    if demo or not c.execute("SELECT 1 FROM prices LIMIT 1").fetchone():
        return forecourt.demo_conn(), True
    return c, False


@router.get("/forecourt")
def forecourt_page():
    return FileResponse(STATIC / "forecourt.html", headers={"Cache-Control": "no-cache"})


@router.get("/api/fc/find")
def fc_find(q: str = "", lat: float | None = None, lng: float | None = None, demo: int = 0):
    c, is_demo = _fc_conn(demo)
    return {"demo": is_demo, "stations": forecourt.find(c, q, lat, lng)}


@router.get("/api/fc/rivals")
def fc_rivals(station: str, radius: float = 2, n: int = 8, fuel: str = "E10", demo: int = 0):
    c, is_demo = _fc_conn(demo)
    r = forecourt.rivals(c, station, max(0.5, min(radius, 10)), max(2, min(n, 15)))
    if not r:
        raise HTTPException(404, "Forecourt not found.")
    r["trend"] = forecourt.trend(c, station, [x["id"] for x in r["rivals"]], _fuel(fuel))
    r["demand"] = data.demand(c, [station] + [x["id"] for x in r["rivals"]])
    r["demo"] = is_demo
    return r


class BulkAlert(BaseModel):
    subscription: Sub
    stations: list[str] = Field(max_length=15)
    fuel: str


@router.post("/api/fc/watch")
def fc_watch(a: BulkAlert):
    """Watch every rival at once: one push per rival price move."""
    c = data.conn()
    ok = 0
    for s in a.stations:
        if c.execute("SELECT 1 FROM stations WHERE node_id=?", (s,)).fetchone():
            c.execute("""INSERT INTO alerts (endpoint,p256dh,auth,node_id,fuel,kind,created) VALUES (?,?,?,?,?,?,?)
                         ON CONFLICT(endpoint,node_id,fuel) DO NOTHING""",
                      (a.subscription.endpoint, a.subscription.keys.get("p256dh", ""), a.subscription.keys.get("auth", ""),
                       s, _fuel(a.fuel), "any", time.time()))
            ok += 1
    return {"watching": ok}


class Interest(BaseModel):
    email: str = Field(min_length=5, max_length=200)
    name: str = Field(default="", max_length=100)
    forecourt: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=1000)


@router.post("/api/fc/interest")
def fc_interest(i: Interest):
    """'Start my free month' on the forecourt page: store the lead and ping the owner."""
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", i.email.strip()):
        raise HTTPException(400, "Please enter a valid email.")
    c = data.conn()
    recent = c.execute("SELECT COUNT(*) FROM fc_interest WHERE ts>?", (time.time() - 3600,)).fetchone()[0]
    if recent > 30:
        raise HTTPException(429, "Too many requests. Try again later.")
    c.execute("INSERT INTO fc_interest (email,name,forecourt,phone,note,ts) VALUES (?,?,?,?,?,?)",
              (i.email.strip(), i.name.strip(), i.forecourt.strip(), i.phone.strip(), i.note.strip(), time.time()))
    try:
        from ..watchdog import notify_owner
        notify_owner("⛽ FillScout lead", f"{i.forecourt or 'A forecourt'}: {i.name} {i.email} {i.phone}".strip())
    except Exception:
        pass
    return {"ok": True}


# ---------------- driver signals + reports ----------------

_rate: dict = {}


def _limited(request, key: str, per_hour: int) -> bool:
    ip = (request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "") or "?")
    k = (key, ip)
    now = time.time()
    hits = [t for t in _rate.get(k, []) if t > now - 3600]
    hits.append(now)
    _rate[k] = hits[-200:]
    return len(hits) > per_hour


class Tap(BaseModel):
    station: str = Field(max_length=100)
    kind: str = "directions"


@router.post("/api/tap")
def tap(t: Tap, request: Request):
    if t.kind == "directions" and not _limited(request, "tap", 60):
        c = data.conn()
        if c.execute("SELECT 1 FROM stations WHERE node_id=?", (t.station,)).fetchone():
            data.bump(c, [t.station], "directions")
    return {"ok": True}


class Report(BaseModel):
    kind: str                      # wrong | missing
    station: str = Field(default="", max_length=100)
    name: str = Field(default="", max_length=120)
    fuel: str = "E10"
    price: float | None = Field(default=None, ge=80, le=300)
    note: str = Field(default="", max_length=300)
    lat: float | None = None
    lng: float | None = None


@router.post("/api/report")
def report(r: Report, request: Request):
    if r.kind not in ("wrong", "missing"):
        raise HTTPException(400, "Bad report.")
    if r.kind == "wrong" and not r.station:
        raise HTTPException(400, "Which station?")
    if r.kind == "missing" and len(r.name.strip()) < 3:
        raise HTTPException(400, "Tell us the station's name and road.")
    if _limited(request, "report", 10):
        raise HTTPException(429, "Thanks, that's plenty for now.")
    data.conn().execute("""INSERT INTO reports (node_id,name,fuel,price,kind,note,lat,lng,ts) VALUES (?,?,?,?,?,?,?,?,?)""",
                        (r.station or None, r.name.strip(), _fuel(r.fuel), r.price, r.kind, r.note.strip(),
                         r.lat, r.lng, time.time()))
    return {"ok": True}


# ---------------- my car: plate lookup + MOT reminder ----------------

class Plate(BaseModel):
    reg: str = Field(max_length=12)


@router.post("/api/vehicle")
def vehicle_lookup(p: Plate, request: Request):
    """Plate in, car details out. POST so the plate never sits in a URL or access log; not stored."""
    from . import vehicle
    if _limited(request, "vehicle", 20):
        raise HTTPException(429, "That's a lot of lookups. Try again in an hour.")
    try:
        return vehicle.lookup(p.reg)
    except vehicle.LookupError_ as e:
        raise HTTPException(e.status, str(e))


class MotIn(BaseModel):
    subscription: Sub
    due: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    label: str = Field(default="", max_length=40)


@router.post("/api/mot-reminder")
def mot_reminder(m: MotIn):
    _check_sub(m.subscription)
    label = re.sub(r"[^\w \-]", "", m.label).strip()
    data.conn().execute("""INSERT INTO mot_reminders (endpoint,p256dh,auth,due,label,created) VALUES (?,?,?,?,?,?)
                           ON CONFLICT(endpoint) DO UPDATE SET due=excluded.due, label=excluded.label,
                           p256dh=excluded.p256dh, auth=excluded.auth, sent30=0, sent7=0""",
                        (m.subscription.endpoint, m.subscription.keys.get("p256dh", ""),
                         m.subscription.keys.get("auth", ""), m.due, label or None, time.time()))
    return {"ok": True}


@router.post("/api/mot-reminder/get")
def mot_reminder_get(e: Endpoint):
    r = data.conn().execute("SELECT due, label FROM mot_reminders WHERE endpoint=?", (e.endpoint,)).fetchone()
    return dict(r) if r else {}


@router.post("/api/mot-reminder/delete")
def mot_reminder_delete(e: Endpoint):
    data.conn().execute("DELETE FROM mot_reminders WHERE endpoint=?", (e.endpoint,))
    return {"ok": True}


# ---------------- town pages + SEO ----------------

@router.get("/petrol-prices")
def prices_index_noslash():
    return RedirectResponse("petrol-prices/", status_code=301)


@router.get("/petrol-prices/", response_class=HTMLResponse)
def prices_index():
    from . import pages
    return HTMLResponse(pages.render_index(data.conn()), headers={"Cache-Control": "public, max-age=900"})


@router.get("/petrol-prices/{slug}", response_class=HTMLResponse)
def prices_place(slug: str):
    from . import pages
    page = pages.render_place(data.conn(), slug.lower())
    if page is None:
        raise HTTPException(404, "We don't have a page for that place.")
    return HTMLResponse(page, headers={"Cache-Control": "public, max-age=900"})


@router.get("/sitemap.xml")
def sitemap():
    from . import pages
    return Response(pages.sitemap(data.conn()), media_type="application/xml",
                    headers={"Cache-Control": "public, max-age=3600"})


@router.get("/llms.txt")
def llms_txt():
    return FileResponse(STATIC / "llms.txt", media_type="text/plain; charset=utf-8",
                        headers={"Cache-Control": "public, max-age=3600"})


@router.get("/robots.txt")
def robots():
    from . import pages
    return Response(pages.robots(), media_type="text/plain")


# ---------------- dashboard ----------------

_area_cache: dict = {}


def area_name(lat: float, lng: float, http=None) -> str | None:
    """Postcode district of where you are (not of the nearest forecourt), e.g. 'Clapham (SW4)'."""
    key = (round(lat, 3), round(lng, 3))
    if key in _area_cache:
        return _area_cache[key]
    name = None
    try:
        r = (http or _http()).get("https://api.postcodes.io/postcodes", headers=UA, timeout=5,
                                  params={"lon": lng, "lat": lat, "limit": 1, "radius": 1000})
        res = (r.json().get("result") or []) if r.ok else []
        if res:
            from .pages import LONDON
            out = res[0]["outcode"]
            name = f"{LONDON[out]} ({out})" if out in LONDON else out
    except Exception:
        return None
    if len(_area_cache) > 20000:
        _area_cache.clear()
    _area_cache[key] = name
    return name


@router.get("/api/dashboard")
def dashboard(lat: float | None = None, lng: float | None = None, radius: float = 1):
    d = data.averages(data.conn(), lat, lng, max(0.5, min(radius, 15)))
    if d.get("local") and lat is not None and lng is not None:
        d["local"]["area"] = area_name(lat, lng) or d["local"]["area"]
    return d


class Favs(BaseModel):
    ids: list[str] = Field(default=[], max_length=30)
    fuel: str = "E10"


@router.post("/api/favourites")
def favourites(f: Favs):
    return {"stations": data.favourites(data.conn(), f.ids, _fuel(f.fuel))}
