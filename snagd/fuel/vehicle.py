"""Number-plate lookup for FillScout: make, fuel, estimated mpg, MOT and tax dates.

Sources (both free UK government APIs, keys in .env):
  * DVLA Vehicle Enquiry Service (DVLA_API_KEY): make, colour, year, fuel, engine size,
    CO2, MOT status/expiry, tax status/due. No model.
  * DVSA MOT history (optional: MOT_CLIENT_ID, MOT_CLIENT_SECRET, MOT_API_KEY, MOT_TOKEN_URL):
    adds the model name.

MPG isn't published anywhere free by plate, so it's estimated from the official CO2 figure:
burning a litre of petrol gives off about 2.31 kg of CO2 and diesel about 2.66 kg, so
g/km of CO2 converts straight into litres per 100 km. Official figures flatter real
driving, so we knock off 10-18% depending on the test era.

The registration is never stored: lookups live in a 12-hour memory cache and that's it.
"""
from __future__ import annotations

import os
import re
import time

DVLA_URL = os.environ.get("DVLA_URL", "https://driver-vehicle-licensing.api.gov.uk/vehicle-enquiry/v1/vehicles")
MOT_URL = "https://history.mot.api.gov.uk/v1/trade/vehicles/registration/"
G_CO2_PER_L = {"petrol": 2310.0, "diesel": 2660.0}
L100_TO_MPG = 282.481            # UK gallons
_cache: dict = {}
_mot_token: dict = {}
CACHE_S = 12 * 3600


class LookupError_(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def clean_reg(reg: str) -> str:
    r = re.sub(r"[^A-Za-z0-9]", "", reg or "").upper()
    if not (2 <= len(r) <= 8):
        raise LookupError_(400, "That doesn't look like a UK number plate.")
    return r


def enabled() -> bool:
    return bool(os.environ.get("DVLA_API_KEY"))


def _http():
    import requests
    return requests


def fuel_kind(fuel_type: str) -> str | None:
    f = (fuel_type or "").upper()
    if "ELECTRIC" in f and "HYBRID" not in f:
        return "electric"
    if "DIESEL" in f or "HEAVY OIL" in f:
        return "diesel"
    if "PETROL" in f or "HYBRID" in f or "GAS" in f:
        return "petrol"
    return None


def estimate_mpg(kind: str | None, co2: float | None, cc: float | None, year: int | None) -> tuple[float | None, str]:
    """(real-world mpg, how we got it)."""
    if kind not in G_CO2_PER_L:
        return None, ""
    if co2 and co2 >= 75:                      # below this it's a plug-in hybrid: CO2 is meaningless for mpg
        official = L100_TO_MPG / (100 * co2 / G_CO2_PER_L[kind])
        real = official * (0.9 if (year or 0) >= 2018 else 0.82)
        return round(max(15, min(75, real))), f"from its official CO2 ({int(co2)} g/km)"
    if cc:
        litres = cc / 1000
        base = 62 - 11 * litres + (10 if kind == "diesel" else 0)
        return round(max(15, min(60, base))), "a rough guess from engine size"
    return None, ""


def _dvla(reg: str) -> dict:
    key = os.environ.get("DVLA_API_KEY")
    if not key:
        raise LookupError_(503, "Number-plate lookup isn't switched on yet.")
    r = _http().post(DVLA_URL, json={"registrationNumber": reg}, timeout=10,
                     headers={"x-api-key": key, "Content-Type": "application/json", "Accept": "application/json"})
    if r.status_code == 404:
        raise LookupError_(404, "We couldn't find that number plate.")
    if r.status_code == 429:
        raise LookupError_(429, "Too many lookups right now. Try again in a minute.")
    if r.status_code >= 400:
        raise LookupError_(502, "The DVLA lookup isn't answering. Try again shortly.")
    return r.json()


def _mot_model(reg: str) -> str | None:
    cid, sec, key, url = (os.environ.get(k) for k in ("MOT_CLIENT_ID", "MOT_CLIENT_SECRET", "MOT_API_KEY", "MOT_TOKEN_URL"))
    if not (cid and sec and key and url):
        return None
    try:
        rq = _http()
        if _mot_token.get("exp", 0) < time.time() + 60:
            t = rq.post(url, data={"grant_type": "client_credentials", "client_id": cid, "client_secret": sec,
                                   "scope": "https://tapi.dvsa.gov.uk/.default"}, timeout=10).json()
            _mot_token.update(tok=t["access_token"], exp=time.time() + int(t.get("expires_in", 3000)))
        r = rq.get(MOT_URL + reg, timeout=10, headers={"Authorization": "Bearer " + _mot_token["tok"],
                                                       "X-API-Key": key, "Accept": "application/json"})
        return (r.json().get("model") or "").strip().title() or None if r.status_code == 200 else None
    except Exception:
        return None


def summarise(reg: str, d: dict, model: str | None = None) -> dict:
    kind = fuel_kind(d.get("fuelType", ""))
    year = d.get("yearOfManufacture")
    mpg, how = estimate_mpg(kind, d.get("co2Emissions"), d.get("engineCapacity"), year)
    make = (d.get("make") or "").title().replace("Bmw", "BMW").replace("Mg ", "MG ").replace("Ds ", "DS ")
    return {
        "make": make, "model": model, "colour": (d.get("colour") or "").title(), "year": year,
        "fuel_type": (d.get("fuelType") or "").title(), "kind": kind,
        "fuel": {"petrol": "E10", "diesel": "B7_STANDARD"}.get(kind or ""),
        "e10_check": kind == "petrol" and bool(year) and year < 2011,
        "engine_cc": d.get("engineCapacity"), "co2": d.get("co2Emissions"),
        "mpg": mpg, "mpg_how": how,
        "mot_status": d.get("motStatus"), "mot_due": d.get("motExpiryDate"),
        "tax_status": d.get("taxStatus"), "tax_due": d.get("taxDueDate"),
        "first_reg": d.get("monthOfFirstRegistration"),
    }


def lookup(reg: str) -> dict:
    reg = clean_reg(reg)
    hit = _cache.get(reg)
    if hit and hit[0] > time.time() - CACHE_S:
        return hit[1]
    d = _dvla(reg)
    out = summarise(reg, d, _mot_model(reg))
    _cache[reg] = (time.time(), out)
    if len(_cache) > 5000:
        for k in sorted(_cache, key=lambda k: _cache[k][0])[:1000]:
            _cache.pop(k, None)
    return out
