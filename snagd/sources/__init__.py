"""Marketplace sources. Each exposes a Source subclass with .search(query)."""

from __future__ import annotations

from ..config import Settings
from .base import Source
from .depop_page import DepopPageSource as DepopSource  # Dec-2026: search page (old API retired)
from .ebay import EbaySource
from .vinted_svc import VintedSource  # Sep-2026 API (old adapter kept in vinted.py)


def build_sources(settings: Settings) -> dict[str, Source]:
    """Instantiate the sources that are configured/usable, keyed by name."""
    available: dict[str, Source] = {}

    if settings.ebay_client_id and settings.ebay_client_secret:
        available["ebay"] = EbaySource(
            client_id=settings.ebay_client_id,
            client_secret=settings.ebay_client_secret,
            marketplace=settings.ebay_marketplace,
        )

    available["vinted"] = VintedSource(domain=settings.vinted_domain)
    available["depop"] = DepopSource(
        country=settings.depop_country, currency=settings.depop_currency
    )
    return available
