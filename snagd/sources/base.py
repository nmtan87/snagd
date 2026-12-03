"""Shared base class and HTTP helpers for marketplace sources."""

from __future__ import annotations

import logging

import requests

from ..models import Listing

log = logging.getLogger("snagd.sources")

# A realistic browser UA — Vinted/Depop reject obvious bot agents.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-GB,en;q=0.9",
        }
    )
    return s


class Source:
    """Base class. Subclasses implement search(); failures must not crash a poll."""

    name = "base"

    def search(self, query: str, limit: int = 30) -> list[Listing]:  # pragma: no cover
        raise NotImplementedError

    def safe_search(self, query: str, limit: int = 30) -> list[Listing]:
        try:
            return self.search(query, limit=limit)
        except Exception as e:  # noqa: BLE001 — one source failing must not stop others
            log.warning("%s search failed for %r: %s", self.name, query, e)
            return []
