"""Orchestration: poll every source (for every query variant) for every active hunt
across all users, match, dedupe, and route each alert to its owner.

Hunts come from the DB (db.all_active_hunts()), not a per-user config file, so one
poll cycle serves everybody. Dedupe is keyed on the globally-unique hunt id, and the
alert is sent to hunt.chat_id — the user who owns it.

Two optional pilot features:
- `obs` (ObservationStore): records every real-garment listing seen into the comp DB
  (so the live loop, not just the daily probe, grows the proprietary price history),
  and appends a market/comp line to each alert once a bucket has enough data.
- `review_chat_id`: human-in-the-loop curation — route every alert to one chat (you),
  tagged with the intended recipient, so you eyeball + forward instead of auto-sending.
"""

from __future__ import annotations

import logging

from .config import Settings
from .curation import is_real_garment, item_key_for
from .matcher import matches
from .models import Hunt
from .notifier import format_message
from .sources import build_sources
from .store import SeenStore

log = logging.getLogger("snagd.engine")

MIN_COMPS = 5   # don't show a comp line until a bucket has at least this many observations


class Engine:
    def __init__(self, settings: Settings, store: SeenStore, db, notifier,
                 obs=None, review_chat_id=None):
        self.settings = settings
        self.store = store
        self.db = db
        self.notifier = notifier
        self.obs = obs                      # ObservationStore | None
        self.review_chat_id = review_chat_id
        self.sources: dict = build_sources(settings)
        self._by_country: dict = {}

    def _sources_for(self, country: str) -> dict:
        """Sources for a hunt's market. The configured market uses self.sources;
        other countries get their own eBay marketplace / Vinted domain / Depop country."""
        from dataclasses import replace
        from .countries import info
        if not country or info(country)["vinted"] == self.settings.vinted_domain:
            return self.sources
        if country not in self._by_country:
            c = info(country)
            built = build_sources(replace(self.settings, ebay_marketplace=c["ebay"] or "",
                                          vinted_domain=c["vinted"], depop_country=c["depop"] or "",
                                          depop_currency=c["currency"]))
            if not c["ebay"]:
                built.pop("ebay", None)
            if not c["depop"]:
                built.pop("depop", None)
            self._by_country[country] = built
        return self._by_country[country]

    def _home_market(self, hunt: Hunt) -> bool:
        return self._sources_for(hunt.country) is self.sources

    def run_once(self, notify: bool = True, prime: bool = False) -> int:
        """One full poll cycle over every active hunt. Returns new matches found."""
        new_count = 0
        # Pool identical searches: hunts (from any users) that share a site + market + search
        # term reuse one request per cycle. Matching and dedupe stay per hunt.
        self._cycle_cache = {}
        self._site_stats = {}          # site -> [ok, failed] searches this cycle (read by the watchdog)
        import os
        self._cycle_no = getattr(self, "_cycle_no", -1) + 1
        # Search Depop every Nth cycle only: its page is ~450KB, so through a paid proxy it's
        # the main cost. 1 = every cycle (default on a home connection).
        self._depop_every = max(1, int(os.environ.get("DEPOP_EVERY", "1")))
        from . import proxy_budget
        if proxy_budget.enabled():
            raw = proxy_budget.status(self.db.conn)
            self._budget_level = proxy_budget.settle(raw, int(self.db.get_meta("proxy_level", "0") or 0))
        else:
            self._budget_level = 0
        self._depop_every *= {0: 1, 1: 2, 2: 4, 3: 1}[self._budget_level]
        self.cycle_requests = 0
        for hunt in self.db.all_active_hunts():
            new_count += self._run_hunt(hunt, notify=notify and not prime, prime=prime)
        log.info("cycle: %d site requests for %d distinct searches", self.cycle_requests, len(self._cycle_cache))
        if self._site_stats:
            log.info("sites: %s", " ".join(f"{k}={v[0]}ok/{v[1]}fail" for k, v in sorted(self._site_stats.items())))
        from . import proxy_budget
        if proxy_budget.enabled():
            proxy_budget.flush(self.db.conn)
            st = proxy_budget.status(self.db.conn)
            log.info("proxy budget: %.2f of %.0f GB used, projected %s GB, level %d",
                     st["used_gb"], st["budget_gb"], st["projected_gb"], st["level"])
            prev = int(self.db.get_meta("proxy_level", "0") or 0)
            level = proxy_budget.settle(st, prev)
            if level != prev:
                self.db.set_meta("proxy_level", str(level))
                log.info("proxy budget level %d -> %d", prev, level)
            if level > prev:                          # only ping when things get tighter
                try:
                    from .watchdog import notify_owner
                    notify_owner("📶 Snagd data budget", proxy_budget.MESSAGES[level]
                                 + f" ({st['used_gb']} of {st['budget_gb']:.0f} GB used)")
                except Exception:
                    log.exception("budget notify failed")
        return new_count

    def _search(self, source, src_name: str, country: str, term: str) -> list:
        key = (src_name, country or "", " ".join(term.lower().split()))
        cache = getattr(self, "_cycle_cache", None)
        if cache is None:                       # called outside run_once (tests): no pooling
            return source.safe_search(term)
        if src_name == "depop" and self._cycle_no % getattr(self, "_depop_every", 1):
            return []                                  # Depop's turn hasn't come round this cycle
        level = getattr(self, "_budget_level", 0)
        if src_name in ("vinted", "depop") and (level == 3 or (level == 2 and src_name == "vinted" and self._cycle_no % 2)):
            return []                                  # proxy data budget: throttled
        if key not in cache:
            stats = self._site_stats.setdefault(src_name, [0, 0])
            from .sources.base import Source as _Base
            real = getattr(type(source), "search", None)
            if real is None or real is _Base.search:      # stand-ins that only offer safe_search
                cache[key] = source.safe_search(term)
                stats[0] += 1
                self.cycle_requests += 1
                return cache[key]
            try:
                cache[key] = source.search(term)
                stats[0] += 1
            except Exception as e:  # noqa: BLE001 - same contract as safe_search: never stop the cycle
                logging.getLogger("snagd.sources").warning("%s search failed for %r: %s", src_name, term, e)
                cache[key] = []
                stats[1] += 1
            self.cycle_requests += 1
        return cache[key]

    def _run_hunt(self, hunt: Hunt, notify: bool, prime: bool) -> int:
        found = 0
        dedupe_key = str(hunt.id) if hunt.id is not None else hunt.name
        terms = hunt.search_terms()
        obs_batch: dict = {}   # uid -> observation, deduped within the cycle
        sources = self._sources_for(hunt.country)
        home = self._home_market(hunt)
        ok_sources = set()        # sites that returned listings this cycle (didn't error)
        for src_name in hunt.sources:
            source = sources.get(src_name)
            if source is None:
                log.debug("source %s not available (check keys); skipping", src_name)
                continue
            for term in terms:
                results = self._search(source, src_name, hunt.country, term)
                if results:
                    ok_sources.add(src_name)
                for listing in results:
                    # Grow the comp DB from the live loop (real garments only).
                    # Comp DB is home-market prices only (mixing £, € and $ would corrupt it)
                    if self.obs is not None and home and is_real_garment(listing.title, hunt.query):
                        obs_batch[listing.uid] = {
                            "uid": listing.uid, "source": listing.source, "brand": hunt.query,
                            "item_key": item_key_for(hunt.query, listing.title),
                            "title": listing.title, "size": listing.size,
                            "price": listing.price, "currency": listing.currency,
                            "url": listing.url,
                        }
                    if not matches(listing, hunt):
                        continue
                    if not self.store.is_new(listing.uid, dedupe_key):
                        continue
                    self.store.mark(listing.uid, dedupe_key, listing.source, listing.title)
                    found += 1
                    if prime:
                        continue
                    log.info("MATCH [%s/%s] %s — %s",
                             hunt.chat_id, hunt.name, listing.title, listing.url)
                    if notify and self.notifier is not None:
                        self._deliver(listing, hunt)
        if self.obs is not None and obs_batch:
            self.obs.record_many(list(obs_batch.values()))
        if not prime and hasattr(self.notifier, "hunt_done"):
            self.notifier.hunt_done(hunt, ok_sources)   # web hunts: each site's first search is feed-only
        return found

    def _comp_line(self, hunt: Hunt, listing) -> str:
        """Market/comp context for an alert. Asking-based; shown only once a bucket has
        >= MIN_COMPS observations (avoids flimsy cold-start ranges)."""
        if self.obs is None or listing.price is None or not self._home_market(hunt):
            return ""
        rng = self.obs.comp_range(item_key_for(hunt.query, listing.title))
        if not rng or rng["n"] < MIN_COMPS:
            return ""
        pct = self.obs.percentile_of(item_key_for(hunt.query, listing.title), listing.price)
        return (f"📊 market £{rng['min']:.0f}–{rng['max']:.0f} "
                f"(typical £{rng['median']:.0f}, n={rng['n']}) · sits ~{pct}th pctile")

    def _deliver(self, listing, hunt: Hunt) -> None:
        text = format_message(listing, hunt)
        comp = self._comp_line(hunt, listing)
        if comp:
            text += "\n" + comp
        target = self.review_chat_id or hunt.chat_id
        if self.review_chat_id:
            text = f"➡️ FOR chat {hunt.chat_id} · hunt: {hunt.name}\n\n" + text
        if hasattr(self.notifier, "deliver"):   # RoutingNotifier: web users get push
            self.notifier.deliver(listing, hunt, text, target)
        else:
            self.notifier.send(text, target)
