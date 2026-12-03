# Snagd hand-test — does underpriced PREMIUM inventory actually exist on Vinted/Depop UK?

**The one question this answers:** is there real, *repeatable* underpricing of premium pieces
(Zimmermann-tier womenswear, elevated/finance-bro menswear) on UK mass platforms — enough that
a "this is underpriced vs comps" alert would have genuine value?

This is **gate 1 of 3**. It does NOT test: (2) will resellers *pay*, (3) can you *operate* the
scraping at scale. Keep those separate.

> ⚠️ Run `handtest.py` from a **residential IP** (your machine), not a datacenter VPS — Vinted
> blocks datacenter IPs. Light volume only (the script sleeps between queries).

## How to run

```bash
python handtest.py                         # Vinted, default premium brands
python handtest.py --sources vinted,depop  # add Depop
python handtest.py --brands "Zimmermann,Loro Piana" --out today.csv
```
Outputs `handtest_results.csv`: the cheapest listings per brand, each flagged `DEEP`
(≤40% of that brand's Vinted median) or `below` (≤70%). **These are candidates, not deals** —
within-brand median is a weak proxy (a £2 "Loro Piana" is a sock, a fake, or mislabelled, not a grail).

## The protocol (≈15 min/day for 5–7 days)

1. Run the script. Open the CSV, focus on `DEEP`-flagged rows.
2. For ~5–8 candidates/day, click the URL and sanity-check the item.
3. Get a real comp: **eBay → search the item → filter Sold listings** (and/or Vestiaire current asks). Use the median sold price.
4. Estimate **net margin** = comp − Vinted price − ~£3–5 postage − fees (resale platform fee if you'd flip it).
5. Log a verdict in the table below. Be strict.

Verdicts: **DEAL** (genuine, ≥ ~£30 net margin) · **FAIR** (priced about right) · **OVER** (above comp) ·
**FAKE** (counterfeit/suspect) · **JUNK** (accessory/kids/damaged/wrong item — why it was "cheap").

## Log

| Date | Brand | Item (short) | Vinted £ | Comp £ (src) | Net margin £ | Verdict | Notes |
|------|-------|--------------|---------:|-------------:|-------------:|---------|-------|
|      |       |              |          |              |              |         |       |
|      |       |              |          |              |              |         |       |
|      |       |              |          |              |              |         |       |

(Aim for ~30–40 logged candidates across the week.)

## Tally & decision

| Verdict | Count | % |
|---------|------:|--:|
| DEAL    |       |   |
| FAIR    |       |   |
| OVER    |       |   |
| FAKE    |       |   |
| JUNK    |       |   |

**GO signal (gate 1 passes):**
- ≥ ~25–30% of `DEEP` candidates are genuine **DEAL**s with ≥ ~£30 net margin, **and**
- deals recur **every day** (repeatability, not a one-off), **and**
- **FAKE** rate is low enough to live with (esp. menswear: Patagonia/Ralph Lauren) — if most "deals" are fakes, the signal is poisoned.

**NO-GO / weak signal:**
- Deals are rare, one-off, or mostly turn out FAIR/JUNK, **or**
- FAKEs dominate the cheap tail → an "underpriced premium" alert would mostly surface counterfeits.

## If gate 1 passes
Then it's worth: (a) wiring eBay-sold comps into the engine to auto-compute a deal score, and
(b) running gates 2 (talk to 5–10 premium resellers about paying) and 3 (Vestiaire/Grailed scrape
feasibility + proxy cost at scale). If it fails, you've saved months — the premise didn't hold.

---
*First live run (Vinted, 2026-06-02): every brand returned the 96-listing page cap (high volume),
with large sub-median tails — e.g. Loro Piana 40 below / 27 deep (median £192), Arc'teryx 37/17,
Zimmermann 36/16. Candidates are plentiful; whether they're real deals vs junk/fakes is what this log decides.*

---

## Run log — 2026-06-03 (womenswear, random sample of 5)

| # | Brand | Item | Vinted £ | Comp £ (source) | Authentic / condition | Verdict | Notes |
|---|-------|------|---------:|-----------------|----------------------|---------|-------|
| 1 | Self-Portrait | Formal midi dress, sz 10 | 30 | 71.42 (eBay) | seller looks legit | DEAL | ~£41 below comp; steal |
| 2 | Reformation | Botanica linen dress | 19 | ~45–138 (Poshmark resale); retail $178–220 | looks real | DEAL? | comp thin/illiquid; £19 well under resale floor |
| 3 | Self-Portrait | Crochet panelled top | 35 | | | | |
| 4 | Self-Portrait | Rhinestone purple top | 40 | | | | |
| 5 | Reformation | Off-shoulder linen top | 16 | | | | |

**Tally:** DEAL __ · FAIR __ · OVER __ · FAKE __ · JUNK __ · UNDECIDED __
**Gate-1 rule:** ≥ ~25–30% genuine DEALs with meaningful margin, recurring, low fake rate → premise holds.

