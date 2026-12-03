"""Telegram notifier. format_message() is pure (and unit-tested); send() does I/O."""

from __future__ import annotations

import html
import logging

import requests

from .matcher import color_flags
from .models import Hunt, Listing

log = logging.getLogger("snagd.notifier")

SOURCE_LABELS = {"ebay": "eBay", "vinted": "Vinted", "depop": "Depop"}


def _price_str(listing: Listing) -> str:
    if listing.price is None:
        return "price n/a"
    symbol = {"GBP": "£", "USD": "$", "EUR": "€", "DKK": "kr ", "SEK": "kr "}.get(listing.currency or "", "")
    if symbol:
        return f"{symbol}{listing.price:g}"
    return f"{listing.price:g} {listing.currency or ''}".strip()


def format_message(listing: Listing, hunt: Hunt) -> str:
    """Build the Telegram message (HTML parse mode)."""
    src = SOURCE_LABELS.get(listing.source, listing.source.title())
    title = html.escape(listing.title or "(no title)")
    lines = [
        f"🎯 <b>Snagd — {html.escape(hunt.name)}</b>",
        "",
        f"{title}",
        f"{_price_str(listing)} · {src}",
    ]

    bits = []
    if listing.size:
        bits.append(f"size {html.escape(str(listing.size))}")
    if listing.brand:
        bits.append(html.escape(str(listing.brand)))
    if bits:
        lines.append(" · ".join(bits))

    # Colour is flagged, never filtered — tell the user what we could tell.
    if hunt.colors:
        found = color_flags(listing, hunt.colors)
        if found:
            lines.append(f"🎨 colour: {html.escape(', '.join(found))} ✓")
        else:
            lines.append("🎨 colour not stated — check the photo")

    if listing.url:
        lines.append("")
        lines.append(f'<a href="{html.escape(listing.url, quote=True)}">View listing →</a>')
    return "\n".join(lines)


class TelegramNotifier:
    """Sends to whichever chat_id is given per call — one notifier, many users.

    `disable_preview` is off for alerts (we want the listing photo to unfurl) but
    the bot passes it on for plain command replies.
    """

    def __init__(self, token: str):
        self.token = token
        self.api = f"https://api.telegram.org/bot{token}"

    def send(self, text: str, chat_id, disable_preview: bool = False) -> bool:
        try:
            r = requests.post(
                f"{self.api}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": disable_preview,
                },
                timeout=20,
            )
            r.raise_for_status()
            return True
        except Exception as e:  # noqa: BLE001
            log.error("Telegram send to %s failed: %s", chat_id, e)
            return False

    def notify(self, listing: Listing, hunt: Hunt, chat_id) -> bool:
        return self.send(format_message(listing, hunt), chat_id)
