"""Decide whether a listing genuinely matches a hunt.

The marketplace query already does coarse keyword matching; this layer applies
the precise filters (price band, size, required/excluded words) so the user only
gets pinged for things they'd actually want.
"""

from __future__ import annotations

import re

from .models import Hunt, Listing


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def contains_term(haystack: str, term: str) -> bool:
    """Whole-term match (word-boundaried) so 'ar' doesn't match inside 'arcteryx'.

    Multi-word / hyphenated terms like 'retro-x' or 'beta ar' work too, because
    the boundaries are only required at the outer edges of the whole term.
    """
    term = _normalize(term)
    if not term:
        return True
    pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
    return re.search(pattern, _normalize(haystack)) is not None


def _size_tokens(text: str) -> set:
    """Pull size-ish tokens out of free text, e.g. 'Size M', 'UK 10', 'Large'."""
    return set(re.findall(r"[a-z0-9]+", _normalize(text)))


def size_matches(listing: Listing, sizes: list) -> bool:
    if not sizes:
        return True
    fields = [listing.size or "", listing.title or ""]
    haystack = _normalize(" ".join(fields))
    title_tokens = _size_tokens(" ".join(fields))
    for s in sizes:
        sn = _normalize(s)
        if not sn:
            continue
        # Short sizes (S, M, L, XL) must match as a whole token so 'M' doesn't
        # match inside 'medium'/'small'. Longer sizes can match as substrings.
        if len(sn) <= 3:
            if sn in title_tokens:
                return True
        else:
            if sn in haystack:
                return True
    return False


# ---- quality rules that apply to every hunt (Dec 2026) ----
# Words that mark a listing as fake, whatever the hunt says.
FAKE_WORDS = ["superclone", "super clone", "clone", "replica", "reps", "1:1", "1 1 quality",
              "fake", "counterfeit", "dupe", "inspired", "unbranded"]
# Gender words. A hunt that names one gender skips listings that name the other.
MENS = ["men", "mens", "men's", "male", "man's", "gents", "gent's"]
WOMENS = ["women", "womens", "women's", "woman's", "ladies", "ladys", "lady's", "female", "wmns"]
# A hunt for a garment skips accessories (unless the hunt itself asks for one).
GARMENTS = ["jacket", "coat", "parka", "puffer", "gilet", "vest", "bodywarmer", "fleece", "hoodie",
            "jumper", "sweater", "cardigan", "shirt", "trousers", "jeans", "shorts", "dress", "skirt",
            "anorak", "windbreaker", "smock", "blazer", "top", "pullover", "zip up", "zip-up"]
ACCESSORIES = ["mitten", "mittens", "glove", "gloves", "hat", "hats", "beanie", "cap", "scarf", "socks",
               "backpack", "keyring", "keychain", "sticker", "stickers", "hanger", "tags only", "label only",
               "headband", "earmuffs", "balaclava", "snood"]


def _hunt_text(hunt: Hunt) -> str:
    return " ".join([hunt.name or "", hunt.query or ""] + list(hunt.require_all) + list(hunt.also_search))


def _any(text: str, words) -> bool:
    return any(contains_term(text, w) for w in words)


def quality_reject(listing: Listing, hunt: Hunt) -> str:
    """Reason to drop a listing the hunt's own filters let through, or '' to keep it."""
    title, want = listing.title or "", _hunt_text(hunt)
    if _any(title, FAKE_WORDS) and not _any(want, FAKE_WORDS):
        return "fake"
    if _any(want, MENS) and not _any(want, WOMENS) and _any(title, WOMENS):
        return "other gender"
    if _any(want, WOMENS) and not _any(want, MENS) and _any(title, MENS):
        return "other gender"
    if _any(want, GARMENTS) and not _any(want, ACCESSORIES):
        if _any(title, ACCESSORIES) and not _any(title, GARMENTS):   # "...jacket with hood and cap" stays
            return "accessory"
    return ""


def matches(listing: Listing, hunt: Hunt) -> bool:
    title = listing.title or ""

    for word in hunt.require_all:
        if word and not contains_term(title, word):
            return False

    want = _hunt_text(hunt)
    for word in hunt.exclude:
        # an exclude word the hunt itself asks for (e.g. "kids" in "kids beanie") doesn't apply
        if word and contains_term(title, word) and not contains_term(want, word):
            return False

    if quality_reject(listing, hunt):
        return False

    if listing.price is not None:
        if hunt.max_price is not None and listing.price > hunt.max_price:
            return False
        if hunt.min_price is not None and listing.price < hunt.min_price:
            return False

    if not size_matches(listing, hunt.sizes):
        return False

    return True


def color_flags(listing: Listing, colors: list) -> list:
    """Return which wanted colours appear in the listing text.

    Colour is often missing from titles, so this is used to FLAG (not filter)
    a listing — the alert tells the user 'navy ✓' or 'colour not stated'.
    """
    if not colors:
        return []
    haystack = " ".join([listing.title or "", listing.description or "",
                         listing.brand or "", listing.size or ""])
    return [c for c in colors if contains_term(haystack, c)]
