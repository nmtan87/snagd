#!/usr/bin/env python3
"""Hand-test probe: is there underpriced PREMIUM inventory on Vinted/Depop UK?

Pulls newest listings for a set of premium brands, computes a within-brand price
distribution, and flags the cheapest outliers as deal *candidates* for a human to
check against real comps (eBay sold / Vestiaire). It does NOT decide "underpriced"
on its own — within-brand median is a weak proxy (a cheap accessory isn't a grail).
The human verdict (logged in HANDTEST.md) is the actual test.

Run from the alert-engine dir (residential IP — do NOT run on a datacenter VPS):
    python handtest.py                       # Vinted, default brand list
    python handtest.py --sources vinted,depop
    python handtest.py --brands "Zimmermann,Ganni" --out today.csv

Outputs a CSV (default handtest_results.csv) + a console summary.
"""
from __future__ import annotations

import argparse
import csv
import statistics
import sys
import time

sys.path.insert(0, ".")

from snagd.config import load_settings        # noqa: E402
from snagd.curation import garment_type, is_real_garment, item_key_for  # noqa: E402
from snagd.observations import ObservationStore  # noqa: E402
from snagd.sources.depop import DepopSource    # noqa: E402
from snagd.sources.ebay import EbaySource      # noqa: E402
from snagd.sources.vinted_svc import VintedSource  # noqa: E402  (Sep-2026 API)

# FOCUS (2026-06-03): premium designer womenswear, occasion/dress-led. Menswear,
# hard luxury, and mid-tier (Reformation) dropped — see project_snagd_strategy memory.
# First runs will reveal which brands actually have Vinted UK supply; prune by volume.
BRANDS = {
    "premium_womenswear": ["Zimmermann", "Self-Portrait", "Rixo",
                           "Needle & Thread", "Realisation Par"],
}

# Flag thresholds: an item priced this far below the brand's median is a candidate.
DEEP = 0.40    # <= 40% of median  -> 🔻 deep discount, prime suspect
BELOW = 0.70   # <= 70% of median  -> 🔸 below market

# Rough margin assumptions for the estimate. FEE folds resale-platform fees AND the
# fact that eBay *asking* prices overstate *sold* prices — so treat est margin as an
# optimistic upper bound, not a promise.
FEE = 0.15
POSTAGE = 4.0


class Comps:
    """eBay comp lookup via the Browse API.

    IMPORTANT: Browse returns ACTIVE listings (asking prices), NOT sold prices.
    Real sold/comp data needs eBay's Marketplace Insights API, which is approval-
    gated. So this is an optimistic *asking-price proxy / upper bound*, not a
    confirmed resale value — the human still verifies against SOLD listings.
    """

    def __init__(self, ebay: EbaySource, limit: int = 50, sleep: float = 0.6):
        self.ebay = ebay
        self.limit = limit
        self.sleep = sleep
        self.cache: dict = {}

    def lookup(self, query: str) -> dict:
        if query in self.cache:
            return self.cache[query]
        try:
            items = self.ebay.search(query, limit=self.limit)
            prices = [it.price for it in items if it.price is not None]
            res = {"median": statistics.median(prices) if prices else None, "n": len(prices)}
        except Exception as e:  # noqa: BLE001
            res = {"median": None, "n": 0}
            print(f"   [comp] eBay query {query!r} failed: {e!r}")
        self.cache[query] = res
        time.sleep(self.sleep)
        return res


def build_sources(names: list[str]) -> dict:
    s = {}
    if "vinted" in names:
        s["vinted"] = VintedSource(domain="vinted.co.uk")
    if "depop" in names:
        s["depop"] = DepopSource(country="gb", currency="GBP")
    return s


def flag_for(pct: float | None) -> str:
    if pct is None:
        return ""
    if pct <= DEEP:
        return "DEEP"
    if pct <= BELOW:
        return "below"
    return ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Premium underpricing hand-test probe")
    ap.add_argument("--sources", default="vinted", help="comma list: vinted,depop")
    ap.add_argument("--brands", default="", help="override brand list (comma-separated)")
    ap.add_argument("--limit", type=int, default=96, help="listings to pull per brand/source")
    ap.add_argument("--show", type=int, default=8, help="cheapest N to write per brand/source")
    ap.add_argument("--out", default="handtest_results.csv")
    ap.add_argument("--sleep", type=float, default=1.5, help="seconds between queries (be polite)")
    ap.add_argument("--raw", action="store_true",
                    help="skip the junk/keyword-pollution filter (show everything)")
    ap.add_argument("--comps", action="store_true",
                    help="enrich candidates with eBay asking-price comps + est margin (needs eBay keys)")
    ap.add_argument("--comps-db", default="comps.db",
                    help="proprietary observation store (accumulating price history)")
    ap.add_argument("--no-log", action="store_true",
                    help="do not record observations to the comp DB this run")
    args = ap.parse_args(argv)

    source_names = [s.strip().lower() for s in args.sources.split(",") if s.strip()]
    sources = build_sources(source_names)
    if not sources:
        print("No valid sources. Use --sources vinted,depop")
        return 1

    comps = None
    if args.comps:
        st = load_settings()
        if not (st.ebay_client_id and st.ebay_client_secret):
            print("--comps needs EBAY_CLIENT_ID and EBAY_CLIENT_SECRET in .env "
                  "(free production keyset at developer.ebay.com). Aborting.")
            return 1
        comps = Comps(EbaySource(st.ebay_client_id, st.ebay_client_secret, st.ebay_marketplace))
        print("Comps: ON (eBay ACTIVE asking-price proxy — overstates SOLD; treat as upper bound).\n")

    store = None if args.no_log else ObservationStore(args.comps_db)
    seen_keys: set = set()

    if args.brands.strip():
        brand_list = [(b.strip(), "custom") for b in args.brands.split(",") if b.strip()]
    else:
        brand_list = [(b, seg) for seg, bs in BRANDS.items() for b in bs]

    rows = []
    print(f"Hand-test: {len(brand_list)} brands x {len(sources)} source(s), "
          f"pulling up to {args.limit} each.\n")
    mode = "RAW (no filter)" if args.raw else "FILTERED (junk/pollution stripped)"
    print(f"Mode: {mode}\n")
    print(f"{'brand':<16}{'src':<8}{'raw':>4}{'kept':>5}{'median':>8}{'min':>7}{'below':>7}{'DEEP':>6}")
    print("-" * 60)

    for brand, seg in brand_list:
        for src_name, src in sources.items():
            try:
                items = src.safe_search(brand, limit=args.limit)
            except Exception as e:  # noqa: BLE001
                print(f"{brand:<16}{src_name:<8}  ERROR {e!r}")
                continue
            raw_priced = [it for it in items if it.price is not None]
            if args.raw:
                priced = raw_priced
            else:
                priced = [it for it in raw_priced if is_real_garment(it.title, brand)]
            if not priced:
                print(f"{brand:<16}{src_name:<8}{len(raw_priced):>4}{0:>5}"
                      f"   (nothing survived filter)")
                time.sleep(args.sleep)
                continue
            prices = [it.price for it in priced]
            med = statistics.median(prices)
            cheapest = sorted(priced, key=lambda it: it.price)
            n_below = sum(1 for p in prices if med and p <= BELOW * med)
            n_deep = sum(1 for p in prices if med and p <= DEEP * med)
            print(f"{brand:<16}{src_name:<8}{len(raw_priced):>4}{len(priced):>5}{med:>8.0f}"
                  f"{min(prices):>7.0f}{n_below:>7}{n_deep:>6}")
            # Record the FULL filtered distribution — the comp DB needs all of it,
            # not just the cheap outliers we surface as candidates.
            if store is not None:
                obs = []
                for it in priced:
                    ik = item_key_for(brand, it.title)
                    seen_keys.add(ik)
                    obs.append({"uid": it.uid, "source": src_name, "brand": brand,
                                "item_key": ik, "title": it.title, "size": it.size,
                                "price": it.price, "currency": it.currency, "url": it.url})
                store.record_many(obs)
            for it in cheapest[: args.show]:
                pct = (it.price / med) if med else None
                ik = item_key_for(brand, it.title)
                row = {
                    "segment": seg, "brand": brand, "source": src_name,
                    "title": it.title, "price": it.price, "currency": it.currency,
                    "size": it.size or "", "pct_of_brand_median": round(pct, 2) if pct else "",
                    "flag": flag_for(pct), "url": it.url, "item_key": ik,
                    "db_comp_n": "", "db_comp_median": "", "db_percentile": "",
                    "ebay_comp_query": "", "ebay_asking_median": "",
                    "ebay_comp_n": "", "est_net_margin": "",
                }
                if store is not None:
                    rng = store.comp_range(ik)
                    if rng:
                        row["db_comp_n"] = rng["n"]
                        row["db_comp_median"] = round(rng["median"], 2)
                        row["db_percentile"] = store.percentile_of(ik, it.price)
                if comps is not None:
                    q = (f"{brand} {garment_type(it.title)}").strip()
                    c = comps.lookup(q)
                    row["ebay_comp_query"] = q
                    row["ebay_comp_n"] = c["n"]
                    if c["median"] is not None and it.price is not None:
                        row["ebay_asking_median"] = round(c["median"], 2)
                        row["est_net_margin"] = round(c["median"] * (1 - FEE) - POSTAGE - it.price, 2)
                rows.append(row)
            time.sleep(args.sleep)

    cols = ["segment", "brand", "source", "title", "price", "currency", "size",
            "pct_of_brand_median", "flag", "url", "item_key", "db_comp_n",
            "db_comp_median", "db_percentile", "ebay_comp_query",
            "ebay_asking_median", "ebay_comp_n", "est_net_margin"]
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else cols)
        w.writeheader()
        w.writerows(rows)

    n_deep = sum(1 for r in rows if r["flag"] == "DEEP")
    n_below = sum(1 for r in rows if r["flag"] == "below")
    print(f"\nWrote {len(rows)} candidate rows -> {args.out} "
          f"({n_deep} DEEP, {n_below} below-market flagged).")

    if store is not None:
        print(f"\nComp DB ({args.comps_db}): {store.total()} listings logged total (grows every run).")
        print("Accumulated asking ranges for buckets seen this run (min / median / max):")
        for ik in sorted(seen_keys):
            r = store.comp_range(ik)
            if r:
                print(f"  {ik:<26} n={r['n']:>3}  GBP {r['min']:.0f} / {r['median']:.0f} / {r['max']:.0f}")
        print("(Asking prices, not sold. True value needs the SOLD signal — the key follow-up.)")
        store.close()

    if comps is not None:
        scored = [r for r in rows if isinstance(r["est_net_margin"], (int, float))]
        scored.sort(key=lambda r: r["est_net_margin"], reverse=True)
        print("\nTop est. margins (eBay ASKING proxy = upper bound; verify vs SOLD before trusting):")
        for r in scored[:10]:
            print(f"  +£{r['est_net_margin']:>6.0f}  {r['brand']} @ £{r['price']:.0f} "
                  f"vs eBay asking £{r['ebay_asking_median']:.0f} (n={r['ebay_comp_n']}) "
                  f"| {r['title'][:42]}")
        print("\n(eBay Browse = ACTIVE listings only. True SOLD comps need eBay Marketplace "
              "Insights API access — see notes.)")
    else:
        print("Next: open the CSV, click the DEEP/below URLs, check each against eBay-SOLD "
              "/ Vestiaire comps, and log verdicts in HANDTEST.md. (Add --comps once eBay keys are set.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
