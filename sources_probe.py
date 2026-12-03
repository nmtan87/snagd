"""Tests each marketplace from THIS PC and writes sources_probe_log.txt. Double-click sources_probe.cmd."""
import json, os, sys, traceback
sys.path.insert(0, ".")
from snagd.config import load_settings
from snagd.sources import build_sources

s = load_settings()
print("eBay keys in .env:", "yes" if s.ebay_client_id and s.ebay_client_secret else "NO",
      "| id looks like:", (s.ebay_client_id or "")[:12] + "…", "| marketplace:", s.ebay_marketplace)
srcs = build_sources(s)
print("sources built:", list(srcs))
for name in ("ebay", "vinted", "depop"):
    src = srcs.get(name)
    print(f"\n=== {name} ===")
    if not src:
        print("not available"); continue
    try:
        items = src.search("patagonia nano puff", limit=10)
        print(f"OK: {len(items)} listings")
        for it in items[:4]:
            print(f"   {it.price} {it.currency}  size={it.size}  {it.title[:60]}")
    except Exception as e:
        print("FAILED:", type(e).__name__, str(e)[:400])
        r = getattr(e, "response", None)
        if r is not None:
            print("   status:", r.status_code, "| server:", r.headers.get("server"), "| body:", r.text[:400].replace("\n", " "))
# Depop again with browser-grade TLS (what fixed Vinted), to see if that's the difference
print("\n=== depop via curl_cffi ===")
try:
    from curl_cffi import requests as cr
    r = cr.get("https://webapi.depop.com/api/v2/search/products/", impersonate="chrome", timeout=20,
               params={"what": "patagonia nano puff", "itemsPerPage": "5", "country": "gb", "currency": "GBP", "sort": "newlyListed"})
    print("status:", r.status_code, "| body:", r.text[:500].replace("\n", " "))
except Exception as e:
    print("FAILED:", e)
