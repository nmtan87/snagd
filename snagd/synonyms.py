"""Query synonym expansion so one hunt covers the words sellers actually use.

UK vs US vocab is the big one: 'gilet' (UK) vs 'vest' (US), 'jumper' vs 'sweater',
'trainers' vs 'sneakers'. A hunt for "patagonia gilet" should also catch
"patagonia vest", or you silently miss half the listings.
"""

from __future__ import annotations

# Bidirectional synonym groups. Each word in a group expands to the others.
_GROUPS = [
    {"gilet", "gillet", "vest", "bodywarmer", "body warmer"},
    {"jumper", "sweater", "pullover"},
    {"trainers", "sneakers"},
    {"joggers", "sweatpants", "trackies", "tracksuit bottoms"},
    {"trousers", "pants"},
    {"jacket", "coat"},
    {"rucksack", "backpack"},
    {"beanie", "bobble hat"},
    {"fleece", "fleece jacket"},
    {"mac", "raincoat", "rain jacket"},
]

# token -> set of synonyms (excluding itself)
SYNONYMS: dict[str, set[str]] = {}
for _g in _GROUPS:
    for _w in _g:
        SYNONYMS.setdefault(_w, set()).update(_g - {_w})


def _expand_one(query: str) -> list[str]:
    """Variants of a single query, substituting one known token at a time."""
    tokens = query.split()
    variants = [query]
    low = [t.lower() for t in tokens]
    for i, tok in enumerate(low):
        for syn in sorted(SYNONYMS.get(tok, set())):
            new = tokens[:]
            new[i] = syn
            variants.append(" ".join(new))
    return variants


def expand_queries(queries: list[str]) -> list[str]:
    """Expand a list of raw queries into all search terms, de-duplicated."""
    out: list[str] = []
    seen: set[str] = set()
    for q in queries:
        for variant in _expand_one(q):
            key = " ".join(variant.lower().split())
            if key and key not in seen:
                seen.add(key)
                out.append(variant)
    return out
