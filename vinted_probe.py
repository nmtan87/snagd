"""Checks the new Vinted adapter from THIS PC (home IP). Double-click vinted_probe.cmd."""
import json, sys
sys.path.insert(0, ".")
from snagd.sources.vinted_svc import VintedSource, _cookie
v = VintedSource()
print("HTTP library:", v.session._snagd_kind, "(curl_cffi is best)")
try:
    v._bootstrap(); print("1. token from www:      OK")
except Exception as e:
    print("1. token from www:      FAILED ->", e); sys.exit(1)
print("   anon_id cookie:      ", "yes" if _cookie(v.session, "anon_id") else "no")
try:
    items = v.search("patagonia retro x", limit=10, max_price=150)
    print(f"2. new search endpoint: OK, {len(items)} listings")
except Exception as e:
    print("2. new search endpoint: FAILED ->", e); sys.exit(1)
for it in items[:5]:
    print(f"   £{it.price}  {it.size or '-':>6}  {it.brand or '-':<12} {it.title[:50]}")
r = v.session.get(v.api, params={"search_text": "patagonia", "per_page": "1", "order": "newest_first"}, headers=v._headers(), timeout=20)
open("vinted_probe_raw.json", "w", encoding="utf-8").write(json.dumps(r.json(), indent=1)[:20000])
print("Saved one raw item to vinted_probe_raw.json so Claude can check the field names.")
