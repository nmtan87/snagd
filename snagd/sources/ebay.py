"""eBay source — official Browse API (the clean, allowed route).

Uses the client-credentials OAuth grant to get an application token, then queries
item_summary/search sorted by newly listed. Docs:
https://developer.ebay.com/api-docs/buy/browse/resources/item_summary/methods/search
"""

from __future__ import annotations

import base64
import time

from ..models import Listing
from .base import Source, new_session

OAUTH_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
SCOPE = "https://api.ebay.com/oauth/api_scope"


class EbaySource(Source):
    name = "ebay"

    def __init__(self, client_id: str, client_secret: str, marketplace: str = "EBAY_GB"):
        self.client_id = client_id
        self.client_secret = client_secret
        self.marketplace = marketplace
        self.session = new_session()
        self._token: str | None = None
        self._token_expiry: float = 0.0

    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        creds = f"{self.client_id}:{self.client_secret}".encode()
        headers = {
            "Authorization": "Basic " + base64.b64encode(creds).decode(),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        resp = self.session.post(
            OAUTH_URL,
            headers=headers,
            data={"grant_type": "client_credentials", "scope": SCOPE},
            timeout=20,
        )
        resp.raise_for_status()
        payload = resp.json()
        self._token = payload["access_token"]
        self._token_expiry = time.time() + int(payload.get("expires_in", 7200))
        return self._token

    def search(self, query: str, limit: int = 30) -> list[Listing]:
        token = self._get_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            "Content-Type": "application/json",
        }
        params = {
            "q": query,
            "limit": str(min(limit, 200)),
            "sort": "newlyListed",
            # UK-located only: overseas listings carry shipping + import costs a UK hunter won't pay
            "filter": "buyingOptions:{FIXED_PRICE|AUCTION}"
                      + (f",itemLocationCountry:{self.marketplace.split('_')[-1]}" if self.marketplace.startswith("EBAY_") else ""),
        }
        resp = self.session.get(SEARCH_URL, headers=headers, params=params, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        return [self._to_listing(it) for it in data.get("itemSummaries", []) or []]

    def _to_listing(self, it: dict) -> Listing:
        price = it.get("price", {}) or {}
        amount = price.get("value")
        return Listing(
            source=self.name,
            source_id=str(it.get("itemId") or it.get("legacyItemId") or it.get("itemHref", "")),
            title=it.get("title", ""),
            url=it.get("itemWebUrl", ""),
            price=float(amount) if amount is not None else None,
            currency=price.get("currency"),
            brand=_brand_from_aspects(it),
            image=(it.get("image") or {}).get("imageUrl"),
            description=it.get("shortDescription"),
        )


def _brand_from_aspects(it: dict) -> str | None:
    for asp in it.get("localizedAspects", []) or []:
        if str(asp.get("name", "")).lower() == "brand":
            return asp.get("value")
    return None
