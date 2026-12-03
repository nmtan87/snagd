#!/usr/bin/env python3
"""Snagd Telegram bot — the user-facing front door.

Long-polls Telegram for commands and runs the /newhunt wizard, writing hunts into
the same snagd.db the poller (run.py) reads. Run this as its own process alongside
`run.py --loop`:

    python bot.py            # serve the bot (Ctrl-C to stop)

The command/wizard logic lives in snagd/telegrambot.py (and is unit-tested); this
file is just the getUpdates/sendMessage I/O loop.
"""

from __future__ import annotations

import logging
import sys

import requests

from snagd.config import load_settings
from snagd.db import HuntDB
from snagd.notifier import TelegramNotifier
from snagd.telegrambot import handle_message

log = logging.getLogger("snagd.bot")


def _extract(update: dict):
    """Pull (chat_id, username, text) out of an update, or None if it's not a
    message we handle (edited messages, channel posts, etc.)."""
    msg = update.get("message")
    if not msg:
        return None
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return None
    username = chat.get("username") or chat.get("first_name") or ""
    return int(chat_id), str(username), msg.get("text")


def serve(token: str, db: HuntDB, poll_timeout: int = 25) -> int:
    api = f"https://api.telegram.org/bot{token}"
    notifier = TelegramNotifier(token)
    states: dict = {}                       # chat_id -> in-progress wizard state
    offset = int(db.get_meta("offset", "0"))
    log.info("Bot up. Long-polling Telegram (offset=%d). Ctrl-C to stop.", offset)

    while True:
        try:
            r = requests.get(
                f"{api}/getUpdates",
                params={"offset": offset, "timeout": poll_timeout},
                timeout=poll_timeout + 10,
            )
            r.raise_for_status()
            updates = r.json().get("result", []) or []
        except KeyboardInterrupt:
            log.info("Stopped.")
            return 0
        except Exception as e:  # noqa: BLE001 — network blips must not kill the bot
            log.warning("getUpdates failed: %s", e)
            continue

        for update in updates:
            offset = max(offset, int(update["update_id"]) + 1)
            extracted = _extract(update)
            if extracted is None:
                continue
            chat_id, username, text = extracted
            try:
                reply = handle_message(db, states, chat_id, username, text)
            except Exception as e:  # noqa: BLE001 — one bad message must not kill the bot
                log.exception("handler error for chat %s: %s", chat_id, e)
                reply = "Something went wrong handling that. Try /help."
            if reply:
                notifier.send(reply, chat_id, disable_preview=True)

        db.set_meta("offset", offset)


def main(argv=None) -> int:
    import argparse

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    parser = argparse.ArgumentParser(description="Snagd Telegram bot")
    parser.add_argument("--env", default=".env")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--db", default="snagd.db")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    settings = load_settings(args.config, args.env)
    if not settings.telegram_token:
        print("Set TELEGRAM_BOT_TOKEN in .env first.")
        return 1

    db = HuntDB(args.db)
    try:
        return serve(settings.telegram_token, db)
    except KeyboardInterrupt:
        log.info("Stopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
