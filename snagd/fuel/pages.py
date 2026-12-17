"""FillScout town pages: "Cheapest petrol in Clapham today" and friends, for Google.

Server-rendered HTML (no JavaScript needed to read them), built from live prices. Places
come from the forecourt data itself: every town named in the station addresses, plus each
London postcode district (people search "petrol SW4" as well as "petrol Clapham").

URLs, relative so they work under app.snagd.uk/fuel/ and at the root of fillscout.co.uk:
  petrol-prices/                 index of all places
  petrol-prices/<slug>           one place
Canonical links and the sitemap always point at SITE (fillscout.co.uk).
"""
from __future__ import annotations

import datetime as dt
import html
import math
import os
import re
from collections import defaultdict

from . import data

SITE = os.environ.get("FUEL_SITE", "https://fillscout.co.uk").rstrip("/")
TANK = 55                                    # litres, for "a full tank" sums

# Names for London postcode districts people commonly search by. Others show the code alone.
LONDON = {
    "SW2": "Brixton", "SW3": "Chelsea", "SW4": "Clapham", "SW5": "Earl's Court", "SW6": "Fulham",
    "SW7": "South Kensington", "SW8": "Vauxhall", "SW9": "Stockwell", "SW10": "West Brompton",
    "SW11": "Battersea", "SW12": "Balham", "SW13": "Barnes", "SW14": "Mortlake", "SW15": "Putney",
    "SW16": "Streatham", "SW17": "Tooting", "SW18": "Wandsworth", "SW19": "Wimbledon", "SW20": "Raynes Park",
    "SE1": "Southwark", "SE5": "Camberwell", "SE10": "Greenwich", "SE13": "Lewisham", "SE15": "Peckham",
    "SE22": "East Dulwich", "SE24": "Herne Hill", "SE27": "West Norwood",
    "N1": "Islington", "N7": "Holloway", "NW1": "Camden", "NW3": "Hampstead",
    "W2": "Paddington", "W4": "Chiswick", "W6": "Hammersmith", "W12": "Shepherd's Bush",
    "E1": "Whitechapel", "E2": "Bethnal Green", "E8": "Hackney", "E14": "Canary Wharf",
    "E15": "Stratford", "E17": "Walthamstow",
}
_cache: dict = {}


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower().replace("'", "")).strip("-")


def _city(address: str) -> str:
    parts = [p.strip() for p in (address or "").split(",") if p.strip()]
    return parts[-1] if parts else ""


def _outward(postcode: str) -> str:
    return (postcode or "").split(" ")[0].upper()


def _area(postcode: str) -> str:
    return re.match(r"[A-Z]*", _outward(postcode)).group(0)


def places(c) -> dict:
    """slug -> {name, lat, lng, radius_mi, n, london}. Cached until the station list changes."""
    key = data.meta(c, "stations_at")
    if _cache.get("key") == key and "places" in _cache:
        return _cache["places"]
    groups: dict = defaultdict(list)
    for s in c.execute("SELECT address, postcode, lat, lng FROM stations WHERE closed=0 AND motorway=0"):
        city = _city(s["address"])
        if not city:
            continue
        if city.lower() == "london":
            out = _outward(s["postcode"])
            if re.fullmatch(r"[A-Z]{1,2}\d{1,2}[A-Z]?", out):
                groups[("london", re.sub(r"(\d)[A-Z]$", r"\1", out))].append(s)     # SW1V -> SW1, WC2N -> WC2
        else:
            groups[("town", city)].append(s)
    out: dict = {}
    for (kind, key_), rows in groups.items():
        if kind == "london":
            name = f"{LONDON[key_]} ({key_})" if key_ in LONDON else f"London {key_}"
            slug = slugify(f"{LONDON.get(key_, 'london')} {key_}")
            out[slug] = _place(name, rows, 2.0, True)
            continue
        if len(rows) < 2:
            continue
        # one name, two places (Newport, Wales v Newport, Shropshire): split by postcode area
        lat0, lng0 = sum(r["lat"] for r in rows) / len(rows), sum(r["lng"] for r in rows) / len(rows)
        if max(data.km(lat0, lng0, r["lat"], r["lng"]) for r in rows) > 25:
            by_area: dict = defaultdict(list)
            for r in rows:
                by_area[_area(r["postcode"])].append(r)
            for area, rs in by_area.items():
                if len(rs) >= 2 and area:
                    out[slugify(f"{key_} {area}")] = _place(f"{key_} ({area})", rs, 3.0, False)
        else:
            out[slugify(key_)] = _place(key_, rows, 3.0, False)
    _cache.update(key=key, places=out)
    return out


def _place(name, rows, radius, london):
    return {"name": name, "lat": sum(r["lat"] for r in rows) / len(rows),
            "lng": sum(r["lng"] for r in rows) / len(rows), "radius_mi": radius, "n": len(rows), "london": london}


def _prices(c, p, fuel):
    res = data.nearby(c, p["lat"], p["lng"], fuel, p["radius_mi"], limit=200)["stations"]
    return sorted(res, key=lambda s: (s["price"], s["miles"]))


def _when(ts) -> str:
    try:
        d = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return d.strftime("%-d %b")
    except ValueError:
        return ""


def _nearest(allp, p, slug, n=8):
    others = [(data.km(p["lat"], p["lng"], q["lat"], q["lng"]), s, q) for s, q in allp.items() if s != slug]
    return [(s, q) for _, s, q in sorted(others, key=lambda x: x[0])[:n]]


CSS = """*{box-sizing:border-box}body{margin:0;font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
color:#14232b;background:#f4f7f6}header{background:#0f4c5c;color:#fff;padding:14px 18px}header a{color:#fff;
text-decoration:none;font-weight:700;font-size:18px}main{max-width:760px;margin:0 auto;padding:18px}
h1{font-size:26px;line-height:1.2;margin:8px 0 6px}h2{font-size:19px;margin:26px 0 8px}.muted{color:#5b6b72}
.card{background:#fff;border-radius:14px;padding:14px 16px;box-shadow:0 1px 2px rgba(0,0,0,.06);margin:12px 0}
.big{font-size:30px;font-weight:800;color:#0f4c5c}table{width:100%;border-collapse:collapse;font-size:15px}
td,th{padding:9px 6px;border-bottom:1px solid #e6ecea;text-align:left;vertical-align:top}th{font-size:13px;color:#5b6b72}
td.p{font-weight:700;white-space:nowrap}td.s{font-size:13px;color:#5b6b72}.cta{display:block;text-align:center;
background:#f2a541;color:#14232b;font-weight:700;padding:14px;border-radius:12px;text-decoration:none;margin:18px 0}
.links a{display:inline-block;margin:0 10px 8px 0;color:#0f4c5c}footer{max-width:760px;margin:0 auto;padding:18px;
font-size:13px;color:#5b6b72}footer a{color:inherit}"""


def _page(title, desc, canonical, body, up="../"):
    e = html.escape
    return f"""<!doctype html><html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{e(title)}</title>
<meta name="description" content="{e(desc)}"><link rel="canonical" href="{e(canonical)}">
<link rel="icon" href="{up}icon-192.png"><meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}"><style>{CSS}</style></head><body>
<header><a href="{up}">⛽ FillScout</a></header><main>{body}</main>
<footer>Prices from the UK Government Fuel Finder scheme, used under the Open Government Licence. Forecourts must
report changes within 30 minutes, but check the pump before you fill. <a href="{up}privacy">Privacy</a> ·
<!--email_off--><a href="mailto:hello@fillscout.co.uk">hello@fillscout.co.uk</a><!--/email_off--></footer></body></html>"""


def _table(rows, limit=15):
    e = html.escape
    tr = "".join(f"""<tr><td>{e(s['name'] or s['brand'])}<div class="s">{e(s['brand'])} · {e(s['address'] or '')}</div></td>
<td class="p">{s['price']:.1f}p</td><td class="s">{s['miles']} mi<br>{_when(s['updated'])}</td></tr>""" for s in rows[:limit])
    return f"<table><tr><th>Forecourt</th><th>Price</th><th>Distance · set</th></tr>{tr}</table>"


def _summary(label, rows):
    if not rows:
        return f"<p>No {label.lower()} prices reported near here yet.</p>"
    prices = [s["price"] for s in rows]
    avg, low, high = sum(prices) / len(prices), rows[0], max(prices)
    save = (avg - low["price"]) * TANK / 100
    return (f"""<div class="card"><div class="muted">Cheapest {label.lower()}</div><div class="big">{low['price']:.1f}p</div>
<div>at {html.escape(low['name'] or low['brand'])}, {low['miles']} miles away</div></div>
<p>The cheapest {label.lower()} near here is <b>{low['price']:.1f}p</b> a litre, against a local average of
{avg:.1f}p across {len(rows)} forecourts (most expensive {high:.1f}p). Filling a {TANK}-litre tank at the cheapest
saves about <b>£{save:.2f}</b> compared with the average.</p>""")


def render_place(c, slug: str) -> str | None:
    allp = places(c)
    p = allp.get(slug)
    if not p:
        return None
    petrol, diesel = _prices(c, p, "E10"), _prices(c, p, "B7_STANDARD")
    today = dt.date.today().strftime("%-d %B %Y")
    low = f" from {petrol[0]['price']:.1f}p" if petrol else ""
    title = f"Cheapest petrol & diesel in {p['name']} today{low} | FillScout"
    desc = (f"Live petrol and diesel prices at {len(petrol) or 'all'} forecourts in and around {p['name']}, "
            f"updated every 15 minutes from the government's Fuel Finder data.")
    near = "".join(f'<a href="{s}">{html.escape(q["name"])}</a>' for s, q in _nearest(allp, p, slug))
    body = f"""<h1>Cheapest petrol and diesel in {html.escape(p['name'])}</h1>
<p class="muted">Live prices within {p['radius_mi']:g} miles · {today}</p>
<h2>Petrol (E10)</h2>{_summary("Petrol", petrol)}{_table(petrol)}
<h2>Diesel</h2>{_summary("Diesel", diesel)}{_table(diesel)}
<a class="cta" href="../">Is the cheaper one worth the drive? Check with FillScout →</a>
<p>FillScout works out whether a cheaper forecourt is worth the extra miles for your car, alerts you when your
local station changes its price, and finds the cheapest stop on your route. Free, no account needed.</p>
<h2>Nearby</h2><p class="links">{near}</p><p class="links"><a href="./">All towns and areas</a></p>"""
    return _page(title, desc, f"{SITE}/petrol-prices/{slug}", body, up="../")


def render_index(c) -> str:
    allp = places(c)
    lon = sorted(((s, q) for s, q in allp.items() if q["london"]), key=lambda x: x[1]["name"])
    towns = sorted(((s, q) for s, q in allp.items() if not q["london"]), key=lambda x: x[1]["name"])
    by_letter: dict = defaultdict(list)
    for s, q in towns:
        by_letter[q["name"][0].upper()].append(f'<a href="{s}">{html.escape(q["name"])}</a>')
    letters = "".join(f"<h2>{k}</h2><p class='links'>{' '.join(v)}</p>" for k, v in sorted(by_letter.items()))
    london = " ".join(f'<a href="{s}">{html.escape(q["name"])}</a>' for s, q in lon)
    body = f"""<h1>Petrol and diesel prices by town</h1>
<p class="muted">Live prices at {sum(q['n'] for q in allp.values())} UK forecourts, updated every 15 minutes.</p>
<a class="cta" href="../">Find the cheapest fuel near you →</a><h2>London</h2><p class="links">{london}</p>{letters}"""
    return _page("Petrol and diesel prices by town | FillScout",
                 "Today's cheapest petrol and diesel in every UK town and London area, from live government data.",
                 f"{SITE}/petrol-prices/", body, up="../")


def sitemap(c) -> str:
    urls = [f"{SITE}/", f"{SITE}/petrol-prices/"] + [f"{SITE}/petrol-prices/{s}" for s in sorted(places(c))]
    today = dt.date.today().isoformat()
    body = "".join(f"<url><loc>{html.escape(u)}</loc><lastmod>{today}</lastmod><changefreq>daily</changefreq></url>"
                   for u in urls)
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'


def robots() -> str:
    return f"User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /fuel/api/\nDisallow: /forecourt\nSitemap: {SITE}/sitemap.xml\n"
