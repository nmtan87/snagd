"""Load hunts from YAML and secrets from the environment (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from .models import Hunt


def load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader — no external dependency. Existing env wins."""
    p = Path(path)
    if not p.exists():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


@dataclass
class Settings:
    poll_interval_seconds: int
    hunts: list[Hunt]
    # secrets / source config
    telegram_token: Optional[str]
    telegram_chat_id: Optional[str]
    ebay_client_id: Optional[str]
    ebay_client_secret: Optional[str]
    ebay_marketplace: str
    vinted_domain: str
    depop_country: str
    depop_currency: str


def load_settings(config_path: str = "config.yaml", env_path: str = ".env") -> Settings:
    load_dotenv(env_path)

    # Hunts now live in the DB (per user, via the bot). config.yaml is optional —
    # it's only seed data for `run.py --import-yaml`. A missing/empty file is fine.
    cfg_file = Path(config_path)
    raw = {}
    if cfg_file.exists():
        raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}

    hunts = [Hunt.from_dict(h) for h in raw.get("hunts", [])]

    return Settings(
        poll_interval_seconds=int(raw.get("poll_interval_seconds", 180)),
        hunts=hunts,
        telegram_token=os.environ.get("TELEGRAM_BOT_TOKEN") or None,
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID") or None,
        ebay_client_id=os.environ.get("EBAY_CLIENT_ID") or None,
        ebay_client_secret=os.environ.get("EBAY_CLIENT_SECRET") or None,
        ebay_marketplace=os.environ.get("EBAY_MARKETPLACE", "EBAY_GB"),
        vinted_domain=os.environ.get("VINTED_DOMAIN", "vinted.co.uk"),
        depop_country=os.environ.get("DEPOP_COUNTRY", "gb"),
        depop_currency=os.environ.get("DEPOP_CURRENCY", "GBP"),
    )
