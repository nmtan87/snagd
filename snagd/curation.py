"""Shared curation logic — the precision layer (and the moat).

Buckets an item into a comp key, strips the junk/keyword-pollution that the raw
feeds surface (packaging, kids', accessories, dupes). Used by both the hand-test
probe and the live engine so alerts and comps speak the same language.

item_key_for is kept byte-identical to what the probe used when it first populated
comps.db (`brand.lower():garment_type`) so live data lands in the SAME buckets as
the accumulated history — don't "improve" the normalisation without migrating keys.
"""

from __future__ import annotations

# Garment types, longest/most-specific first, to derive a comp bucket from a title.
GARMENT_TYPES = [
    "maxi dress", "midi dress", "slip dress", "mini dress", "dress", "gown",
    "blazer", "jacket", "coat", "skirt", "jumpsuit", "playsuit", "jeans",
    "trousers", "shorts", "blouse", "shirt", "knit", "jumper", "cardigan",
    "sweater", "fleece", "gilet", "vest", "bikini", "swimsuit", "scarf", "top",
]

# Noise the raw feeds surface: packaging, accessories, kids, dupes, keyword pollution.
JUNK = [
    "kid", "baby", "infant", "boys", "girls", " age ", "year", "month", " 2t",
    "cap", "beanie", " hat", "dust", " box", "shoe box", "sock", "sticker",
    "paper", "envelope", "button", "keyring", "nail", "perfume", " bag", "tote",
    "style", "dupe", "inspired", "gift", "sample", "tester",
]


def garment_type(title: str) -> str:
    t = (title or "").lower()
    for g in GARMENT_TYPES:
        if g in t:
            return g
    return ""


def is_real_garment(title: str, brand: str) -> bool:
    """Title must actually contain the brand (kills keyword pollution like
    'Nail reformation' / a Zara top matching 'Toteme') and not look like
    packaging / an accessory / kids' / a dupe."""
    import re
    t = (title or "").lower()
    tn = re.sub(r"[^a-z0-9]", "", t)
    bn = re.sub(r"[^a-z0-9]", "", (brand or "").lower())
    if not bn or bn not in tn:
        return False
    return not any(j in t for j in JUNK)


def item_key_for(brand: str, title: str) -> str:
    """Comp bucket, e.g. 'zimmermann:dress'. Byte-compatible with comps.db history."""
    return f"{(brand or '').lower()}:{garment_type(title) or 'other'}"
