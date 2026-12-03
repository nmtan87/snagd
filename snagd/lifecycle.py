"""Auto-stops for web hunts, run by the watchdog every few minutes.

* "Still hunting?" push ~2 days before a hunt's expiry (once per hunt per term)
* accounts that haven't opened Snagd for IDLE_DAYS get their hunts paused, with one push
Expiry itself needs no job: the poller skips hunts past expires_at (db.all_active_hunts).
"""
from __future__ import annotations

import os
import time

from . import web_accounts as wa
from .webpush import send_push

REMIND_BEFORE = 2 * 86400


def run(db_path: str, now: float | None = None, push=send_push) -> dict:
    now = now or time.time()
    c = wa.connect(db_path)
    reminded = paused = 0

    due = c.execute("""SELECT id, chat_id, name FROM hunts
                       WHERE active=1 AND reminded=0 AND chat_id < ? AND expires_at IS NOT NULL
                         AND expires_at > ? AND expires_at <= ?""",
                    (wa.WEB_CHAT_BASE, now, now + REMIND_BEFORE)).fetchall()
    for h in due:
        acct = wa.account_for(h["chat_id"])
        push(db_path, acct, {"title": "⏳ Still hunting?",
                             "body": f"“{h['name']}” stops in 2 days. Tap to keep it going.",
                             "url": "/#/hunts", "tag": f"expiry-{h['id']}"})
        c.execute("UPDATE hunts SET reminded=1 WHERE id=?", (h["id"],))
        reminded += 1

    idle_after = int(os.environ.get("IDLE_DAYS", "21")) * 86400
    idle = c.execute("""SELECT a.id FROM web_accounts a
                        WHERE a.idle_paused_at IS NULL AND COALESCE(a.last_seen, a.created_at) < ?""",
                     (now - idle_after,)).fetchall()
    for a in idle:
        cid = wa.chat_id_for(a["id"])
        n = c.execute("UPDATE hunts SET active=0 WHERE chat_id=? AND active=1", (cid,)).rowcount
        c.execute("UPDATE web_accounts SET idle_paused_at=? WHERE id=?", (now, a["id"]))
        if n:
            push(db_path, a["id"], {"title": "Snagd paused your hunts",
                                    "body": "You've been away a while, so we've paused your hunts. Open Snagd to restart them.",
                                    "url": "/#/hunts", "tag": "idle-pause"})
            paused += n
    return {"reminded": reminded, "paused_hunts": paused}
