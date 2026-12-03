# Snagd pilot — premium-dress alerts for 5 real buyers (semi-automated)

The bot watches 24/7; you don't. You stay in the loop only as a light **curation glance**
(review mode), then forward the good ones. Goal: do real buyers engage / buy / want more?

## Setup (one-time, ~15 min)

1. **Add each buyer's grail** (run 5×):
   ```bash
   python run.py --add-hunt
   ```
   It asks for: a chat id / label, buyer name, hunt name, brand (e.g. `Zimmermann`),
   must-have words (e.g. `dress, midi`), sizes, colours, max price. Junk excludes are
   auto-seeded. (Tip: keep `query` = the brand so comps land in the right bucket.)

2. **Turn on review mode** (curation — alerts come to *you* to forward), in `.env`:
   ```
   SNAGD_REVIEW_CHAT_ID=<your telegram chat id>
   ```
   Leave it unset to send straight to each buyer instead.

3. **Run the watcher** on your always-on, home-network machine:
   ```bash
   python run.py --loop          # polls every poll_interval_seconds; Ctrl-C to stop
   ```
   (First time: `python run.py --prime` once so you don't blast every currently-live item.)
   The bot (`python bot.py`) can run too if buyers self-serve `/newhunt`.

Each alert carries the listing + a **market line** (`📊 market £X–£Y, typical £Z, sits ~Nth pctile`)
once that bucket has ≥5 observations. The live loop also keeps growing `comps.db`.

## What we're measuring
Not "do they say they'd pay" — **what they do** when handed real underpriced grails.

| Buyer | Grail | Alerts sent | Clicked? | Bought? | Wanted more? | Notes |
|-------|-------|------------:|----------|---------|--------------|-------|
|       |       |             |          |         |              |       |
|       |       |             |          |         |              |       |
|       |       |             |          |         |              |       |
|       |       |             |          |         |              |       |
|       |       |             |          |         |              |       |

## Read after ~1–2 weeks
- **Strong yes:** buyers buy from the alerts and ask for more / would pay → build the real app.
- **Weak:** they like it but never act → the value isn't a "lifesaver"; rethink.
- **No deals to send:** if alerts rarely fire for their grails, the underpricing isn't frequent
  enough → narrow brands/criteria or reconsider.
