"""FillScout MCP connector: handshake, tool list, tool calls, errors, root-domain URL."""
import os, tempfile

os.environ.setdefault("SNAGD_DB", os.path.join(tempfile.mkdtemp(), "snagd.db"))
os.environ.setdefault("FUEL_DB", os.path.join(tempfile.mkdtemp(), "fuel.db"))

from snagd.fuel import data  # noqa: E402


def _client(monkeypatch):
    from fastapi.testclient import TestClient
    from snagd.webapi import app
    from snagd.fuel import api as fa
    from tests.test_fuel import STATIONS, prices
    c = data.conn(os.path.join(tempfile.mkdtemp(), "f.db"))
    data.store_stations(c, STATIONS)
    data.store_prices(c, prices())
    monkeypatch.setattr(data, "conn", lambda path=None: c)
    places = {"sw4 6qe": {"lat": 51.4625, "lng": -0.138, "label": "SW4 6QE"},
              "brighton": {"lat": 50.8225, "lng": -0.1372, "label": "Brighton"}}

    def geo(q):
        from fastapi import HTTPException
        if q.lower() not in places:
            raise HTTPException(404, "Couldn't find that. Try a postcode.")
        return places[q.lower()]
    monkeypatch.setattr(fa, "geocode", geo)
    monkeypatch.setattr(fa, "_route_line", lambda a, b: ([a, (51.40, -0.13), b], "road"))
    monkeypatch.setattr(fa, "area_name", lambda lat, lng, http=None: "Clapham (SW4)")
    return TestClient(app), c


def rpc(t, method, params=None, mid=1, url="/fuel/mcp", **kw):
    return t.post(url, json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}, **kw)


def test_handshake_and_tools(monkeypatch):
    t, _ = _client(monkeypatch)
    r = rpc(t, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x"}}).json()
    assert r["result"]["protocolVersion"] == "2025-06-18" and r["result"]["capabilities"]["tools"]
    assert rpc(t, "initialize", {"protocolVersion": "1999-01-01"}).json()["result"]["protocolVersion"] in (
        "2025-06-18", "2025-11-25")
    assert t.post("/fuel/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    names = [x["name"] for x in rpc(t, "tools/list").json()["result"]["tools"]]
    assert names == ["find_cheapest_fuel", "cheapest_fuel_on_route", "fuel_prices_in_area", "station_price_history"]
    assert rpc(t, "nope").json()["error"]["code"] == -32601
    assert t.get("/fuel/mcp").status_code == 405


def test_find_cheapest(monkeypatch):
    t, _ = _client(monkeypatch)
    r = rpc(t, "tools/call", {"name": "find_cheapest_fuel", "arguments": {"location": "SW4 6QE", "radius_miles": 10}}).json()
    res = r["result"]
    assert not res.get("isError")
    sc = res["structuredContent"]
    assert sc["fuel"] == "Petrol" and sc["ranked_by_total_fill_up_cost"]
    top = sc["ranked_by_total_fill_up_cost"][0]
    assert {"station_id", "price_pence", "fill_up_cost_gbp", "worth_the_drive", "directions"} <= set(top)
    assert res["content"][0]["text"].startswith("Best fill-up near SW4 6QE")


def test_route_area_history_and_errors(monkeypatch):
    t, _ = _client(monkeypatch)
    r = rpc(t, "tools/call", {"name": "cheapest_fuel_on_route",
                              "arguments": {"start": "SW4 6QE", "destination": "Brighton", "fuel": "petrol",
                                            "max_detour_miles": 5}}).json()["result"]["structuredContent"]
    assert r["from"] == "SW4 6QE" and r["cheapest_stops"] and "waypoints=" in r["cheapest_stops"][0]["add_as_stop"]
    a = rpc(t, "tools/call", {"name": "fuel_prices_in_area", "arguments": {"location": "SW4 6QE"}}).json()
    a = a["result"]["structuredContent"]
    assert a["area"] == "Clapham (SW4)" and "Petrol" in a["uk_average"]
    sid = r["cheapest_stops"][0]["station_id"]
    h = rpc(t, "tools/call", {"name": "station_price_history", "arguments": {"station_id": sid}}).json()
    assert len(h["result"]["structuredContent"]["last_7_days"]) == 7
    bad = rpc(t, "tools/call", {"name": "find_cheapest_fuel", "arguments": {"location": "Narnia"}}).json()["result"]
    assert bad["isError"] and "Narnia" in bad["content"][0]["text"]
    bad = rpc(t, "tools/call", {"name": "find_cheapest_fuel", "arguments": {"location": "SW4 6QE", "fuel": "jet"}}).json()
    assert bad["result"]["isError"]
    assert rpc(t, "tools/call", {"name": "missing"}).json()["error"]["code"] == -32602


def test_root_domain_and_llms_txt(monkeypatch):
    t, _ = _client(monkeypatch)
    r = rpc(t, "tools/list", url="/mcp", headers={"host": "fillscout.co.uk"})
    assert r.status_code == 200 and r.json()["result"]["tools"]
    txt = t.get("/llms.txt", headers={"host": "fillscout.co.uk"}).text
    assert "https://fillscout.co.uk/mcp" in txt
    assert t.post("/fuel/mcp", content=b"not json").status_code == 400
