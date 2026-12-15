"""FillScout connector for AI assistants (Model Context Protocol, Streamable HTTP, stateless).

URL: https://fillscout.co.uk/mcp   (also /fuel/mcp)
No account or key needed. Each POST is one JSON-RPC message (or a batch) and gets a JSON reply;
there are no sessions and no server-to-client streams, which the spec allows.

Tools
  find_cheapest_fuel        cheapest fill-up near a place, counting the fuel used to get there
  cheapest_fuel_on_route    best stop between two places, with the detour costed
  fuel_prices_in_area       local average vs UK average, cheapest nearby, cheapest weekday
  station_price_history     the last 7 days at one forecourt
"""
from __future__ import annotations

import json
import time
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import data

router = APIRouter(prefix="/fuel")
SITE = "https://fillscout.co.uk"
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
FUEL_WORDS = {"petrol": "E10", "unleaded": "E10", "e10": "E10", "super": "E5", "super unleaded": "E5",
              "premium petrol": "E5", "e5": "E5", "diesel": "B7_STANDARD", "b7_standard": "B7_STANDARD",
              "premium diesel": "B7_PREMIUM", "super diesel": "B7_PREMIUM", "b7_premium": "B7_PREMIUM"}
_hits: dict = {}

_LOC = {"type": "string", "description": "UK postcode, town, street or place, e.g. 'SW4 6QE', 'Clapham', 'Tesco Brixton'"}
_FUEL = {"type": "string", "enum": ["petrol", "super", "diesel", "premium diesel"], "default": "petrol",
         "description": "petrol = E10 unleaded, super = E5 super unleaded"}
_LITRES = {"type": "number", "default": 40, "description": "Litres the driver plans to buy"}
_MPG = {"type": "number", "default": 45, "description": "The car's real-world miles per gallon (UK gallons)"}

TOOLS = [
    {"name": "find_cheapest_fuel",
     "title": "Cheapest fuel nearby",
     "description": ("Live UK petrol and diesel prices near a place, from the government Fuel Finder scheme. "
                     "Ranks forecourts by what the whole fill-up really costs, including the fuel burned driving "
                     "there and back, and says whether the cheaper one is worth the drive versus the nearest."),
     "inputSchema": {"type": "object", "required": ["location"], "properties": {
         "location": _LOC, "fuel": _FUEL,
         "radius_miles": {"type": "number", "default": 3, "minimum": 0.5, "maximum": 15},
         "litres": _LITRES, "mpg": _MPG}},
     "annotations": {"readOnlyHint": True, "openWorldHint": True}},
    {"name": "cheapest_fuel_on_route",
     "title": "Cheapest fuel on a route",
     "description": ("The cheapest UK forecourts along a driving route between two places, with the detour costed. "
                     "Includes a Google Maps link that adds the forecourt as a stop on the way."),
     "inputSchema": {"type": "object", "required": ["start", "destination"], "properties": {
         "start": _LOC, "destination": _LOC, "fuel": _FUEL,
         "max_detour_miles": {"type": "number", "default": 1, "minimum": 0.2, "maximum": 5,
                              "description": "How far off the route to look"},
         "litres": _LITRES, "mpg": _MPG}},
     "annotations": {"readOnlyHint": True, "openWorldHint": True}},
    {"name": "fuel_prices_in_area",
     "title": "Local fuel prices vs UK average",
     "description": ("Average petrol and diesel price near a place compared with the UK average today, the cheapest "
                     "forecourt nearby, and (once enough history exists) which weekday is usually cheapest there."),
     "inputSchema": {"type": "object", "required": ["location"], "properties": {"location": _LOC}},
     "annotations": {"readOnlyHint": True, "openWorldHint": True}},
    {"name": "station_price_history",
     "title": "Price history at a forecourt",
     "description": "Daily price at one forecourt over the last 7 days. Use a station id returned by the other tools.",
     "inputSchema": {"type": "object", "required": ["station_id"], "properties": {
         "station_id": {"type": "string"}, "fuel": _FUEL}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
]


class ToolError(Exception):
    pass


def _fuel(f) -> str:
    f = str(f or "petrol").strip().lower()
    if f.upper() in data.FUELS:
        return f.upper()
    if f in FUEL_WORDS:
        return FUEL_WORDS[f]
    raise ToolError("fuel must be petrol, super, diesel or premium diesel")


def _num(v, default, lo, hi):
    try:
        return max(lo, min(float(v if v is not None else default), hi))
    except (TypeError, ValueError):
        return default


def _place(q):
    from .api import geocode
    if not q or not str(q).strip():
        raise ToolError("location is required")
    try:
        return geocode(str(q))
    except HTTPException as e:
        raise ToolError(f"Couldn't find '{q}': {e.detail}")


def _maps(s, via_from=None, via_to=None) -> str:
    ll = f"{s['lat']},{s['lng']}"
    if via_from and via_to:
        return ("https://www.google.com/maps/dir/?api=1&origin=" + quote(f"{via_from['lat']},{via_from['lng']}")
                + "&destination=" + quote(f"{via_to['lat']},{via_to['lng']}") + "&waypoints=" + quote(ll)
                + "&travelmode=driving")
    return "https://www.google.com/maps/dir/?api=1&destination=" + quote(ll) + "&travelmode=driving"


def _row(s, extra=None) -> dict:
    out = {"station_id": s["id"], "name": s["name"], "brand": s["brand"], "address": s["address"],
           "postcode": s["postcode"], "price_pence": s["price"], "price_set_at": s.get("updated"),
           "miles_away": s.get("miles"), "directions": _maps(s),
           "facilities": s.get("facilities") or [], "shop": s.get("shop"), "hours_today": s.get("today"), "open_now": s.get("open_now")}
    if s.get("vs_avg") is not None:
        out["pence_vs_local_average"] = s["vs_avg"]
    for k in ("fill_cost", "saving", "extra_miles", "off_route_miles", "miles_along"):
        if k in s:
            out[k if k != "fill_cost" else "fill_up_cost_gbp"] = s[k]
    out.update(extra or {})
    return out


def find_cheapest_fuel(a: dict) -> dict:
    p, fuel = _place(a.get("location")), _fuel(a.get("fuel"))
    c = data.conn()
    res = data.nearby(c, p["lat"], p["lng"], fuel, _num(a.get("radius_miles"), 3, 0.5, 15),
                      _num(a.get("litres"), 40, 5, 150), _num(a.get("mpg"), 45, 10, 120), limit=8)
    data.bump(c, [s["id"] for s in res["stations"][:8]], "seen")
    rows = [_row(s, {"worth_the_drive": (s["saving"] > 0.05) if s.get("saving") is not None else None})
            for s in res["stations"]]
    base = res.get("baseline")
    return {"searched_near": p["label"], "fuel": data.FUELS[fuel],
            "nearest_forecourt": _row(base) if base else None,
            "ranked_by_total_fill_up_cost": rows,
            "note": "saving = money saved on the whole fill-up vs the nearest forecourt, after the extra driving.",
            "more": f"{SITE}/", "source": "UK Government Fuel Finder scheme via FillScout (Open Government Licence)"}


def cheapest_fuel_on_route(a: dict) -> dict:
    from .api import _route_line
    s, d, fuel = _place(a.get("start")), _place(a.get("destination")), _fuel(a.get("fuel"))
    if data.km(s["lat"], s["lng"], d["lat"], d["lng"]) > 900:
        raise ToolError("That trip is too long (UK journeys only).")
    line, kind = _route_line((s["lat"], s["lng"]), (d["lat"], d["lng"]))
    c = data.conn()
    res = data.on_route(c, line, fuel, _num(a.get("max_detour_miles"), 1, 0.2, 5),
                        _num(a.get("litres"), 40, 5, 150), _num(a.get("mpg"), 45, 10, 120))
    data.bump(c, [x["id"] for x in res["stations"][:8]], "seen")
    rows = [_row(x, {"add_as_stop": _maps(x, s, d)}) for x in res["stations"][:8]]
    return {"from": s["label"], "to": d["label"], "fuel": data.FUELS[fuel],
            "route": "road route" if kind == "road" else "approximate (straight line)",
            "route_miles": res.get("route_miles"),
            "cheapest_stops": rows, "more": f"{SITE}/",
            "source": "UK Government Fuel Finder scheme via FillScout (Open Government Licence)"}


def fuel_prices_in_area(a: dict) -> dict:
    from .api import area_name
    p = _place(a.get("location"))
    c = data.conn()
    d = data.averages(c, p["lat"], p["lng"], 1.0)
    loc = d.get("local") or {}
    out = {"place": p["label"], "area": area_name(p["lat"], p["lng"]) or loc.get("area"),
           "uk_average": {data.FUELS[f]: v for f, v in d["national"].items()},
           "local_radius_miles": loc.get("radius_mi"), "local": {}}
    for f, v in (loc.get("fuels") or {}).items():
        out["local"][data.FUELS[f]] = {"average_pence": v["avg"], "forecourts": v["n"],
                                       "vs_uk_average_pence": v["vs_national"],
                                       "cheapest": _row(v["cheapest"])}
    wd = data.best_weekday(c, p["lat"], p["lng"], "E10", 5)
    out["cheapest_weekday_petrol"] = wd if wd else "Not enough history yet (needs about 3 weeks)."
    out["more"] = f"{SITE}/"
    return out


def station_price_history(a: dict) -> dict:
    sid = str(a.get("station_id") or "").strip()
    if not sid:
        raise ToolError("station_id is required")
    fuel = _fuel(a.get("fuel"))
    c = data.conn()
    st = c.execute("SELECT * FROM stations WHERE node_id=?", (sid,)).fetchone()
    if not st:
        raise ToolError("Unknown station_id. Use one returned by find_cheapest_fuel.")
    return {"station": st["name"], "address": st["address"], "fuel": data.FUELS[fuel],
            "last_7_days": data.week(c, sid, fuel)}


HANDLERS = {"find_cheapest_fuel": find_cheapest_fuel, "cheapest_fuel_on_route": cheapest_fuel_on_route,
            "fuel_prices_in_area": fuel_prices_in_area, "station_price_history": station_price_history}


def _summary(name, r) -> str:
    """A short plain-English line so assistants that ignore structured output still get the answer."""
    try:
        if name == "find_cheapest_fuel" and r["ranked_by_total_fill_up_cost"]:
            b = r["ranked_by_total_fill_up_cost"][0]
            return (f"Best fill-up near {r['searched_near']} for {r['fuel']}: {b['name']} at {b['price_pence']}p, "
                    f"{b['miles_away']} miles away.")
        if name == "cheapest_fuel_on_route" and r["cheapest_stops"]:
            b = r["cheapest_stops"][0]
            return f"Cheapest {r['fuel']} on the way from {r['from']} to {r['to']}: {b['name']} at {b['price_pence']}p."
    except (KeyError, IndexError, TypeError):
        pass
    return ""


def _handle(msg: dict):
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:                                   # notification: no reply
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code, text):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if method == "initialize":
        v = params.get("protocolVersion")
        return ok({"protocolVersion": v if v in VERSIONS else VERSIONS[1],
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "fillscout", "title": "FillScout UK fuel prices", "version": "1.0.0",
                                  "websiteUrl": SITE},
                   "instructions": ("Live UK petrol and diesel prices from the government Fuel Finder scheme. "
                                    "Prices are pence per litre. Tell the user when a price was last set, and "
                                    "that they should check the pump.")})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in HANDLERS:
            return err(-32602, f"Unknown tool: {name}")
        try:
            r = HANDLERS[name](args)
        except ToolError as e:
            return ok({"content": [{"type": "text", "text": str(e)}], "isError": True})
        text = _summary(name, r)
        return ok({"content": [{"type": "text", "text": (text + "\n\n" if text else "") + json.dumps(r, default=str)}],
                   "structuredContent": r})
    if method in ("resources/list", "prompts/list"):
        return ok({method.split("/")[0]: []})
    return err(-32601, f"Method not found: {method}")


def _limited(request: Request) -> bool:
    ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")
    now = time.time()
    q = [t for t in _hits.get(ip, []) if t > now - 60]
    q.append(now)
    _hits[ip] = q
    if len(_hits) > 20000:
        _hits.clear()
    return len(q) > 60


@router.post("/mcp")
async def mcp_post(request: Request):
    if _limited(request):
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "Too many requests"}},
                            status_code=429)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                            status_code=400)
    if isinstance(body, list):
        out = [r for r in (_handle(m) for m in body if isinstance(m, dict)) if r]
        return JSONResponse(out) if out else Response(status_code=202)
    if not isinstance(body, dict):
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}},
                            status_code=400)
    r = _handle(body)
    return JSONResponse(r) if r else Response(status_code=202)


@router.get("/mcp")
def mcp_get():
    # Stateless server: no server-initiated stream.
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
def mcp_delete():
    return Response(status_code=405, headers={"Allow": "POST"})
