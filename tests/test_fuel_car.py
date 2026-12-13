"""FillScout "My car": plate lookup, mpg estimate, MOT reminders, phone-app push, CORS."""
import os, tempfile

os.environ.setdefault("SNAGD_DB", os.path.join(tempfile.mkdtemp(), "snagd.db"))
os.environ.setdefault("FUEL_DB", os.path.join(tempfile.mkdtemp(), "fuel.db"))

import pytest  # noqa: E402

from snagd.fuel import data, vehicle  # noqa: E402

DVLA = {"registrationNumber": "AB19CDE", "make": "FORD", "colour": "BLUE", "yearOfManufacture": 2019,
        "fuelType": "PETROL", "engineCapacity": 998, "co2Emissions": 117, "motStatus": "Valid",
        "motExpiryDate": "2027-03-14", "taxStatus": "Taxed", "taxDueDate": "2027-06-01"}


def test_clean_reg():
    assert vehicle.clean_reg(" ab19 cde ") == "AB19CDE"
    with pytest.raises(vehicle.LookupError_):
        vehicle.clean_reg("!")


def test_mpg_estimate():
    mpg, how = vehicle.estimate_mpg("petrol", 117, 998, 2019)
    assert 45 <= mpg <= 52 and "CO2" in how                 # ~55 official, ~50 real
    d, _ = vehicle.estimate_mpg("diesel", 117, 1500, 2015)
    assert d > mpg                                          # same CO2, diesel goes further per litre
    assert vehicle.estimate_mpg("petrol", 30, 1800, 2021)[1].startswith("a rough")   # plug-in hybrid: use engine size
    assert vehicle.estimate_mpg("electric", 0, None, 2022) == (None, "")
    assert vehicle.estimate_mpg("petrol", None, None, 1998) == (None, "")


def test_summarise():
    s = vehicle.summarise("AB19CDE", DVLA, "Fiesta")
    assert s["make"] == "Ford" and s["model"] == "Fiesta" and s["fuel"] == "E10" and not s["e10_check"]
    assert s["mot_due"] == "2027-03-14" and s["tax_status"] == "Taxed"
    old = vehicle.summarise("X", {**DVLA, "yearOfManufacture": 2006, "co2Emissions": None})
    assert old["e10_check"] and old["mpg"]
    ev = vehicle.summarise("X", {**DVLA, "fuelType": "ELECTRICITY", "co2Emissions": 0})
    assert ev["kind"] == "electric" and ev["fuel"] is None and ev["mpg"] is None
    assert vehicle.summarise("X", {**DVLA, "fuelType": "HYBRID ELECTRIC"})["fuel"] == "E10"
    assert vehicle.summarise("X", {**DVLA, "fuelType": "DIESEL"})["fuel"] == "B7_STANDARD"


def _client(monkeypatch):
    from fastapi.testclient import TestClient
    from snagd.webapi import app
    c = data.conn(os.path.join(tempfile.mkdtemp(), "f.db"))
    monkeypatch.setattr(data, "conn", lambda path=None: c)
    return TestClient(app), c


def test_vehicle_api(monkeypatch):
    t, _ = _client(monkeypatch)
    vehicle._cache.clear()
    monkeypatch.delenv("DVLA_API_KEY", raising=False)
    assert t.post("/fuel/api/vehicle", json={"reg": "AB19CDE"}).status_code == 503
    assert t.get("/fuel/api/status").json()["plate_lookup"] is False
    calls = []
    monkeypatch.setenv("DVLA_API_KEY", "k")
    monkeypatch.setattr(vehicle, "_dvla", lambda reg: calls.append(reg) or DVLA)
    r = t.post("/fuel/api/vehicle", json={"reg": "ab19 cde"}).json()
    assert r["make"] == "Ford" and r["fuel"] == "E10" and r["mpg"]
    t.post("/fuel/api/vehicle", json={"reg": "AB19CDE"})
    assert calls == ["AB19CDE"]                              # second lookup served from memory
    def nf(reg):
        raise vehicle.LookupError_(404, "We couldn't find that number plate.")
    monkeypatch.setattr(vehicle, "_dvla", nf)
    assert t.post("/fuel/api/vehicle", json={"reg": "ZZ99ZZZ"}).status_code == 404


def test_mot_reminder_flow(monkeypatch):
    t, c = _client(monkeypatch)
    web = {"endpoint": "https://push.example/a", "keys": {"p256dh": "k", "auth": "a"}}
    app = {"endpoint": "fcm:" + "t" * 40, "keys": {}}
    assert t.post("/fuel/api/mot-reminder", json={"subscription": web, "due": "2027-01-10", "label": "Ford Fiesta"}).json()["ok"]
    assert t.post("/fuel/api/mot-reminder", json={"subscription": app, "due": "2027-02-20"}).json()["ok"]
    assert t.post("/fuel/api/mot-reminder", json={"subscription": {"endpoint": "junk"}, "due": "2027-02-20"}).status_code == 400
    assert t.post("/fuel/api/mot-reminder/get", json={"endpoint": web["endpoint"]}).json()["due"] == "2027-01-10"
    sent = []
    push = lambda sub, p: sent.append((sub["endpoint"], p["title"])) or 201
    assert data.mot_reminders(c, "2026-12-01", push) == 0            # 40 days out: nothing yet
    assert data.mot_reminders(c, "2026-12-12", push) == 1            # 29 days: first nudge
    assert data.mot_reminders(c, "2026-12-13", push) == 0            # not twice
    assert data.mot_reminders(c, "2027-01-04", push) == 1            # 6 days: second nudge
    assert sent[0] == (web["endpoint"], "MOT due in 29 days")
    assert data.mot_reminders(c, "2027-01-25", push) == 1            # phone app's turn (26 days)
    assert sent[-1][0].startswith("fcm:")
    data.mot_reminders(c, "2027-01-11", push)                        # past due: dropped
    assert t.post("/fuel/api/mot-reminder/get", json={"endpoint": web["endpoint"]}).json() == {}
    t.post("/fuel/api/mot-reminder/delete", json={"endpoint": app["endpoint"]})
    assert c.execute("SELECT COUNT(*) FROM mot_reminders").fetchone()[0] == 0


def test_app_alerts_use_fcm(monkeypatch):
    t, c = _client(monkeypatch)
    from tests.test_fuel import STATIONS, prices
    data.store_stations(c, STATIONS)
    data.store_prices(c, prices())
    app = {"endpoint": "fcm:" + "x" * 40, "keys": {}}
    assert t.post("/fuel/api/alerts", json={"subscription": app, "station": "near", "fuel": "E10"}).json() == {"ok": True}
    got = []
    from snagd.fuel import fcm
    monkeypatch.setattr(fcm, "send", lambda tok, p: got.append(tok) or 404)
    changes = data.store_prices(c, prices(near=150.9))
    data.notify_changes(c, changes)                                  # real push path routes fcm: tokens to Firebase
    assert got == ["x" * 40]
    assert c.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0   # dead token removed


def test_fcm_skips_without_account(monkeypatch):
    from snagd.fuel import fcm
    monkeypatch.delenv("FCM_SERVICE_ACCOUNT", raising=False)
    assert fcm.send("tok", {"title": "x"}) == 0


def test_fcm_signs_and_sends(monkeypatch, tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from snagd.fuel import fcm
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    sa = tmp_path / "sa.json"
    sa.write_text(__import__("json").dumps({"client_email": "x@p.iam", "private_key": pem, "project_id": "fillscout"}))
    monkeypatch.setenv("FCM_SERVICE_ACCOUNT", str(sa))
    fcm._tok.clear()

    class R:
        def __init__(self, code, j=None, text=""):
            self.status_code, self._j, self.text = code, j or {}, text
        def json(self): return self._j
        def raise_for_status(self): pass

    class H:
        posts = []
        def post(self, url, **kw):
            self.posts.append((url, kw))
            if "oauth2" in url:
                return R(200, {"access_token": "AT"})
            return R(200) if kw["json"]["message"]["token"] == "good" else R(404, text="UNREGISTERED")
    h = H()
    assert fcm.send("good", {"title": "Price down", "body": "b", "url": "/fuel/"}, http=h) == 201
    assert fcm.send("dead", {"title": "x"}, http=h) == 404
    assert h.posts[1][0].endswith("/projects/fillscout/messages:send")
    assert h.posts[1][1]["headers"]["Authorization"] == "Bearer AT"
    assert sum("oauth2" in u for u, _ in h.posts) == 1                 # token cached


def test_cors_for_phone_apps_and_privacy(monkeypatch):
    t, _ = _client(monkeypatch)
    r = t.options("/fuel/api/near", headers={"Origin": "capacitor://localhost", "Access-Control-Request-Method": "GET"})
    assert r.headers.get("access-control-allow-origin") == "capacitor://localhost"
    r = t.options("/fuel/api/near", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in r.headers
    assert "number plate" in t.get("/fuel/privacy").text


def test_town_pages(monkeypatch):
    t, c = _client(monkeypatch)
    from tests.test_fuel import STATIONS, prices
    from snagd.fuel import pages
    extra = [{"node_id": f"cr{i}", "trading_name": f"CROYDON {i}", "brand_name": "BP",
              "location": {"address_line_1": "HIGH ST", "city": "CROYDON", "postcode": "CR0 1AA",
                           "latitude": 51.372 + i / 1000, "longitude": -0.10}} for i in range(2)]
    data.store_stations(c, STATIONS + extra)
    data.store_prices(c, prices() + [{"node_id": "cr0", "fuel_prices": [{"fuel_type": "E10", "price": 144.9}]}])
    pages._cache.clear()
    pl = pages.places(c)
    assert "clapham-sw4" in pl and "brixton-sw2" in pl and "croydon" in pl
    r = t.get("/fuel/petrol-prices/croydon")
    assert r.status_code == 200 and "Cheapest petrol and diesel in Croydon" in r.text and "144.9p" in r.text
    assert 'rel="canonical" href="https://fillscout.co.uk/petrol-prices/croydon"' in r.text
    assert "Clapham (SW4)" in t.get("/fuel/petrol-prices/").text
    assert t.get("/fuel/petrol-prices/nowhere").status_code == 404
    assert t.get("/fuel/petrol-prices", follow_redirects=False).headers["location"] == "petrol-prices/"
    sm = t.get("/fuel/sitemap.xml").text
    assert "https://fillscout.co.uk/petrol-prices/clapham-sw4" in sm
    assert "Sitemap: https://fillscout.co.uk/sitemap.xml" in t.get("/fuel/robots.txt").text
    monkeypatch.setenv("FUEL_HOSTS", "fillscout.co.uk")
    assert "Croydon" in t.get("/petrol-prices/croydon", headers={"host": "fillscout.co.uk"}).text
    assert "Sitemap" in t.get("/robots.txt", headers={"host": "fillscout.co.uk"}).text


def test_suggest_places(monkeypatch):
    from snagd.fuel import api as fa
    fa._sug_cache.clear()

    class R:
        def __init__(self, j): self.ok, self._j = True, j
        def json(self): return self._j

    class H:
        calls = []
        def get(self, url, params=None, **kw):
            self.calls.append((url, params))
            return R({"features": [
                {"properties": {"name": "Morrisons", "street": "Clapham Road", "district": "Stockwell", "postcode": "SW9 0LQ",
                                "countrycode": "GB"}, "geometry": {"coordinates": [-0.12, 51.47]}},
                {"properties": {"name": "Morrisons", "city": "Calais", "countrycode": "FR"}, "geometry": {"coordinates": [1.8, 50.9]}}]})
    h = H()
    out = fa.suggest_places("Morrisons Clapham", 51.46, -0.14, h)
    assert out == [{"label": "Morrisons", "sub": "Clapham Road, Stockwell, SW9 0LQ", "lat": 51.47, "lng": -0.12}]
    assert h.calls[0][1]["lat"] == 51.46 and h.calls[0][1]["bbox"]
    assert fa.suggest_places("x", None, None, h) == []


def test_suggest_shop_near_place():
    from snagd.fuel import api as fa
    fa._sug_cache.clear()

    class R:
        def __init__(self, j): self.ok, self._j = True, j
        def json(self): return self._j
    F = lambda name, lat, lng, **kw: {"properties": {"name": name, "countrycode": "GB", **kw}, "geometry": {"coordinates": [lng, lat]}}

    class H:
        def get(self, url, params=None, **kw):
            q = params["q"]
            if q == "Morrisons Clapham":
                return R({"features": [F("Morrison Street", 51.468, -0.157, district="Clapham Junction")]})
            if q == "Clapham":
                return R({"features": [F("Clapham", 51.462, -0.138)]})
            if q == "Morrisons":
                return R({"features": [F("Morrisons", 51.60, -0.30, district="Far"),
                                       F("Morrisons", 51.47, -0.12, district="Stockwell")]})
            return R({"features": []})
    out = fa.suggest_places("Morrisons Clapham", None, None, H())
    assert out[0]["sub"] == "Stockwell" and all(o["sub"] != "Far" for o in out)


def test_dashboard_and_favourites(monkeypatch):
    t, c = _client(monkeypatch)
    from snagd.fuel import api as fa
    monkeypatch.setattr(fa, "area_name", lambda lat, lng, http=None: None)     # no network in tests
    from tests.test_fuel import STATIONS, prices
    data.store_stations(c, STATIONS)
    data.store_prices(c, prices())
    # pretend yesterday everything was 2p dearer (needs >50 stations for a national figure, so check local + favs)
    yday = (__import__("datetime").date.fromisoformat(data.uk_day()) - __import__("datetime").timedelta(days=1)).isoformat()
    c.execute("INSERT INTO daily (day,node_id,fuel,open,close,low,high) VALUES (?,?,?,?,?,?,?)",
              (yday, "near", "E10", 154.9, 154.9, 154.9, 154.9))
    d = t.get("/fuel/api/dashboard?lat=51.4625&lng=-0.138").json()
    assert d["national"]["E10"]["avg"] == round((152.9 + 148.9 + 146.9) / 3, 1)
    assert d["local"]["radius_mi"] == 10.0          # only 2 forecourts within 5 miles here, so it widened
    loc = d["local"]["fuels"]["E10"]
    assert loc["n"] == 3 and loc["cheapest"]["id"] == "far" and d["local"]["area"] == "SW4"
    f = t.post("/fuel/api/favourites", json={"ids": ["near", "nope"], "fuel": "E10"}).json()["stations"]
    assert len(f) == 1 and f[0]["price"] == 152.9 and f[0]["vs_yesterday"] == -2.0
    assert "local" in t.get("/fuel/api/dashboard").json() and t.get("/fuel/api/dashboard").json()["local"] is None


def test_area_name_uses_your_postcode():
    from snagd.fuel import api as fa
    fa._area_cache.clear()

    class R:
        ok = True
        def __init__(self, j): self._j = j
        def json(self): return self._j

    class H:
        def get(self, url, params=None, **kw):
            return R({"result": [{"outcode": "SW4"}]} if params["lat"] > 51.46 else {"result": [{"outcode": "SW8"}]})
    assert fa.area_name(51.4625, -0.138, H()) == "Clapham (SW4)"
