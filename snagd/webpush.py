"""Alert routing: Telegram users get Telegram, web-app users get phone push.

Wraps the existing TelegramNotifier, so the bot and review mode keep working
unchanged. Engine._deliver calls deliver(listing, hunt, text, target) when the
notifier has it; anything else falls through to send(text, chat_id).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time

from . import web_accounts as wa

log = logging.getLogger("snagd.webpush")
SOURCE_LABELS = {"ebay": "eBay", "vinted": "Vinted", "depop": "Depop"}


def send_push(db_path: str, account_id: int, payload: dict) -> int:
    """Web Push to every device on the account. Dead subscriptions are pruned."""
    pub, priv = os.environ.get("VAPID_PUBLIC_KEY"), os.environ.get("VAPID_PRIVATE_KEY")
    if not (pub and priv):
        log.info("push skipped (no VAPID keys): %s", payload.get("title"))
        return 0
    from pywebpush import WebPushException, webpush
    c = wa.connect(db_path)
    ok = 0
    for s in c.execute("SELECT * FROM web_push_subs WHERE account_id=?", (account_id,)).fetchall():
        try:
            webpush(subscription_info={"endpoint": s["endpoint"], "keys": {"p256dh": s["p256dh"], "auth": s["auth"]}},
                    data=json.dumps(payload), vapid_private_key=priv,
                    vapid_claims={"sub": os.environ.get("VAPID_CONTACT", "mailto:hello@snagd.uk")},
                    ttl=3600, headers={"Urgency": "high"})
            ok += 1
        except WebPushException as e:
            if getattr(e.response, "status_code", None) in (404, 410):
                c.execute("DELETE FROM web_push_subs WHERE id=?", (s["id"],))
            else:
                log.warning("push to account %s failed: %s", account_id, e)
    return ok


class RoutingNotifier:
    def __init__(self, telegram, db_path: str):
        self.telegram = telegram          # TelegramNotifier | None
        self.db_path = db_path

    def is_primed(self, hunt_id, source: str) -> bool:
        if hunt_id is None:
            return True
        return wa.connect(self.db_path).execute(
            "SELECT 1 FROM web_source_primed WHERE hunt_id=? AND source=?", (hunt_id, source)).fetchone() is not None

    def hunt_done(self, hunt, ok_sources=()) -> None:
        """Called by the engine after each hunt's search with the sites that actually
        returned listings. A site's first successful search primes it for that hunt;
        a site that errored (403, outage) stays unprimed until it works."""
        if hunt.id is None or not wa.is_web_chat(hunt.chat_id):
            return
        c = wa.connect(self.db_path)
        for src in ok_sources:
            c.execute("INSERT OR IGNORE INTO web_source_primed VALUES (?,?,?)", (hunt.id, src, time.time()))

    # Plain-text path (bot replies, test messages, review mode).
    def send(self, text: str, chat_id, disable_preview: bool = False) -> bool:
        if wa.is_web_chat(chat_id):
            log.debug("plain text for web account %s dropped: %s", chat_id, text[:60])
            return False
        return self.telegram.send(text, chat_id, disable_preview) if self.telegram else False

    def deliver(self, listing, hunt, text: str, target) -> bool:
        acct = wa.account_for(target)
        if acct is None:
            return self.send(text, target)
        comp = next((ln for ln in text.splitlines() if ln.startswith("📊")), "")
        c = wa.connect(self.db_path)
        initial = not self.is_primed(hunt.id, listing.source)
        cur = c.execute(
            """INSERT OR IGNORE INTO web_alerts (account_id, hunt_id, hunt_name, uid, source, title, price,
               currency, size, brand, url, image, comp, ts, initial) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (acct, hunt.id, hunt.name, listing.uid, listing.source, listing.title, listing.price,
             listing.currency, listing.size, listing.brand, listing.url, listing.image, comp or None,
             time.time(), int(initial)))
        if not cur.rowcount:
            return False
        if initial:
            return True            # already live when the hunt started: feed only, no push
        from .countries import symbol_for
        price = f"{symbol_for(listing.currency)}{listing.price:g}" if listing.price is not None else ""
        bits = [b for b in (price, SOURCE_LABELS.get(listing.source, listing.source),
                            f"size {listing.size}" if listing.size else "") if b]
        body = f"{listing.title}\n{' · '.join(bits)}"
        if comp:
            body += "\n" + re.sub(r"^📊\s*", "", comp)
        send_push(self.db_path, acct, {"title": f"🎯 {hunt.name}", "body": body, "url": f"/go/{cur.lastrowid}",
                                       "image": listing.image or "", "tag": listing.uid})
        return True
