"""Markets Snagd can hunt in. One code per country, mapping to each site's local version.

eBay: Browse API marketplace ids. Vinted: country domain. Depop: country code.
None = that site has no local market there (the hunt just skips it).
"""
from __future__ import annotations

COUNTRIES = {
    #     name               currency  symbol  eBay        Vinted domain      Depop  locale
    "GB": ("United Kingdom", "GBP", "£", "EBAY_GB", "vinted.co.uk", "gb", "en-GB"),
    "US": ("United States",  "USD", "$", "EBAY_US", "vinted.com",   "us", "en-US"),
    "IE": ("Ireland",        "EUR", "€", "EBAY_IE", "vinted.ie",    "ie", "en-IE"),
    "FR": ("France",         "EUR", "€", "EBAY_FR", "vinted.fr",    "fr", "fr-FR"),
    "DE": ("Germany",        "EUR", "€", "EBAY_DE", "vinted.de",    "de", "de-DE"),
    "NL": ("Netherlands",    "EUR", "€", "EBAY_NL", "vinted.nl",    None, "nl-NL"),
    "BE": ("Belgium",        "EUR", "€", "EBAY_BE", "vinted.be",    None, "fr-BE"),
    "IT": ("Italy",          "EUR", "€", "EBAY_IT", "vinted.it",    "it", "it-IT"),
    "ES": ("Spain",          "EUR", "€", "EBAY_ES", "vinted.es",    None, "es-ES"),
    "AT": ("Austria",        "EUR", "€", "EBAY_AT", "vinted.at",    None, "de-AT"),
    "DK": ("Denmark",        "DKK", "kr", None,     "vinted.dk",    None, "da-DK"),
    "SE": ("Sweden",         "SEK", "kr", None,     "vinted.se",    None, "sv-SE"),
}
DEFAULT = "GB"


def info(code: str | None) -> dict:
    code = (code or DEFAULT).upper()
    name, cur, sym, ebay, vinted, depop, locale = COUNTRIES.get(code, COUNTRIES[DEFAULT])
    return {"code": code if code in COUNTRIES else DEFAULT, "name": name, "currency": cur, "symbol": sym,
            "ebay": ebay, "vinted": vinted, "depop": depop, "locale": locale}


def symbol_for(currency: str | None) -> str:
    return {"GBP": "£", "USD": "$", "EUR": "€", "DKK": "kr ", "SEK": "kr "}.get(currency or "", "")
