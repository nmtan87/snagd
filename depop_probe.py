"""Tries three ways to read Depop search from THIS PC. Writes depop_probe_log.txt + depop_probe_page.html."""
import json, re, uuid
from curl_cffi import requests as cr

Q = "patagonia nano puff"
s = cr.Session(impersonate="chrome")
s.headers.update({"Accept-Language": "en-GB,en;q=0.9"})

def show(label, r):
    body = r.text
    print(f"\n=== {label} ===\nstatus: {r.status_code} | bytes: {len(body)} | cf-mitigated: {r.headers.get('cf-mitigated')}")
    print("title:", (re.search(r"<title>(.*?)</title>", body, re.S) or [None, "-"])[1][:80].strip())
    return body

# 1) the normal search page, default sort
r = s.get("https://www.depop.com/search/", params={"q": Q}, headers={"Accept": "text/html"}, timeout=25)
page = show("1. search page (default sort)", r)
open("depop_probe_page.html", "w", encoding="utf-8").write(page)
nd = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
print("has __NEXT_DATA__:", bool(nd), "| 'priceAmount' in page:", "priceAmount" in page,
      "| product links:", len(set(re.findall(r'/products/([a-z0-9-]+)/', page))))
for m in list(dict.fromkeys(re.findall(r'/products/([a-z0-9-]+)/', page)))[:5]:
    print("   ", m)

# 2) same page, newest first
r = s.get("https://www.depop.com/search/", params={"q": Q, "sort": "newlyListed"}, headers={"Accept": "text/html"}, timeout=25)
p2 = show("2. search page (newest first)", r)
print("product links:", len(set(re.findall(r'/products/([a-z0-9-]+)/', p2))))

# 3) the v3 JSON API with the cookies + ids the site sets
dev, sess = str(uuid.uuid4()), str(uuid.uuid4())
r = s.get("https://webapi.depop.com/api/v3/search/products/", timeout=25,
          params={"what": Q, "items_per_page": "24", "country": "gb", "currency": "GBP", "from": "in_country_search"},
          headers={"Accept": "*/*", "Origin": "https://www.depop.com", "Referer": "https://www.depop.com/",
                   "depop-device-id": dev, "depop-session-id": sess, "depop-search-id": str(uuid.uuid4())})
b3 = show("3. v3 API with site cookies", r)
print("body start:", b3[:300].replace("\n", " "))
