"""Depop source via the public search PAGE (Dec 2026).

Depop retired its old search API (v2 now 403s behind Cloudflare/PerimeterX; v3
answers 410 "Deprecated endpoint"). The normal search page at depop.com/search/
still loads for a residential connection with a browser TLS fingerprint
(curl_cffi), and it server-renders a product card per listing: link, title,
brand, size, price, photo. We read those cards.

Limits: first page only (~18-24 listings), and the page ignores sort=newlyListed,
so new listings are caught when they rank on page one. Best-effort; failures are
swallowed by Source.safe_search like the other unofficial sources.
"""
from __future__ import annotations

import html as htmllib
import re
import time

from ..models import Listing
from .base import Source

SYMBOLS = {"£": "GBP", "$": "USD", "€": "EUR"}
_CARD = re.compile(r'href="/products/([a-z0-9-]+)/"')
_LABEL = re.compile(r'aria-label="([^"]*)"[^>]*href="/products/([a-z0-9-]+)/"')


def _txt(m):
    return htmllib.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip() if m else None


_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)
_PRODUCT_START = re.compile(r'\{"id":\s*\d+,\s*"brand_id"')


def _embedded_products(page: str) -> dict:
    """slug -> product dict from the page's embedded React data (richest source)."""
    import json
    blob = "".join(json.loads('"' + m + '"') for m in _PUSH.findall(page))
    dec, out = json.JSONDecoder(), {}
    for m in _PRODUCT_START.finditer(blob):
        try:
            obj, _ = dec.raw_decode(blob, m.start())
        except ValueError:
            continue
        if obj.get("slug"):
            out[obj["slug"]] = obj
    return out


def _from_product(p: dict, base: str) -> Listing | None:
    if p.get("status") not in (None, "STATUS_ONSALE"):
        return None
    desc = (p.get("description") or "").strip()
    first = desc.splitlines()[0].strip() if desc else ""
    title = first[:120] or p["slug"].replace("-", " ")
    cur = (p.get("pricing") or {}).get("current_price") or {}
    item = ((cur.get("price_breakdown") or {}).get("price") or {}).get("amount")
    amount = item or cur.get("total_price")
    sizes = p.get("sizes") or []
    pic = ((p.get("preview") or {}).get("formats") or {}).get("P0") or {}
    return Listing(
        source="depop", source_id=p["slug"], title=title, url=f"{base}/products/{p['slug']}/",
        price=float(amount) if amount not in (None, "") else None,
        currency=(p.get("pricing") or {}).get("currency") or "GBP",
        size=(sizes[0].get("name") if sizes and isinstance(sizes[0], dict) else None),
        brand=p.get("brand_name"), image=pic.get("url"), description=desc or None,
    )


def parse_search_page(page: str, base: str = "https://www.depop.com", currency: str = "GBP") -> list[Listing]:
    products = _embedded_products(page)
    labels = {slug: htmllib.unescape(lbl) for lbl, slug in _LABEL.findall(page)}
    starts = [(m.start(), m.group(1)) for m in _CARD.finditer(page)]
    out, seen = [], set()
    for n, (pos, slug) in enumerate(starts):
        if slug in seen:
            continue
        seen.add(slug)
        if slug in products:                       # embedded data: real description + itemised price
            li = _from_product(products[slug], base)
            if li is not None:
                out.append(li)
            continue
        end = next((p for p, s in starts[n + 1:] if s != slug), len(page))
        block = page[pos:end]
        price_txt = _txt(re.search(r'aria-description="Discounted price"[^>]*>(.*?)</p>', block, re.S)
                         or re.search(r'aria-description="Price"[^>]*>(.*?)</p>', block, re.S))
        # discounted cards show the sale price first; take the last £x.xx in the price element
        amount, cur = None, currency
        if price_txt:
            nums = re.findall(r"([£$€])\s?([\d,]+(?:\.\d+)?)", price_txt)
            if nums:
                sym, val = nums[-1]
                amount, cur = float(val.replace(",", "")), SYMBOLS.get(sym, currency)
        img = re.search(r'<img[^>]+class="[^"]*mainImage[^"]*"[^>]*src="([^"]+)"', block) or \
            re.search(r'<img[^>]+src="(https://media-photos\.depop\.com/[^"]+)"', block)
        out.append(Listing(
            source="depop", source_id=slug,
            title=labels.get(slug) or slug.replace("-", " "),
            url=f"{base}/products/{slug}/", price=amount, currency=cur,
            size=_txt(re.search(r'class="[^"]*sizeAttributeText[^"]*">(.*?)</p>', block, re.S)),
            brand=_txt(re.search(r'class="[^"]*brandName[^"]*">(.*?)</p>', block, re.S)),
            image=img.group(1) if img else None,
        ))
    return out


class DepopPageSource(Source):
    name = "depop"

    def __init__(self, country: str = "gb", currency: str = "GBP"):
        self.country, self.currency = country, currency
        try:
            from curl_cffi import requests as cr
            self.session = cr.Session(impersonate="chrome")
        except ImportError:                       # plain requests is blocked, but don't crash
            import requests
            self.session = requests.Session()
        self.session.headers.update({"Accept-Language": "en-GB,en;q=0.9"})
        import os
        if os.environ.get("SCRAPE_PROXY"):        # residential proxy when running on a server
            self.session.proxies = {"http": os.environ["SCRAPE_PROXY"], "https": os.environ["SCRAPE_PROXY"]}
        self.base = "https://www.depop.com" if country in ("gb", "") else f"https://www.depop.com/{country}"
        self._last = 0.0

    def search(self, query: str, limit: int = 30) -> list[Listing]:
        wait = 2.0 - (time.time() - self._last)  # be gentle: ~1 page every 2s at most
        if wait > 0:
            time.sleep(wait)
        r = self.session.get(f"{self.base}/search/", params={"q": query, "sort": "newlyListed"},
                             headers={"Accept": "text/html"}, timeout=25)
        self._last = time.time()
        from .. import proxy_budget
        proxy_budget.add(len(getattr(r, "content", b"") or b""))
        r.raise_for_status()
        return parse_search_page(r.text, "https://www.depop.com", self.currency)[:limit]
