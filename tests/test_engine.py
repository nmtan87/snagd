"""Offline tests for matcher, store, formatter and the engine dedupe loop.

No network: sources are stubbed. Run with:  python -m pytest -q   (or python tests/test_engine.py)
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from snagd.matcher import matches, size_matches  # noqa: E402
from snagd.models import Hunt, Listing  # noqa: E402
from snagd.notifier import format_message  # noqa: E402
from snagd.store import SeenStore  # noqa: E402


def L(**kw) -> Listing:
    base = dict(source="ebay", source_id="1", title="", url="http://x", price=100.0, currency="GBP")
    base.update(kw)
    return Listing(**base)


def _stub_settings():
    """A Settings with no real keys — engine.sources gets stubbed in each test."""
    from snagd.config import Settings
    return Settings(
        poll_interval_seconds=60, hunts=[],
        telegram_token=None, telegram_chat_id=None,
        ebay_client_id=None, ebay_client_secret=None, ebay_marketplace="EBAY_GB",
        vinted_domain="vinted.co.uk", depop_country="gb", depop_currency="GBP",
    )


# ---- matcher: price band ----------------------------------------------------

def test_price_ceiling_rejects_over():
    h = Hunt(name="t", query="q", max_price=200)
    assert matches(L(price=150), h)
    assert not matches(L(price=250), h)

def test_price_floor_rejects_under():
    h = Hunt(name="t", query="q", min_price=60)
    assert not matches(L(price=40), h)
    assert matches(L(price=80), h)

def test_missing_price_passes_band():
    h = Hunt(name="t", query="q", max_price=200, min_price=60)
    assert matches(L(price=None), h)


# ---- matcher: keywords ------------------------------------------------------

def test_require_all_words_present():
    h = Hunt(name="t", query="q", require_all=["beta", "ar"])
    assert matches(L(title="Arcteryx Beta AR jacket"), h)
    assert not matches(L(title="Arcteryx Beta LT jacket"), h)

def test_exclude_words_block():
    h = Hunt(name="t", query="q", exclude=["kids", "replica"])
    assert not matches(L(title="Patagonia kids fleece"), h)
    assert matches(L(title="Patagonia mens fleece"), h)


# ---- matcher: size ----------------------------------------------------------

def test_short_size_matches_as_token_not_substring():
    # "M" must not match inside "small"/"medium" text falsely.
    assert size_matches(L(title="Jacket size M", size="M"), ["M"])
    assert size_matches(L(title="Jacket", size="M"), ["M"])
    assert not size_matches(L(title="Small fleece", size="S"), ["M"])

def test_long_size_matches_substring():
    assert size_matches(L(title="Medium fleece", size=None), ["Medium"])

def test_no_sizes_means_any():
    assert size_matches(L(title="anything"), [])


# ---- store: dedupe ----------------------------------------------------------

def test_store_dedupe():
    s = SeenStore(":memory:")
    assert s.is_new("ebay:1", "huntA")
    s.mark("ebay:1", "huntA")
    assert not s.is_new("ebay:1", "huntA")
    # same listing, different hunt -> still new
    assert s.is_new("ebay:1", "huntB")
    s.close()


# ---- formatter --------------------------------------------------------------

def test_format_message_has_essentials_and_escapes():
    h = Hunt(name="Arc'teryx <hunt>", query="q")
    msg = format_message(L(title="Beta AR & shell", price=180, size="M", brand="Arc'teryx",
                           url="http://ebay/itm/1"), h)
    assert "Beta AR &amp; shell" in msg      # html-escaped
    assert "£180" in msg
    assert "eBay" in msg
    assert "size M" in msg
    assert 'href="http://ebay/itm/1"' in msg

def test_format_message_handles_missing_price():
    h = Hunt(name="t", query="q")
    msg = format_message(L(price=None, currency=None, title="thing"), h)
    assert "price n/a" in msg


# ---- engine dedupe loop with stubbed sources --------------------------------

def test_engine_run_once_dedupes_and_counts():
    from snagd.config import Settings
    from snagd.db import HuntDB
    from snagd.engine import Engine

    class StubSource:
        name = "ebay"
        def __init__(self, listings): self._l = listings
        def safe_search(self, query, limit=30): return self._l

    captured = []
    class StubNotifier:
        def send(self, text, chat_id, disable_preview=False):
            captured.append((chat_id, text)); return True

    settings = _stub_settings()
    db = HuntDB(":memory:")
    db.upsert_user(555, "me")
    db.add_hunt(555, Hunt(name="h", query="patagonia", max_price=200, sources=["ebay"]))
    store = SeenStore(":memory:")
    engine = Engine(settings, store, db, StubNotifier())
    engine.sources = {"ebay": StubSource([
        L(source_id="1", title="patagonia retro", price=100),
        L(source_id="2", title="patagonia too dear", price=999),  # over max_price
    ])}

    first = engine.run_once()
    second = engine.run_once()   # nothing new the second time
    assert first == 1            # only the in-band listing
    assert second == 0
    assert len(captured) == 1 and captured[0][0] == 555      # routed to owner's chat
    assert "patagonia retro" in captured[0][1]               # the in-band listing, not the dear one
    store.close(); db.close()


# ---- synonyms / multi-query --------------------------------------------------

def test_synonym_expansion_gilet_vest():
    from snagd.synonyms import expand_queries
    terms = expand_queries(["patagonia gilet"])
    assert "patagonia gilet" in terms
    assert "patagonia vest" in terms

def test_hunt_search_terms_dedupe_and_also_search():
    h = Hunt(name="t", query="patagonia gilet", also_search=["patagonia vest"])
    terms = h.search_terms()
    # 'patagonia vest' appears via synonym AND also_search -> only once
    assert terms.count("patagonia vest") == 1

def test_expand_synonyms_off():
    h = Hunt(name="t", query="patagonia gilet", expand_synonyms=False)
    assert h.search_terms() == ["patagonia gilet"]


# ---- colour flagging (flag, not filter) -------------------------------------

def test_color_flag_matches_and_does_not_filter():
    from snagd.matcher import color_flags
    h = Hunt(name="t", query="q", colors=["navy"])
    navy = L(title="Patagonia navy gilet M")
    plain = L(title="Patagonia gilet M")
    # colour is NOT a filter — both still match
    assert matches(navy, h) and matches(plain, h)
    # but flagging distinguishes them
    assert color_flags(navy, ["navy"]) == ["navy"]
    assert color_flags(plain, ["navy"]) == []

def test_color_flag_reads_description():
    from snagd.matcher import color_flags
    item = L(title="Patagonia gilet M", description="lovely navy colour, barely worn")
    assert color_flags(item, ["navy"]) == ["navy"]

def test_format_message_shows_colour_status():
    h = Hunt(name="t", query="q", colors=["navy"])
    msg_hit = format_message(L(title="navy gilet", price=80), h)
    msg_miss = format_message(L(title="patagonia gilet", price=80), h)
    assert "navy" in msg_hit and "\u2713" in msg_hit
    assert "colour not stated" in msg_miss


def test_multi_query_does_not_double_alert():
    # A listing returned for two query variants must only alert once.
    from snagd.db import HuntDB
    from snagd.engine import Engine

    class StubSource:
        name = "ebay"
        def __init__(self, listings): self._l = listings
        def safe_search(self, query, limit=30): return self._l  # same listing for every term

    captured = []
    class StubNotifier:
        def send(self, text, chat_id, disable_preview=False): captured.append(chat_id); return True

    hunt = Hunt(name="h", query="patagonia gilet", sources=["ebay"])  # expands to 3 terms
    assert len(hunt.search_terms()) >= 2
    db = HuntDB(":memory:")
    db.upsert_user(555, "me")
    db.add_hunt(555, hunt)
    store = SeenStore(":memory:")
    engine = Engine(_stub_settings(), store, db, StubNotifier())
    engine.sources = {"ebay": StubSource([L(source_id="9", title="patagonia gilet", price=50)])}
    found = engine.run_once()
    assert found == 1            # one match despite being returned for 3 query terms
    assert captured == [555]
    store.close(); db.close()


def test_engine_alerts_each_user_for_same_listing():
    # Two users hunting the same thing must EACH be alerted for one listing —
    # dedupe is per hunt id, not per listing.
    from snagd.db import HuntDB
    from snagd.engine import Engine

    class StubSource:
        name = "ebay"
        def safe_search(self, query, limit=30):
            return [L(source_id="7", title="patagonia gilet", price=50)]

    captured = []
    class StubNotifier:
        def send(self, text, chat_id, disable_preview=False): captured.append(chat_id); return True

    db = HuntDB(":memory:")
    db.upsert_user(111, "alice"); db.add_hunt(111, Hunt(name="h", query="patagonia", sources=["ebay"]))
    db.upsert_user(222, "bob");   db.add_hunt(222, Hunt(name="h", query="patagonia", sources=["ebay"]))
    store = SeenStore(":memory:")
    engine = Engine(_stub_settings(), store, db, StubNotifier())
    engine.sources = {"ebay": StubSource()}

    found = engine.run_once()
    assert found == 2                       # one per user
    assert sorted(captured) == [111, 222]   # both alerted
    assert engine.run_once() == 0           # nothing new on the second cycle
    store.close(); db.close()


def test_engine_comp_line_and_review_routing():
    # With a comp store + review mode: alert routes to the reviewer (tagged), and
    # carries a market/comp line once the bucket has >= MIN_COMPS observations.
    from snagd.db import HuntDB
    from snagd.engine import Engine
    from snagd.observations import ObservationStore

    class StubSource:
        name = "ebay"
        def safe_search(self, query, limit=30):
            return [L(source_id="1", title="Zimmermann silk midi dress", price=40)]

    captured = []
    class StubNotifier:
        def send(self, text, chat_id, disable_preview=False):
            captured.append((chat_id, text)); return True

    db = HuntDB(":memory:")
    db.upsert_user(111, "alice")
    db.add_hunt(111, Hunt(name="zim", query="Zimmermann", sources=["ebay"]))
    obs = ObservationStore(":memory:")
    obs.record_many([{"uid": f"vinted:{i}", "item_key": "zimmermann:midi dress",
                      "brand": "Zimmermann", "title": "Zimmermann midi dress", "price": p}
                     for i, p in enumerate([120, 150, 200, 250, 300])])
    store = SeenStore(":memory:")
    engine = Engine(_stub_settings(), store, db, StubNotifier(), obs=obs, review_chat_id=999)
    engine.sources = {"ebay": StubSource()}

    found = engine.run_once()
    assert found == 1
    chat, text = captured[0]
    assert chat == 999                     # routed to reviewer, not buyer 111
    assert "FOR chat 111" in text          # tagged with intended recipient
    assert "market" in text and "pctile" in text   # comp line attached
    obs.close(); store.close(); db.close()


# ---- db: users + hunts ------------------------------------------------------

def test_db_add_list_delete_roundtrip():
    from snagd.db import HuntDB
    db = HuntDB(":memory:")
    db.upsert_user(111, "alice")
    h = Hunt(name="Patagonia gilet", query="patagonia gilet", sizes=["M"],
             colors=["navy"], exclude=["kids"], max_price=90, min_price=20,
             sources=["ebay", "vinted"])
    hid = db.add_hunt(111, h)
    got = db.list_hunts(111)
    assert len(got) == 1
    g = got[0]
    assert g.id == hid and g.chat_id == 111
    # config survives the JSON round-trip
    assert g.query == "patagonia gilet" and g.sizes == ["M"] and g.colors == ["navy"]
    assert g.exclude == ["kids"] and g.max_price == 90 and g.min_price == 20
    assert g.sources == ["ebay", "vinted"]
    assert db.delete_hunt(111, hid) is True
    assert db.list_hunts(111) == []
    db.close()

def test_db_delete_scoped_to_owner():
    from snagd.db import HuntDB
    db = HuntDB(":memory:")
    db.upsert_user(111, "alice")
    db.upsert_user(222, "bob")
    hid = db.add_hunt(111, Hunt(name="h", query="q"))
    # bob cannot delete alice's hunt
    assert db.delete_hunt(222, hid) is False
    assert len(db.list_hunts(111)) == 1
    db.close()

def test_db_all_active_hunts_excludes_paused_and_inactive():
    from snagd.db import HuntDB
    db = HuntDB(":memory:")
    db.upsert_user(111, "alice")
    db.upsert_user(222, "bob")
    db.upsert_user(333, "carol")
    a = db.add_hunt(111, Hunt(name="a", query="q"))
    db.add_hunt(222, Hunt(name="b", query="q"))      # bob will be paused
    db.add_hunt(333, Hunt(name="c", query="q"))      # carol will be deactivated
    db.set_paused(222, True)
    db.set_active(333, False)
    active = db.all_active_hunts()
    assert [h.id for h in active] == [a]             # only alice's hunt runs
    assert active[0].chat_id == 111
    db.close()

def test_db_bot_offset_meta():
    from snagd.db import HuntDB
    db = HuntDB(":memory:")
    assert db.get_meta("offset", "0") == "0"
    db.set_meta("offset", "42")
    assert db.get_meta("offset") == "42"
    db.close()


# ---- telegram bot: commands + /newhunt wizard -------------------------------

def _bot_db():
    from snagd.db import HuntDB
    return HuntDB(":memory:")

def test_bot_start_registers_user():
    from snagd.telegrambot import handle_message
    db, states = _bot_db(), {}
    reply = handle_message(db, states, 111, "alice", "/start")
    assert "Welcome" in reply
    assert db.get_user(111) is not None
    db.close()

def test_bot_newhunt_full_flow_persists_hunt():
    from snagd.telegrambot import handle_message
    db, states = _bot_db(), {}
    handle_message(db, states, 111, "alice", "/newhunt")
    handle_message(db, states, 111, "alice", "Patagonia gilet")   # name
    handle_message(db, states, 111, "alice", "patagonia gilet")   # query
    handle_message(db, states, 111, "alice", "M, Medium")         # sizes
    handle_message(db, states, 111, "alice", "navy")              # colors
    handle_message(db, states, 111, "alice", "kids, dog")         # exclude
    handle_message(db, states, 111, "alice", "90")                # max_price
    handle_message(db, states, 111, "alice", "-")                 # min_price skip
    final = handle_message(db, states, 111, "alice", "ebay, vinted")  # sources -> done
    assert "added" in final.lower()
    assert 111 not in states                       # wizard cleared
    hunts = db.list_hunts(111)
    assert len(hunts) == 1
    h = hunts[0]
    assert h.name == "Patagonia gilet" and h.query == "patagonia gilet"
    assert h.sizes == ["M", "Medium"] and h.colors == ["navy"]
    assert h.exclude == ["kids", "dog"] and h.max_price == 90 and h.min_price is None
    assert h.sources == ["ebay", "vinted"]
    db.close()

def test_bot_newhunt_skip_optionals_defaults_sources():
    from snagd.telegrambot import handle_message
    db, states = _bot_db(), {}
    handle_message(db, states, 111, "a", "/newhunt")
    handle_message(db, states, 111, "a", "Barbour")     # name
    handle_message(db, states, 111, "a", "barbour bedale")  # query
    for _ in range(5):                                  # sizes, colors, exclude, max, min
        handle_message(db, states, 111, "a", "-")
    handle_message(db, states, 111, "a", "-")           # sources -> default all three
    h = db.list_hunts(111)[0]
    assert h.sizes == [] and h.colors == [] and h.exclude == []
    assert h.max_price is None and h.min_price is None
    assert h.sources == ["ebay", "vinted", "depop"]
    db.close()

def test_bot_newhunt_required_name_rejects_skip():
    from snagd.telegrambot import handle_message
    db, states = _bot_db(), {}
    handle_message(db, states, 111, "a", "/newhunt")
    reply = handle_message(db, states, 111, "a", "-")   # try to skip required name
    assert "required" in reply.lower()
    assert states[111]["step"] == 0                     # didn't advance
    db.close()

def test_bot_newhunt_invalid_price_reasks():
    from snagd.telegrambot import handle_message
    db, states = _bot_db(), {}
    handle_message(db, states, 111, "a", "/newhunt")
    handle_message(db, states, 111, "a", "name")
    handle_message(db, states, 111, "a", "query")
    handle_message(db, states, 111, "a", "-")           # sizes
    handle_message(db, states, 111, "a", "-")           # colors
    handle_message(db, states, 111, "a", "-")           # exclude
    reply = handle_message(db, states, 111, "a", "ninety")  # bad max_price
    assert "not a number" in reply.lower()
    db.close()

def test_bot_command_cancels_in_progress_wizard():
    from snagd.telegrambot import handle_message
    db, states = _bot_db(), {}
    handle_message(db, states, 111, "a", "/newhunt")
    handle_message(db, states, 111, "a", "half-typed name")
    reply = handle_message(db, states, 111, "a", "/myhunts")   # command mid-wizard
    assert 111 not in states                                   # wizard dropped
    assert "No hunts yet" in reply

def test_bot_myhunts_and_delete():
    from snagd.telegrambot import handle_message
    db, states = _bot_db(), {}
    db.upsert_user(111, "a")
    hid = db.add_hunt(111, Hunt(name="Gilet", query="patagonia gilet", max_price=90))
    listing = handle_message(db, states, 111, "a", "/myhunts")
    assert f"#{hid}" in listing and "Gilet" in listing
    # wrong id
    assert "No hunt" in handle_message(db, states, 111, "a", "/delete 9999")
    # right id
    assert "Deleted" in handle_message(db, states, 111, "a", f"/delete {hid}")
    assert db.list_hunts(111) == []
    db.close()

def test_bot_pause_resume_toggles_active_hunts():
    from snagd.telegrambot import handle_message
    db, states = _bot_db(), {}
    db.upsert_user(111, "a")
    db.add_hunt(111, Hunt(name="h", query="q"))
    handle_message(db, states, 111, "a", "/pause")
    assert db.all_active_hunts() == []          # paused -> not polled
    handle_message(db, states, 111, "a", "/resume")
    assert len(db.all_active_hunts()) == 1
    db.close()


# ---- observations: the comp database --------------------------------------

def test_observations_record_and_range():
    from snagd.observations import ObservationStore
    s = ObservationStore(":memory:")
    obs = [
        {"uid": "vinted:1", "source": "vinted", "brand": "Zimmermann",
         "item_key": "zimmermann:dress", "title": "Zimmermann dress", "size": "M",
         "price": 40.0, "currency": "GBP", "url": "u1"},
        {"uid": "vinted:2", "source": "vinted", "brand": "Zimmermann",
         "item_key": "zimmermann:dress", "title": "Zimmermann dress 2", "size": "S",
         "price": 120.0, "currency": "GBP", "url": "u2"},
        {"uid": "vinted:3", "source": "vinted", "brand": "Zimmermann",
         "item_key": "zimmermann:dress", "title": "Zimmermann dress 3", "size": "L",
         "price": 80.0, "currency": "GBP", "url": "u3"},
    ]
    s.record_many(obs)
    assert s.total() == 3
    r = s.comp_range("zimmermann:dress")
    assert r["n"] == 3 and r["min"] == 40.0 and r["max"] == 120.0 and r["median"] == 80.0
    # a £40 item sits at the bottom of the range
    assert s.percentile_of("zimmermann:dress", 40.0) == 0
    assert s.percentile_of("zimmermann:dress", 100.0) == 67   # 2 of 3 below
    s.close()

def test_observations_upsert_tracks_lifecycle():
    from snagd.observations import ObservationStore
    s = ObservationStore(":memory:")
    base = {"uid": "vinted:9", "source": "vinted", "brand": "Reformation",
            "item_key": "reformation:dress", "title": "Reformation dress",
            "size": "M", "currency": "GBP", "url": "u"}
    s.record_many([{**base, "price": 60.0}], now=1000.0)
    s.record_many([{**base, "price": 45.0}], now=2000.0)   # seller dropped the price
    assert s.total() == 1                                   # same listing, not a new row
    row = s.conn.execute("SELECT * FROM listings WHERE uid='vinted:9'").fetchone()
    assert row["times_seen"] == 2
    assert row["first_price"] == 60.0 and row["last_price"] == 45.0 and row["min_price"] == 45.0
    s.close()

def test_observations_mark_stale():
    from snagd.observations import ObservationStore
    s = ObservationStore(":memory:")
    s.record_many([{"uid": "vinted:5", "item_key": "k", "price": 10.0}], now=0.0)
    n = s.mark_stale(older_than_days=1.0, now=10 * 86400)
    assert n == 1
    row = s.conn.execute("SELECT status FROM listings WHERE uid='vinted:5'").fetchone()
    assert row["status"] == "gone"
    s.close()


if __name__ == "__main__":
    import traceback
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    passed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
            passed += 1
        except Exception:
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
    print(f"\n{passed}/{len(fns)} passed")
    sys.exit(0 if passed == len(fns) else 1)


# ---------------- quality rules (Dec 2026) ----------------

def _L(title, price=50.0):
    from snagd.models import Listing
    return Listing("depop", title, title, "https://x", price, "GBP", "M", "")


def test_fakes_dropped_even_without_exclude():
    from snagd.matcher import matches
    from snagd.models import Hunt
    h = Hunt(name="Canada Goose Parka Black Mens", query="canada goose parka mens", require_all=["canada"], max_price=300)
    assert not matches(_L("CANADA GOOSE MACMILLAN PARKA – PREMIUM SUPERCLONE"), h)
    assert not matches(_L("Canada Goose parka 1:1 quality"), h)
    assert matches(_L("Canada Goose MacMillan Parka mens black"), h)


def test_gender_from_hunt():
    from snagd.matcher import matches
    from snagd.models import Hunt
    mens = Hunt(name="Canada Goose Parka Black Mens", query="canada goose parka", require_all=["canada"], max_price=300)
    assert not matches(_L("Canada Goose Women's Black Hooded Down Parka"), mens)
    assert not matches(_L("Canada Goose ladies parka"), mens)
    assert matches(_L("Canada Goose Men's Black Hooded Parka"), mens)
    assert matches(_L("Canada Goose parka black"), mens)                 # no gender stated: keep
    womens = Hunt(name="Barbour womens", query="barbour beadnell womens", max_price=100)
    assert not matches(_L("Barbour Bedale men's wax jacket"), womens)
    assert matches(_L("Barbour Beadnell women's wax jacket"), womens)
    anyone = Hunt(name="Nano Puff", query="patagonia nano puff", max_price=60)
    assert matches(_L("Patagonia Women's Nano Puff Jacket"), anyone)    # hunt didn't say: keep


def test_accessories_dropped_from_garment_hunts():
    from snagd.matcher import matches
    from snagd.models import Hunt
    h = Hunt(name="Patagonia Nano Puff Black", query="patagonia nano puff jacket", require_all=["patagonia", "nano", "puff"], max_price=60)
    assert not matches(_L("Patagonia Nano Puff Mittens NWT"), h)
    assert matches(_L("Patagonia Nano Puff M black"), h)                 # no garment word, no accessory: keep
    assert matches(_L("Patagonia Nano Puff jacket with hood and cap"), h)
    beanie = Hunt(name="Acne Studios Kids Grey Beanie 8 Year", query="acne studios kids beanie", max_price=40)
    assert matches(_L("Acne Studios kids beanie grey", 30), beanie)          # accessory hunt: keep


def test_seed_exclude_word_in_hunt_itself_does_not_block():
    from snagd.matcher import matches
    from snagd.models import Hunt
    h = Hunt(name="Acne Studios Kids Grey Beanie", query="acne studios kids beanie", exclude=["kids", "baby", "dupe"], max_price=40)
    assert matches(_L("Acne Studios kids beanie", 30), h)
    assert not matches(_L("Acne Studios baby beanie", 30), h)
