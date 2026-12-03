"""Depop source — public-ish search API used by the website.

Depop has no documented public API. Its web search calls webapi.depop.com; we use the
same endpoint. Best-effort and subject to change without notice, so failures are
swallowed by Source.safe_search.
"""

from __future__ import annotations

from ..models import Listing
from .base import Source, new_session

SEARCH_URL = "https://webapi.depop.com/api/v2/search/products/"
PRODUCT_BASE = "https://www.depop.com/products/"


class DepopSource(Source):
    name = "depop"

    def __init__(self, country: str = "gb", currency: str = "GBP"):
        self.country = country
        self.currency = currency
        self.session = new_session()

    def search(self, query: str, limit: int = 30) -> list[Listing]:
        params = {
            "what": query,
            "itemsPerPage": str(min(limit, 60)),
            "country": self.country,
            "currency": self.currency,
            "sort": "newlyListed",
        }
        r = self.session.get(SEARCH_URL, params=params, timeout=20)
        r.raise_for_status()
        products = r.json().get("products", []) or []
        return [self._to_listing(p) for p in products]

    def _to_listing(self, p: dict) -> Listing:
        # Depop price lives under price.priceAmount (string) or similar.
        price_obj = p.get("price") or {}
        amount = price_obj.get("priceAmount") or price_obj.get("price")
        currency = price_obj.get("currencyName") or self.currency
        slug = p.get("slug") or p.get("id")
        pictures = p.get("pictures") or p.get("preview") or []
        image = None
        if isinstance(pictures, list) and pictures:
            first = pictures[0]
            image = first.get("url") if isinstance(first, dict) else first
        elif isinstance(pictures, dict):
            image = next(iter(pictures.values()), None)
        return Listing(
            source=self.name,
            source_id=str(p.get("id") or slug or ""),
            title=p.get("description") or p.get("title") or slug or "",
            url=f"{PRODUCT_BASE}{slug}/" if slug else "",
            price=float(amount) if amount not in (None, "") else None,
            currency=currency,
            size=_first_size(p),
            brand=p.get("brandName") or p.get("brand"),
            image=image,
            description=p.get("description"),
        )


def _first_size(p: dict) -> str | None:
    sizes = p.get("sizes") or p.get("variantSetId")
    if isinstance(sizes, list) and sizes:
        s = sizes[0]
        return s if isinstance(s, str) else s.get("name") if isinstance(s, dict) else None
    return p.get("size")
