# Snagd — alert engine

Watches **eBay**, **Vinted** and **Depop** for the exact pieces you're hunting and
pings you on **Telegram** the moment a match lists. **Multi-user**: people sign up
and manage their own hunts by chatting with the bot — no YAML, no admin.

## Two processes

Snagd runs as two small processes sharing one SQLite file (`snagd.db`, WAL mode):

| Process | File | Job |
|---------|------|-----|
| **Poller** | `run.py --loop` | polls the marketplaces, matches every user's hunts, sends alerts |
| **Bot** | `bot.py` | the front door — users `/start`, `/newhunt`, `/myhunts`, etc. |

Hunts live in the DB (per user), written by the bot and read by the poller. The old
`config.yaml` is now just optional seed data (`run.py --import-yaml`).

## How it works

For every active hunt (across all users), each poll cycle:

1. searches each marketplace for your query — and its **synonyms** (so "gilet" also
   catches "vest"), newest-first,
2. filters results by price band, size, and required/excluded words,
3. **flags** colour (without filtering on it — see below),
4. checks a local SQLite store so a user is alerted **once** per (hunt, listing) —
   two users hunting the same thing each still get their own alert,
5. pushes new matches to the hunt owner's Telegram.

```
hunts (db, all users)  ->  sources x query-variants  ->  matcher (+colour flag)
                       ->  seen-store (dedupe per hunt)  ->  Telegram (per owner)
```

## Source reality check

- **eBay** — official Browse API. Reliable and allowed. Needs free API keys.
- **Vinted / Depop** — no public API; uses the sites' internal endpoints. Best-effort,
  against their ToS, can break or rate-limit without notice. Failures are swallowed so
  one bad source never stops the others.

## On "the instant it lists"

This **polls**; it doesn't get a live push (no marketplace offers that to third
parties). So detection time = your poll interval + the site's own indexing lag. At
`poll_interval_seconds: 120` you'll know within ~2 minutes — faster than any human
refreshing by hand across three sites, which is the real edge. Don't poll every few
seconds: Vinted/Depop will block you. (Truly sub-minute, at-scale detection needs a
different architecture — a central ingester polling each site's "newest" feed once and
matching against everyone's hunts — which is the production design, not this MVP.)

## Setup

### 1. Install
```bash
cd alert-engine
pip install -r requirements.txt   # Python 3.10+
```

### 2. Telegram bot (for alerts)
1. Message **@BotFather**, send `/newbot`, copy the **bot token**.
2. Open a chat with your new bot and send it any message (a bot can't message you
   until you've messaged it first).
3. Put the token in `.env`, then run `python run.py --whoami` to get your chat id.

### 3. eBay API keys (for the eBay source)
1. Sign up at https://developer.ebay.com → **Application Keys** → create a
   **Production** keyset.
2. Use the **App ID (Client ID)** and **Cert ID (Client Secret)**.

### 4. Configure
```bash
cp .env.example .env                  # tokens/keys
cp config.example.yaml config.yaml    # your hunts
```

Add hunts the easy way:
```bash
python run.py --add                   # interactive — no YAML editing
```

Or by hand. A hunt:
```yaml
- name: "Patagonia navy gilet — M"
  query: "patagonia gilet"      # searched + synonym-expanded (gilet/vest/bodywarmer)
  also_search: ["patagonia nano puff"]   # extra raw queries (optional)
  expand_synonyms: true          # default true; set false to disable expansion
  colors: ["navy", "blue"]       # FLAGGED, not filtered (see below)
  sizes: ["M", "Medium"]         # only alert for these sizes
  require_all: ["gilet"]         # every word must be in the title (whole-word)
  exclude: ["kids", "dog"]       # reject if any appear
  max_price: 90
  min_price: 20                  # floor — filters obvious fakes
  sources: ["ebay", "vinted", "depop"]
```

**Why colour is flagged, not filtered:** most listings leave colour out of the title,
so filtering on "navy" would throw away good matches. Instead the alert tells you
`🎨 colour: navy ✓` when it's stated, or `🎨 colour not stated — check the photo`
otherwise. The alert includes the listing photo + link, so you decide in two seconds.

**Matching notes:** `require_all`/`exclude` match whole words, so `"ar"` won't match
inside "Arcteryx". Short sizes (`S`/`M`/`L`/`XL`) match as whole tokens; longer ones
(`Medium`) as substrings.

### 5. Test the wiring
```bash
python run.py --test-telegram         # sends you a test message
```

### 6. Start the bot (the front door)
```bash
python bot.py                         # long-polls Telegram; serves /newhunt etc.
```
Now message your bot:

| Command | Does |
|---------|------|
| `/start` | register + show help |
| `/newhunt` | add a hunt (a short guided Q&A) |
| `/myhunts` | list your hunts with their ids |
| `/delete <id>` | remove a hunt |
| `/pause` / `/resume` | mute / unmute all your alerts (hunts kept) |
| `/cancel` | abort a half-finished `/newhunt` |

Bringing your own existing hunts over from `config.yaml` (optional):
```bash
python run.py --import-yaml           # seeds them under your TELEGRAM_CHAT_ID
```

### 7. First run — prime, then go
On first run there are already many live listings; prime first (records them silently),
then loop so users only get genuinely *new* listings:
```bash
python run.py --prime                 # record current listings, no alerts
python run.py --loop                  # poll forever at poll_interval_seconds
```

All commands:
```bash
python bot.py                         # serve the Telegram bot (run alongside the poller)
python run.py --loop                  # poll forever (the alert engine)
python run.py --once                  # single cycle (good for cron)
python run.py --prime                 # record current listings, no alerts
python run.py --import-yaml           # seed config.yaml hunts into the DB (you)
python run.py --add                   # add a hunt to config.yaml (legacy, single-user)
python run.py --whoami                # chat ids that messaged your bot
python run.py --test-telegram         # send yourself a test alert
python run.py -v --once               # verbose
```

## Keeping it running

Both processes run side by side on a cheap always-on VPS (£4-5/mo), each as its own
systemd unit so they restart independently:

```ini
# /etc/systemd/system/snagd-poller.service
[Unit]
Description=Snagd alert poller
After=network-online.target

[Service]
WorkingDirectory=/path/to/alert-engine
ExecStart=/usr/bin/python3 run.py --loop
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```ini
# /etc/systemd/system/snagd-bot.service
[Unit]
Description=Snagd Telegram bot
After=network-online.target

[Service]
WorkingDirectory=/path/to/alert-engine
ExecStart=/usr/bin/python3 bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now snagd-poller snagd-bot
journalctl -u snagd-poller -u snagd-bot -f      # tail both
```

They share `snagd.db` (WAL mode), so running as two processes is safe. Prime once
(`python run.py --prime`) before first enabling the poller.

## Tests
```bash
python tests/test_engine.py           # offline; mocks sources, no network needed
```
Covers price band, required/excluded words, size matching, dedupe, message formatting,
synonym expansion, colour flagging, and the engine's multi-query dedupe loop.

## Scope / next steps

- **Signup + hunt management** is the Telegram bot (`bot.py`). No web UI or Stripe yet.
- Vocabulary expansion (gilet/vest) is handled by a small synonym map in
  `snagd/synonyms.py` — add groups there as you learn what sellers actually type.
- `snagd.db` and `.env` should not be committed.
- Per-hunt polling is fine at tens of users. Sub-minute alerts at scale (1000s of
  users) need the central-ingester rewrite — a separate, larger project.
- Known limitations to revisit: new hunts only match *future* listings (no backfill
  of currently-live inventory); price band ignores currency (fine UK-only).
