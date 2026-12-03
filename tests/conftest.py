"""Tests must never see the real .env on the server (live proxy, push keys, Stripe, email).
Settings are loaded with os.environ.setdefault, so pinning them here first wins."""
import os

for key in ("SCRAPE_PROXY", "PROXY_BUDGET_GB", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "VAPID_PUBLIC_KEY",
            "VAPID_PRIVATE_KEY", "RESEND_API_KEY", "STRIPE_PAYMENT_LINK", "STRIPE_WEBHOOK_SECRET", "OWNER_EMAIL",
            "EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "STATUS_KEY", "BACKUP_COPY_DIR"):
    os.environ[key] = ""
os.environ["DEPOP_EVERY"] = "1"
os.environ["HUNT_DAYS"] = "14"
os.environ["IDLE_DAYS"] = "21"
