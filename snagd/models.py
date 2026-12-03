"""Core data types shared across sources, matcher, store and notifier."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .synonyms import expand_queries


@dataclass(frozen=True)
class Listing:
    """A single normalized listing from any marketplace."""

    source: str                 # "ebay" | "vinted" | "depop"
    source_id: str              # the marketplace's own id for this item
    title: str
    url: str
    price: Optional[float] = None
    currency: Optional[str] = None
    size: Optional[str] = None
    brand: Optional[str] = None
    image: Optional[str] = None
    description: Optional[str] = None

    @property
    def uid(self) -> str:
        """Globally unique id used for dedupe, e.g. 'ebay:123456'."""
        return f"{self.source}:{self.source_id}"


@dataclass
class Hunt:
    """One thing the user is hunting for."""

    name: str
    query: str
    also_search: list = field(default_factory=list)   # extra raw queries
    expand_synonyms: bool = True                       # auto gilet<->vest etc.
    require_all: list = field(default_factory=list)
    exclude: list = field(default_factory=list)
    sizes: list = field(default_factory=list)
    colors: list = field(default_factory=list)         # flagged, NOT filtered
    max_price: Optional[float] = None
    min_price: Optional[float] = None
    sources: list = field(default_factory=lambda: ["ebay", "vinted", "depop"])
    country: str = ""            # market to hunt in, e.g. "GB", "US", "DE"; "" = engine default
    # Set when the hunt is persisted. `id` is globally unique across all users
    # (so it's also the dedupe key in the seen-store); `chat_id` is its owner.
    id: Optional[int] = None
    chat_id: Optional[int] = None

    def search_terms(self) -> list:
        """All query strings to run for this hunt (synonym-expanded, deduped)."""
        raw = [self.query] + list(self.also_search)
        if self.expand_synonyms:
            return expand_queries(raw)
        seen, out = set(), []
        for q in raw:
            k = " ".join(q.lower().split())
            if k and k not in seen:
                seen.add(k)
                out.append(q)
        return out

    @staticmethod
    def from_dict(d: dict) -> "Hunt":
        if not d.get("name"):
            raise ValueError("each hunt needs a 'name'")
        if not d.get("query"):
            raise ValueError(f"hunt {d.get('name')!r} needs a 'query'")
        return Hunt(
            name=str(d["name"]),
            query=str(d["query"]),
            also_search=[str(x) for x in d.get("also_search", [])],
            expand_synonyms=bool(d.get("expand_synonyms", True)),
            require_all=[str(x).lower() for x in d.get("require_all", [])],
            exclude=[str(x).lower() for x in d.get("exclude", [])],
            sizes=[str(x) for x in d.get("sizes", [])],
            colors=[str(x).lower() for x in d.get("colors", [])],
            max_price=_opt_float(d.get("max_price")),
            min_price=_opt_float(d.get("min_price")),
            sources=[str(x).lower() for x in d.get("sources", ["ebay", "vinted", "depop"])],
            country=str(d.get("country") or "").upper(),
            id=_opt_int(d.get("id")),
            chat_id=_opt_int(d.get("chat_id")),
        )

    def to_dict(self) -> dict:
        """The inverse of from_dict — the fields the db persists per hunt.

        id/chat_id are deliberately omitted: they're columns in their own right,
        not part of the serialised hunt config.
        """
        return {
            "name": self.name,
            "query": self.query,
            "also_search": list(self.also_search),
            "expand_synonyms": self.expand_synonyms,
            "require_all": list(self.require_all),
            "exclude": list(self.exclude),
            "sizes": list(self.sizes),
            "colors": list(self.colors),
            "max_price": self.max_price,
            "min_price": self.min_price,
            "sources": list(self.sources),
            "country": self.country,
        }


def _opt_float(v) -> Optional[float]:
    if v is None or v == "":
        return None
    return float(v)


def _opt_int(v) -> Optional[int]:
    if v is None or v == "":
        return None
    return int(v)
