"""Facilities, opening hours and 'vs local average' from the government forecourt data."""
import datetime as dt
import os, tempfile
from zoneinfo import ZoneInfo

os.environ.setdefault("SNAGD_DB", os.path.join(tempfile.mkdtemp(), "snagd.db"))
os.environ.setdefault("FUEL_DB", os.path.join(tempfile.mkdtemp(), "fuel.db"))

from snagd.fuel import data  # noqa: E402

AMEN = {"fuel_and_energy_services": {"adblue_pumps": False, "adblue_packaged": True, "lpg_pumps": False},
        "vehicle_services": {"car_wash": True}, "air_pump_or_screenwash": True, "water_filling": False,
        "customer_toilets": True}
HOURS = {"usual_days": {d: {"open_time": "06:00:00", "close_time": "22:00:00", "is_24_hours": False}
                        for d in data.HDAYS}}


def test_amenity_tags():
    assert data.amenity_tags(AMEN) == ["WC", "AdBlue", "Car wash", "Air"]
    assert data.amenity_tags(["toilet", "car_wash"]) == ["WC", "Car wash"]       # plain list form
    assert data.amenity_tags(None) == []
    assert "EV charging" not in data.amenity_tags({"reverse_vending": True, "lever": True})


def test_hours():
    h = data.opening_hours(HOURS)
    assert h["monday"] == ["06:00", "22:00"]
    uk = ZoneInfo("Europe/London")
    assert data.hours_now(h, dt.datetime(2026, 12, 14, 12, 0, tzinfo=uk)) == {"open24": False, "open_now": True,
                                                                              "today": "06:00–22:00"}
    assert data.hours_now(h, dt.datetime(2026, 12, 14, 23, 0, tzinfo=uk))["open_now"] is False
    all24 = {"usual_days": {d: {"is_24_hours": True} for d in data.HDAYS}}
    assert data.hours_now(data.opening_hours(all24))["open24"] is True
    unknown = {"usual_days": {d: {"open_time": "00:00:00", "close_time": "00:00:00", "is_24_hours": False}
                              for d in data.HDAYS}}
    assert data.opening_hours(unknown) is None and data.hours_now(None) == {}
    late = data.opening_hours({"usual_days": {d: {"open_time": "06:00", "close_time": "01:00"} for d in data.HDAYS}})
    assert data.hours_now(late, dt.datetime(2026, 12, 14, 0, 30, tzinfo=uk))["open_now"] is True


def test_nearby_has_facilities_and_local_average():
    from tests.test_fuel import STATIONS, prices
    c = data.conn(os.path.join(tempfile.mkdtemp(), "f.db"))
    st = [dict(s) for s in STATIONS]
    st[0] = {**st[0], "amenities": AMEN, "opening_times": HOURS}
    data.store_stations(c, st)
    data.store_prices(c, prices() + [{"node_id": "cheap", "fuel_prices": []}])
    res = data.nearby(c, 51.4625, -0.138, "E10", 10)
    first = next(s for s in res["stations"] if s["id"] == st[0]["node_id"])
    assert first["facilities"] == ["WC", "AdBlue", "Car wash", "Air"] and first["today"] == "06:00–22:00"
    assert res["local_avg"] and all(s["vs_avg"] is not None for s in res["stations"])
    assert round(sum(s["vs_avg"] for s in res["stations"]), 0) == 0 or len(res["stations"]) < res["local_n"]


def test_silly_prices_dropped():
    from tests.test_fuel import STATIONS, prices
    c = data.conn(os.path.join(tempfile.mkdtemp(), "f.db"))
    data.store_stations(c, STATIONS)
    data.store_prices(c, prices())
    c.execute("UPDATE prices SET price=300.9 WHERE node_id='near'")
    ids = [s["id"] for s in data.nearby(c, 51.4625, -0.138, "E10", 10)["stations"]]
    assert "near" not in ids


def test_shop_name():
    assert data.shop_name("Shell Little Waitrose Battersea", "SHELL") == "Little Waitrose"
    assert data.shop_name("Asda Clapham Express Petrol", "ASDA") == "Asda"
    assert data.shop_name("Texaco Asda Express Tooting", "TEXACO") == "Asda Express"
    assert data.shop_name("BP M&S Food Vauxhall", "BP") == "M&S Food"
    assert data.shop_name("Esso Sparkford", "ESSO") is None          # 'spar' inside a word doesn't count
    assert data.shop_name("Tesco Extra Brixton", "TESCO", True) == "Tesco"
    assert data.shop_name("Brixton Hill", "SAINSBURY'S", True) == "Sainsbury's"
    assert data.shop_name("Kennington Service Station", "ESSO") is None
