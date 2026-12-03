"""Vinted source for the September-2026 API (drop-in replacement for vinted.py).

What changed (Vinted, ~12-15 Sep 2026):
  * www.vinted.co.uk/api/v2/catalog/items  -> 404 for every request (retired)
  * search now lives at api.vinted.co.uk/svc-catalogue/items
  * it needs a bearer token = the `access_token_web` cookie www hands out on a plain
    page load (no account needed), plus X-Anon-Id (the `anon_id` cookie) and Locale
  * DataDome bot protection: plain `requests` often gets 403 -> use curl_cffi with
    Chrome impersonation when installed (pip install curl_cffi)
  * listing timestamps are gone; "new" = id not seen before (our seen-store already
    works that way). Brand/size moved into item_box.first_line / second_line.
"""
from __future__ import annotations

import logging
import time

from ..models import Listing
from .base import Source

log = logging.getLogger("snagd.sources.vinted")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _session():
    try:
        from curl_cffi import requests as cr          # browser-grade TLS fingerprint
        s = cr.Session(impersonate="chrome")
        s._snagd_kind = "curl_cffi"
    except ImportError:
        import requests
        s = requests.Session()
        s._snagd_kind = "requests"
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9"})
    proxy = __import__("os").environ.get("SCRAPE_PROXY")   # residential proxy when running on a server
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
    return s


def _cookie(s, name):
    try:
        return s.cookies.get(name)
    except Exception:  # curl_cffi cookie jars can hold duplicates across domains
        for c in getattr(s.cookies, "jar", []):
            if c.name == name:
                return c.value
    return None


def _meter(r) -> None:
    from .. import proxy_budget
    proxy_budget.add(len(getattr(r, "content", b"") or b""))


class VintedSource(Source):
    name = "vinted"

    def __init__(self, domain: str = "vinted.co.uk"):
        self.domain = domain.replace("https://", "").replace("http://", "").strip("/")
        self.www = f"https://www.{self.domain}"
        self.api = f"https://api.{self.domain}/svc-catalogue/items"
        self.session = _session()
        self._token_at = 0.0
        from ..countries import COUNTRIES
        match = next((v for v in COUNTRIES.values() if v[4] == self.domain), COUNTRIES["GB"])
        self.currency, self.locale = match[1], match[6]
        self.session.headers["Accept-Language"] = f"{self.locale},{self.locale[:2]};q=0.9"

    def _bootstrap(self) -> None:
        r = self.session.get(self.www, headers={"Accept": "text/html,application/xhtml+xml"}, timeout=20)
        _meter(r)
        r.raise_for_status()
        if not _cookie(self.session, "access_token_web"):
            raise RuntimeError("Vinted gave no access_token_web cookie (blocked? install curl_cffi)")
        self._token_at = time.time()

    def _headers(self) -> dict:
        h = {"Accept": "application/json, text/plain, */*",
             "Authorization": f"Bearer {_cookie(self.session, 'access_token_web')}",
             "Locale": self.locale,
             "Origin": self.www, "Referer": f"{self.www}/catalog"}
        anon = _cookie(self.session, "anon_id")
        if anon:
            h["X-Anon-Id"] = anon
        csrf = _cookie(self.session, "csrf_token") or _cookie(self.session, "XSRF-TOKEN")
        if csrf:
            h["X-Csrf-Token"] = csrf
        return h

    def search(self, query: str, limit: int = 30, max_price: float | None = None) -> list[Listing]:
        if time.time() - self._token_at > 1800 or not _cookie(self.session, "access_token_web"):
            self._bootstrap()
        params = {"search_text": query, "per_page": str(min(limit, 96)), "page": "1",
                  "order": "newest_first", "currency": self.currency}
        if max_price:                      # blank price filters -> HTTP 400, so only send if set
            params["price_to"] = f"{max_price:.0f}"
        r = self.session.get(self.api, params=params, headers=self._headers(), timeout=20)
        _meter(r)
        if r.status_code in (401, 403):
            self._bootstrap()
            r = self.session.get(self.api, params=params, headers=self._headers(), timeout=20)
            _meter(r)
        r.raise_for_status()
        return [self._to_listing(it) for it in (r.json().get("items") or [])]

    def _to_listing(self, it: dict) -> Listing:
        p = it.get("price")
        amount, currency = (p.get("amount"), p.get("currency_code")) if isinstance(p, dict) else (p, it.get("currency"))
        box = it.get("item_box") or {}
        first, second = box.get("first_line") or "", box.get("second_line") or ""
        size = it.get("size_title") or it.get("size") or (second.split("·")[0].strip() if "·" in second else "")
        brand = it.get("brand_title") or it.get("brand") or first
        photo = it.get("photo") or (it.get("photos") or [None])[0] or {}
        url = it.get("url") or it.get("path") or f"/items/{it.get('id')}"
        if url.startswith("/"):
            url = self.www + url
        try:
            price = float(amount) if amount not in (None, "") else None
        except (TypeError, ValueError):
            price = None
        return Listing(
            source=self.name, source_id=str(it.get("id", "")), title=it.get("title", ""),
            url=url, price=price, currency=currency or self.currency, size=size or None,
            brand=brand or None, image=photo.get("url") if isinstance(photo, dict) else None,
            description=it.get("description"),
        )
