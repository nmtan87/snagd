#!/usr/bin/env python3
"""Snagd alert engine CLI.

Examples:
    python run.py --once            # one poll cycle, send alerts
    python run.py --loop            # poll forever at the configured interval
    python run.py --prime           # record current listings WITHOUT alerting
    python run.py --test-telegram    # send yourself a test message
    python run.py --whoami           # print recent chat ids hitting your bot
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time

from snagd.config import load_settings
from snagd.db import HuntDB
from snagd.engine import Engine
from snagd.models import Hunt
from snagd.notifier import TelegramNotifier
from snagd.observations import ObservationStore
from snagd.store import SeenStore


def build_notifier(settings) -> TelegramNotifier | None:
    if settings.telegram_token:
        return TelegramNotifier(settings.telegram_token)
    return None


def cmd_import_yaml(settings, db: HuntDB) -> int:
    """Seed the hunts from config.yaml into the DB as your own user.

    Lets you carry your existing hunts over and stay a live user after the move
    off the YAML config. Needs TELEGRAM_CHAT_ID set (that's 'you').
    """
    if not settings.telegram_chat_id:
        print("Set TELEGRAM_CHAT_ID in .env first — that's the user the hunts import under.")
        return 1
    if not settings.hunts:
        print("No hunts found in config.yaml — nothing to import.")
        return 1
    chat_id = int(settings.telegram_chat_id)
    db.upsert_user(chat_id, "owner")
    for hunt in settings.hunts:
        hid = db.add_hunt(chat_id, hunt)
        print(f"  imported #{hid}: {hunt.name}")
    print(f"\n✅ Imported {len(settings.hunts)} hunt(s) for chat id {chat_id}.")
    return 0


def cmd_add_hunt(db: HuntDB) -> int:
    """Add a pilot buyer's grail to the DB (multi-user, DB-backed). Auto-seeds a
    whole-word junk exclude list so packaging/kids/accessory matches are filtered."""
    SEED_EXCLUDE = ["kids", "baby", "boys", "girls", "cap", "beanie",
                    "bag", "tote", "socks", "keyring", "dupe", "inspired"]

    def csv_in(p):
        raw = input(p).strip()
        return [x.strip() for x in raw.split(",") if x.strip()]

    print("\nAdd a pilot grail (Enter to skip optional fields).\n")
    chat_id = input("Buyer Telegram chat id (or any number as a label for review mode): ").strip()
    if not chat_id.lstrip("-").isdigit():
        print("Need a numeric chat id / label.")
        return 1
    username = input("Buyer name/label: ").strip() or "pilot"
    name = input("Hunt name (e.g. 'Navy Zimmermann midi M'): ").strip()
    query = input("Brand to search (e.g. 'Zimmermann'): ").strip()
    if not name or not query:
        print("Name and brand are required.")
        return 1
    require_all = csv_in("Must-have words in title (e.g. dress, midi) [optional]: ")
    sizes = csv_in("Sizes (e.g. M, 10) [optional]: ")
    colors = csv_in("Colours to flag (e.g. navy) [optional]: ")
    extra_excl = csv_in("Extra exclude words [optional]: ")
    max_price = input("Max price [optional]: ").strip()
    sources = csv_in("Sources [default ebay, vinted, depop]: ") or ["ebay", "vinted", "depop"]

    d = {
        "name": name, "query": query, "require_all": require_all, "sizes": sizes,
        "colors": colors, "sources": sources,
        "exclude": sorted(set(SEED_EXCLUDE + extra_excl)),
    }
    if max_price:
        d["max_price"] = max_price
    db.upsert_user(int(chat_id), username)
    hid = db.add_hunt(int(chat_id), Hunt.from_dict(d))
    print(f"\n✅ Added grail #{hid} '{name}' for {username} (chat {chat_id}).")
    print(f"   searching: {query} | sizes {sizes or 'any'} | excludes seeded ({len(d['exclude'])} terms)")
    return 0


def cmd_whoami(settings) -> int:
    import requests

    if not settings.telegram_token:
        print("Set TELEGRAM_BOT_TOKEN in .env first.")
        return 1
    r = requests.get(
        f"https://api.telegram.org/bot{settings.telegram_token}/getUpdates", timeout=20
    )
    r.raise_for_status()
    seen = {}
    for upd in r.json().get("result", []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat", {})
        if chat.get("id"):
            seen[chat["id"]] = chat.get("username") or chat.get("title") or chat.get("first_name")
    if not seen:
        print("No messages yet. Send a message to your bot, then re-run --whoami.")
        return 1
    print("Chat ids that have messaged your bot:")
    for cid, who in seen.items():
        print(f"  {cid}  ({who})")
    return 0


def main(argv=None) -> int:
    # Windows consoles default to cp1252 and crash on emoji (✅ 📊). Force UTF-8.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001 — older/odd streams; best-effort
            pass

    parser = argparse.ArgumentParser(description="Snagd alert engine")
    parser.add_argument("--once", action="store_true", help="run one poll cycle")
    parser.add_argument("--loop", action="store_true", help="poll forever")
    parser.add_argument("--prime", action="store_true", help="record current listings, no alerts")
    parser.add_argument("--test-telegram", action="store_true", help="send a test Telegram message")
    parser.add_argument("--whoami", action="store_true", help="list chat ids messaging your bot")
    parser.add_argument("--add", action="store_true", help="interactively add a hunt to config.yaml")
    parser.add_argument("--add-hunt", action="store_true",
                        help="interactively add a pilot buyer's grail to the DB")
    parser.add_argument("--import-yaml", action="store_true",
                        help="seed config.yaml hunts into the DB under your TELEGRAM_CHAT_ID")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--env", default=".env")
    parser.add_argument("--db", default="snagd.db")
    parser.add_argument("--comps-db", default="comps.db",
                        help="proprietary price-history store (grown by the live loop)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    from logging.handlers import RotatingFileHandler
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%d/%m %H:%M:%S",
        handlers=[logging.StreamHandler(),
                  # keep a file too, so source failures (eBay/Depop/Vinted) are visible later
                  RotatingFileHandler("poller_log.txt", maxBytes=2_000_000, backupCount=2, encoding="utf-8")],
    )

    if args.add:
        from snagd.addhunt import add_hunt_interactive
        return add_hunt_interactive(args.config)

    settings = load_settings(args.config, args.env)

    if args.whoami:
        return cmd_whoami(settings)

    notifier = build_notifier(settings)

    if args.test_telegram:
        if not notifier:
            print("Telegram not configured — set TELEGRAM_BOT_TOKEN.")
            return 1
        if not settings.telegram_chat_id:
            print("Set TELEGRAM_CHAT_ID in .env to test a send to yourself.")
            return 1
        ok = notifier.send("✅ Snagd test alert — your bot is wired up correctly.",
                           settings.telegram_chat_id)
        print("Sent." if ok else "Failed — check token/chat id.")
        return 0 if ok else 1

    db = HuntDB(args.db)
    # Route alerts: Telegram users -> Telegram, web-app accounts -> phone push.
    from snagd.webpush import RoutingNotifier
    notifier = RoutingNotifier(notifier, args.db)

    if args.add_hunt:
        return cmd_add_hunt(db)

    if args.import_yaml:
        return cmd_import_yaml(settings, db)

    if notifier is None:
        logging.warning("Telegram not configured; matches will be logged but not pushed.")

    obs = ObservationStore(args.comps_db)
    review_chat_id = os.environ.get("SNAGD_REVIEW_CHAT_ID") or None
    if review_chat_id:
        logging.info("Review mode ON — alerts route to chat %s for you to forward.", review_chat_id)
    store = SeenStore(args.db)
    engine = Engine(settings, store, db, notifier, obs=obs, review_chat_id=review_chat_id)

    active_hunts = len(db.all_active_hunts())

    if args.prime:
        n = engine.run_once(prime=True)
        logging.info("Primed %d existing listings across %d hunts (no alerts sent).",
                     n, active_hunts)
        return 0

    if args.loop:
        interval = settings.poll_interval_seconds
        logging.info("Looping every %ds. Watching %d hunts. Ctrl-C to stop.",
                     interval, active_hunts)
        try:
            while True:
                found = engine.run_once()
                logging.info("Cycle done — %d new match(es). Sleeping %ds.", found, interval)
                time.sleep(interval)
        except KeyboardInterrupt:
            logging.info("Stopped.")
            return 0

    # default: --once
    found = engine.run_once()
    logging.info("Done — %d new match(es).", found)
    return 0


if __name__ == "__main__":
    sys.exit(main())
