"""Vinted source — unofficial catalog endpoint.

Vinted has no public API. The web app calls /api/v2/catalog/items, which needs the
session cookies the site sets on first load. We bootstrap by hitting the homepage to
collect cookies, then call the JSON endpoint. This is best-effort and against Vinted's
ToS — it can break or get rate-limited without warning, so failures are swallowed.
"""

from __future__ import annotations

import logging

from ..models import Listing
from .base import Source, new_session

log = logging.getLogger("snagd.sources.vinted")


class VintedSource(Source):
    name = "vinted"

    def __init__(self, domain: str = "vinted.co.uk"):
        self.domain = domain.replace("https://", "").replace("http://", "").strip("/")
        self.base = f"https://www.{self.domain}"
        self.session = new_session()
        self._bootstrapped = False

    def _bootstrap(self) -> None:
        """Visit the homepage so Vinted sets the auth cookies on our session."""
        self.session.headers.update({"Accept": "text/html,application/xhtml+xml"})
        r = self.session.get(self.base, timeout=20)
        r.raise_for_status()
        self._bootstrapped = True

    def _ensure_session(self) -> None:
        if not self._bootstrapped or "access_token_web" not in self.session.cookies:
            self._bootstrap()

    def search(self, query: str, limit: int = 30) -> list[Listing]:
        self._ensure_session()
        url = f"{self.base}/api/v2/catalog/items"
        params = {
            "search_text": query,
            "per_page": str(min(limit, 96)),
            "order": "newest_first",
        }
        headers = {"Accept": "application/json", "Referer": f"{self.base}/catalog"}
        r = self.session.get(url, params=params, headers=headers, timeout=20)
        if r.status_code in (401, 403):
            # Cookies expired/blocked — re-bootstrap once and retry.
            self._bootstrapped = False
            self._ensure_session()
            r = self.session.get(url, params=params, headers=headers, timeout=20)
        r.raise_for_status()
        items = r.json().get("items", []) or []
        return [self._to_listing(it) for it in items]

    def _to_listing(self, it: dict) -> Listing:
        # Price can be a nested object {amount, currency_code} or a bare string.
        price_obj = it.get("price")
        amount, currency = None, None
        if isinstance(price_obj, dict):
            amount = price_obj.get("amount")
            currency = price_obj.get("currency_code")
        elif price_obj is not None:
            amount = price_obj
            currency = it.get("currency")
        photo = it.get("photo") or {}
        return Listing(
            source=self.name,
            source_id=str(it.get("id", "")),
            title=it.get("title", ""),
            url=it.get("url") or f"{self.base}/items/{it.get('id')}",
            price=float(amount) if amount not in (None, "") else None,
            currency=currency,
            size=it.get("size_title") or it.get("size"),
            brand=it.get("brand_title") or it.get("brand"),
            image=photo.get("url") if isinstance(photo, dict) else None,
            description=it.get("description"),
        )
