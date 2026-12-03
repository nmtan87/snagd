# Snagd web app (on top of this engine)

The app is the sign-up and alerts front end. This engine is still the only thing that polls.

```
phone / browser ──> snagd/webapi.py ──writes──> snagd.db (users, hunts) <──reads── run.py --loop
                         ▲                                                     │ match (synonyms, Depop,
                         └──── alerts feed ◄── web_alerts ◄── RoutingNotifier ◄┘ colour flags, comp line)
                                    phone push ◄──────────────┘   Telegram users ──► Telegram, unchanged
```

- Web accounts get a synthetic chat id in `users`, so their hunts sit in the same `hunts` table as bot users' hunts and run in the same poll cycle.
- `RoutingNotifier` (snagd/webpush.py) sends those accounts' alerts as Web Push and saves them to the in-app feed. Real Telegram chat ids still go to Telegram, and review mode still works.
- Engine changes are small: one `if` in `Engine._deliver`, and `run.py` wraps the notifier.

## Run it on this PC

1. Double-click **start_web.cmd**. The first time, it installs the packages, creates `.env` and generates the push keys. Then it opens http://localhost:8000.
2. Double-click **start_poller.cmd**. This is your normal `run.py --loop` with automatic restart.

Sign up in the browser, add a hunt and turn on alerts. Push works on localhost in desktop Chrome. Phones need https, so deploy first.

## Put it online at app.snagd.uk (from this PC)

Double-click **start_tunnel.cmd** with start_web.cmd and start_poller.cmd running.
The first time, it installs cloudflared and opens a browser: sign in to Cloudflare and pick
**snagd.uk**. It then creates the tunnel and the `app.snagd.uk` address. After that the app
is live at https://app.snagd.uk for as long as the three windows are open and the PC is awake.
The poller keeps searching from your home connection, which Vinted accepts.

On a phone: open https://app.snagd.uk. On iPhone, use Safari: Share → Add to Home Screen,
open Snagd from the home screen, then Account → Turn on alerts.

## Deploy to a server (later)

You need a small server with both processes, the same folder and the same `snagd.db`. Point `app.snagd.uk` at it, put Caddy in front for https, and set `PUBLIC_URL` plus the Stripe keys in `.env`.

Vinted blocks datacenter IPs, as noted in HANDTEST.md, so either:

- set a residential proxy for Vinted on the server, or
- keep the **poller on this PC**. The server only needs the web app, but both then need the same database, so the simplest version is to run the poller on the server with a proxy.

## Tests
`python -m pytest tests` runs 42 tests: the engine's 36 plus 6 for the web app.


## Running it unattended

- **start_all.cmd** starts everything (web app, poller, tunnel, watchdog) in minimised windows. It's safe to run again because it stops old copies first.
- **install_autostart.cmd** (run once) makes start_all.cmd run every time you sign in to Windows.
- **Watchdog** (`snagd/watchdog.py`) checks every 5 minutes. If the poller stalls, the web app or tunnel goes down, or a site fails every search for 30 minutes, it pushes a warning to OWNER_EMAIL's phone, and an "all clear" when it recovers. It restarts the web app and tunnel itself. Log: `watchdog_log.txt`.
- **Backups:** every night at about 03:00, `backups/snagd-YYYY-MM-DD.db` is written, and the last 14 are kept. Set BACKUP_COPY_DIR in .env, for example to a OneDrive folder, for an off-PC copy.
- **watchdog_test.cmd** sends a test warning to your phone.
