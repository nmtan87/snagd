"""Web app on top of the engine: API, plan limits, Stripe, and the full path
web sign-up -> hunt -> engine poll -> push alert in the feed (no network)."""
import hashlib, hmac, json, os, tempfile, time

import pytest

DB = os.path.join(tempfile.mkdtemp(), "snagd.db")
os.environ.update(SNAGD_DB=DB, PUBLIC_URL="http://testserver", FREE_HUNTS="1", STRIPE_WEBHOOK_SECRET="whsec_t", STRIPE_PAYMENT_LINK="https://buy.stripe.com/t")

from fastapi.testclient import TestClient  # noqa: E402
from snagd import web_accounts as wa  # noqa: E402
from snagd.webapi import app  # noqa: E402

RETRO = {"name": "Retro-X", "query": "patagonia retro x", "must": ["retro"], "sizes": ["M"],
         "max_price": 90, "sites": ["vinted", "depop"], "colors": ["navy"]}


def client(email):
    from snagd import webapi
    webapi._attempts.clear()            # tests sign up more accounts than the per-IP limit allows
    c = TestClient(app)
    assert c.post("/api/signup", json={"email": email, "password": "hunter2hunter2"}).status_code == 200
    return c


def signed(ev):
    b = json.dumps(ev).encode(); t = int(time.time())
    return b, {"stripe-signature": f"t={t},v1={hmac.new(b'whsec_t', f'{t}.'.encode() + b, hashlib.sha256).hexdigest()}"}


def test_chat_id_mapping():
    assert wa.account_for(wa.chat_id_for(7)) == 7
    assert not wa.is_web_chat(123456789) and not wa.is_web_chat(-1001234567890)   # real Telegram ids


def test_hunt_stored_in_engine_format():
    c = client("a@x.com")
    h = c.post("/api/hunts", json=RETRO).json()
    assert h["sites"] == ["vinted", "depop"] and h["must"] == ["retro"] and "kids" not in h["exclude"]
    from snagd.db import HuntDB
    [hunt] = [x for x in HuntDB(DB).all_active_hunts() if x.id == h["id"]]
    assert hunt.require_all == ["retro"] and "kids" in hunt.exclude and hunt.colors == ["navy"]
    assert wa.is_web_chat(hunt.chat_id)


def test_limits_upgrade_downgrade():
    c = client("b@x.com")
    c.post("/api/hunts", json=RETRO)
    assert c.post("/api/hunts", json={**RETRO, "name": "2"}).status_code == 402
    url = c.get("/api/me").json()["checkout_url"]; uid = url.split("client_reference_id=")[1].split("&")[0]
    b, h = signed({"type": "checkout.session.completed", "data": {"object": {"client_reference_id": uid, "customer": "cus_b"}}})
    assert TestClient(app).post("/api/stripe/webhook", content=b, headers=h).status_code == 200
    for i in range(3):
        assert c.post("/api/hunts", json={**RETRO, "name": f"x{i}"}).status_code == 200
    b, h = signed({"type": "customer.subscription.deleted", "data": {"object": {"customer": "cus_b"}}})
    TestClient(app).post("/api/stripe/webhook", content=b, headers=h)
    me = c.get("/api/me").json()
    assert me["plan"] == "free" and me["active_hunts"] == 1          # newest three paused
    assert TestClient(app).post("/api/stripe/webhook", content=b, headers={"stripe-signature": "t=1,v1=x"}).status_code == 400


def test_isolation():
    a, b = client("c@x.com"), client("d@x.com")
    hid = a.post("/api/hunts", json=RETRO).json()["id"]
    assert b.put(f"/api/hunts/{hid}", json=RETRO).status_code == 404
    assert b.delete(f"/api/hunts/{hid}").status_code == 404


def test_engine_poll_pushes_to_web_and_telegram_still_works():
    from snagd.config import Settings
    from snagd.db import HuntDB
    from snagd.engine import Engine
    from snagd.models import Hunt, Listing
    from snagd.store import SeenStore
    from snagd.webpush import RoutingNotifier

    db = HuntDB(DB)
    db.conn.execute("UPDATE hunts SET active=0")
    db.conn.commit()
    web = client("e@x.com")
    web.post("/api/hunts", json=RETRO)
    db.upsert_user(555, "tg_user")                                        # a Telegram user, same engine
    db.add_hunt(555, Hunt(name="TG Retro", query="patagonia retro x", sources=["vinted"], max_price=200))

    class FakeVinted:
        def safe_search(self, q, limit=30):
            return [Listing("vinted", "42", "Patagonia Retro-X navy fleece", "https://v/42", 70.0, "GBP", "M", "Patagonia")]

    class FakeTelegram:
        sent = []
        def send(self, text, chat_id, disable_preview=False):
            self.sent.append(chat_id); return True

    tg = FakeTelegram()
    s = Settings(60, [], None, None, None, None, "EBAY_GB", "vinted.co.uk", "gb", "GBP")
    eng = Engine(s, SeenStore(DB), db, RoutingNotifier(tg, DB))
    eng.sources = {"vinted": FakeVinted(), "depop": FakeVinted()}
    eng.run_once()
    feed = web.get("/api/alerts").json()
    assert len(feed) == 1 and feed[0]["price"] == 70 and feed[0]["site"] == "vinted"   # once, despite 2 sources
    assert tg.sent == [555]                                                             # Telegram untouched
    eng.run_once()
    assert len(web.get("/api/alerts").json()) == 1 and tg.sent == [555]                # no repeats


def test_static():
    c = TestClient(app)
    assert "Snagd" in c.get("/").text and "depop" in c.get("/app.js").text


def test_query_tidied_and_gillet_synonym():
    c = client("g@x.com")
    h = c.post("/api/hunts", json={"name": "Patagonia Gillet M Navy", "query": "Patagonia Gillet M Navy",
                                   "must": ["Patagonia"], "max_price": 60, "sizes": ["M"]}).json()
    assert h["query"] == "Patagonia Gillet" and h["sizes"] == ["M"] and h["colors"] == ["navy"]
    from snagd.models import Hunt
    terms = Hunt(name="t", query=h["query"]).search_terms()
    assert any("vest" in t.lower() for t in terms) and any("gilet" in t.lower() for t in terms)


def test_first_search_is_quiet_then_pushes(monkeypatch):
    from snagd import webpush
    from snagd.config import Settings
    from snagd.db import HuntDB
    from snagd.engine import Engine
    from snagd.models import Listing
    from snagd.store import SeenStore

    pushed = []
    monkeypatch.setattr(webpush, "send_push", lambda db, acct, p: pushed.append(p["tag"]) or 1)
    db = HuntDB(DB); db.conn.execute("UPDATE hunts SET active=0"); db.conn.commit()
    web = client("q@x.com")
    hid = web.post("/api/hunts", json={**RETRO, "sites": ["vinted"]}).json()["id"]
    live = [Listing("vinted", "100", "Patagonia Retro-X fleece", "u", 60.0, "GBP", "M")]

    class Src:
        def safe_search(self, q, limit=30):
            return live

    eng = Engine(Settings(60, [], None, None, None, None, "EBAY_GB", "vinted.co.uk", "gb", "GBP"),
                 SeenStore(DB), db, webpush.RoutingNotifier(None, DB))
    eng.sources = {"vinted": Src()}
    eng.run_once()                                                    # first pass: feed, no push
    assert pushed == [] and web.get("/api/alerts").json()[0]["initial"] == 1
    live.append(Listing("vinted", "101", "Patagonia Retro-X jacket", "u", 70.0, "GBP", "M"))
    eng.run_once()                                                    # new listing: pushed
    assert pushed == ["vinted:101"]
    feed = web.get("/api/alerts").json()
    assert [a["initial"] for a in feed] == [0, 1]
    # changing the search re-primes: next pass is quiet again
    web.put(f"/api/hunts/{hid}", json={**RETRO, "sites": ["vinted"], "max_price": 80})
    live.append(Listing("vinted", "102", "Patagonia Retro-X vest", "u", 75.0, "GBP", "M"))
    eng.run_once()
    assert pushed == ["vinted:101"]


def test_sizes_expand_and_medium_matches():
    from snagd.db import HuntDB
    from snagd.matcher import matches
    from snagd.models import Listing
    c = client("s@x.com")
    h = c.post("/api/hunts", json={**RETRO, "sizes": ["M"]}).json()
    assert h["sizes"] == ["M"]                                     # app shows the short form
    [hunt] = [x for x in HuntDB(DB).all_active_hunts() if x.id == h["id"]]
    assert "Medium" in hunt.sizes
    medium = Listing("ebay", "9", "Patagonia Retro-X Jacket Mens Medium", "u", 70.0, "GBP")
    assert matches(medium, hunt)


def test_ebay_filters_to_uk():
    from snagd.sources.ebay import EbaySource
    e = EbaySource("id", "secret", "EBAY_GB")
    captured = {}
    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"itemSummaries": []}
    e._get_token = lambda: "t"
    e.session.get = lambda url, headers=None, params=None, timeout=None: captured.update(params) or R()
    e.search("patagonia")
    assert "itemLocationCountry:GB" in captured["filter"]


def test_country_per_account():
    from snagd.config import Settings
    from snagd.db import HuntDB
    from snagd.engine import Engine
    from snagd.store import SeenStore
    from snagd import webapi
    webapi._attempts.clear()
    dk = TestClient(app)
    assert dk.post("/api/signup", json={"email": "dk@x.com", "password": "hunter2hunter2", "country": "DK"}).status_code == 200
    me = dk.get("/api/me").json()
    assert me["country"] == "DK" and me["currency"] == "DKK" and me["country_sites"] == ["vinted"]
    hid = dk.post("/api/hunts", json={**RETRO, "sites": ["vinted"]}).json()["id"]
    [h] = [x for x in HuntDB(DB).all_active_hunts() if x.id == hid]
    assert h.country == "DK"
    s = Settings(60, [], None, None, "id", "secret", "EBAY_GB", "vinted.co.uk", "gb", "GBP")
    eng = Engine(s, SeenStore(DB), HuntDB(DB), None)
    dks = eng._sources_for("DK")
    assert set(dks) == {"vinted"} and dks["vinted"].domain == "vinted.dk" and dks["vinted"].currency == "DKK"
    us = eng._sources_for("US")
    assert us["ebay"].marketplace == "EBAY_US" and us["vinted"].domain == "vinted.com"
    assert eng._sources_for("GB") is eng.sources and eng._sources_for("") is eng.sources
    # switching country moves every hunt and re-primes it
    assert dk.put("/api/account", json={"country": "US"}).status_code == 200
    [h] = [x for x in HuntDB(DB).all_active_hunts() if x.id == hid]
    assert h.country == "US" and dk.get("/api/me").json()["symbol"] == "$"
    assert dk.put("/api/account", json={"country": "ZZ"}).status_code == 422


def test_unknown_country_falls_back_to_uk():
    c = TestClient(app)
    c.post("/api/signup", json={"email": "zz@x.com", "password": "hunter2hunter2", "country": "ZZ"})
    assert c.get("/api/me").json()["country"] == "GB"


def test_depop_search_page_parser():
    import json as _j
    from snagd.sources.depop_page import parse_search_page
    prod = {"id": 1, "brand_id": 380, "brand_name": "Patagonia", "status": "STATUS_ONSALE",
            "description": "Patagonia Nano Puff Jacket Mens Medium\n\nGreat condition", "slug": "abc-nano-puff-1a2b",
            "sizes": [{"name": "M"}], "preview": {"formats": {"P0": {"url": "https://media-photos.depop.com/x/P0.jpg"}}},
            "pricing": {"currency": "GBP", "current_price": {"total_price": "60.14",
                        "price_breakdown": {"price": {"amount": "53.00"}}}}}
    sold = {**prod, "id": 2, "slug": "sold-one-9z", "status": "STATUS_SOLD"}
    push = _j.dumps(_j.dumps({"x": [prod, sold]}))[1:-1]
    page = (f'<a aria-label="Patagonia mens jacket" href="/products/abc-nano-puff-1a2b/">'
            f'<p class="x_brandName">Patagonia</p><p aria-description="Price">£60.14</p></a>'
            f'<a aria-label="Old" href="/products/sold-one-9z/"></a>'
            f'<a aria-label="Card only" href="/products/card-only-77/"><p class="q_sizeAttributeText">L</p>'
            f'<p aria-description="Full price">£40.00</p> <p aria-description="Discounted price">£31.99</p></a>'
            f'<script>self.__next_f.push([1,"{push}"])</script>')
    items = {i.source_id: i for i in parse_search_page(page)}
    a = items["abc-nano-puff-1a2b"]
    assert a.title == "Patagonia Nano Puff Jacket Mens Medium" and a.price == 53.0 and a.size == "M"
    assert "sold-one-9z" not in items                                   # sold items dropped
    assert items["card-only-77"].price == 31.99 and items["card-only-77"].size == "L"   # card fallback, sale price


def test_site_coming_back_is_quiet(monkeypatch):
    """Depop 403s for a while, then starts working: its backlog must NOT be pushed."""
    from snagd import webpush
    from snagd.config import Settings
    from snagd.db import HuntDB
    from snagd.engine import Engine
    from snagd.models import Listing
    from snagd.store import SeenStore
    pushed = []
    monkeypatch.setattr(webpush, "send_push", lambda db, acct, p: pushed.append(p["tag"]) or 1)
    db = HuntDB(DB); db.conn.execute("UPDATE hunts SET active=0"); db.conn.commit()
    web = client("back@x.com")
    web.post("/api/hunts", json={**RETRO, "sites": ["vinted", "depop"]})
    v = [Listing("vinted", "v1", "Patagonia Retro-X", "u", 60.0, "GBP", "M")]
    d = []                                                    # depop "blocked": returns nothing
    class S:
        def __init__(self, box): self.box = box
        def safe_search(self, q, limit=30): return list(self.box)
    eng = Engine(Settings(60, [], None, None, None, None, "EBAY_GB", "vinted.co.uk", "gb", "GBP"),
                 SeenStore(DB), db, webpush.RoutingNotifier(None, DB))
    eng.sources = {"vinted": S(v), "depop": S(d)}
    eng.run_once()                                            # vinted primed quietly; depop not
    d.extend([Listing("depop", "d1", "Patagonia Retro-X fleece", "u", 50.0, "GBP", "M"),
              Listing("depop", "d2", "Patagonia Retro-X jacket", "u", 55.0, "GBP", "M")])
    eng.run_once()                                            # depop works again: backlog quiet
    assert pushed == []
    d.append(Listing("depop", "d3", "Patagonia Retro-X vest", "u", 45.0, "GBP", "M"))
    v.append(Listing("vinted", "v2", "Patagonia Retro-X new", "u", 58.0, "GBP", "M"))
    eng.run_once()                                            # genuinely new on both: pushed
    assert sorted(pushed) == ["depop:d3", "vinted:v2"]


def test_identical_searches_are_pooled():
    from snagd.config import Settings
    from snagd.db import HuntDB
    from snagd.engine import Engine
    from snagd.models import Hunt, Listing
    from snagd.store import SeenStore
    db = HuntDB(DB); db.conn.execute("UPDATE hunts SET active=0"); db.conn.commit()
    for i in range(4):                                                   # 4 users, same hunt
        db.upsert_user(7000 + i, f"u{i}")
        db.add_hunt(7000 + i, Hunt(name="Nano", query="Patagonia Nano Puff", sources=["vinted"],
                                   expand_synonyms=False, max_price=100))
    db.upsert_user(7100, "other")
    db.add_hunt(7100, Hunt(name="Barbour", query="barbour bedale", sources=["vinted"],
                           expand_synonyms=False, max_price=100))
    calls = []
    class S:
        def safe_search(self, q, limit=30):
            calls.append(q); return [Listing("vinted", q[:3] + "1", q + " jacket", "u", 50.0, "GBP")]
    class N:
        sent = []
        def send(self, text, chat_id, disable_preview=False): self.sent.append(chat_id); return True
    n = N()
    eng = Engine(Settings(60, [], None, None, None, None, "EBAY_GB", "vinted.co.uk", "gb", "GBP"),
                 SeenStore(DB), db, n)
    eng.sources = {"vinted": S()}
    eng.run_once()
    assert len(calls) == 2 and eng.cycle_requests == 2                  # 5 hunts, 2 requests
    assert sorted(n.sent) == [7000, 7001, 7002, 7003, 7100]             # everyone still alerted


def test_min_price_saved_and_filters_fakes():
    from snagd.db import HuntDB
    from snagd.matcher import matches
    from snagd.models import Listing
    c = client("mn@x.com")
    h = c.post("/api/hunts", json={**RETRO, "query": "canada goose parka", "must": ["canada"],
                                   "max_price": 400, "min_price": 200}).json()
    assert h["min_price"] == 200
    [hunt] = [x for x in HuntDB(DB).all_active_hunts() if x.id == h["id"]]
    fake = Listing("depop", "f", "Canada Goose parka M", "u", 125.0, "GBP", "M")
    real = Listing("depop", "r", "Canada Goose parka M", "u", 320.0, "GBP", "M")
    assert not matches(fake, hunt) and matches(real, hunt)
    bad = c.post("/api/hunts", json={**RETRO, "max_price": 100, "min_price": 150})
    assert bad.status_code == 422 and "below" in bad.json()["error"]


def test_delete_account_erases_everything():
    c = client("gone@x.com")
    hid = c.post("/api/hunts", json=RETRO).json()["id"]
    cid = wa.chat_id_for(conn_id := wa.connect(DB).execute("SELECT id FROM web_accounts WHERE email='gone@x.com'").fetchone()[0])
    wa.connect(DB).execute("INSERT INTO web_alerts (account_id, hunt_id, hunt_name, uid, source, title, url, ts) VALUES (?,?,?,?,?,?,?,?)",
                           (conn_id, hid, "x", "vinted:1", "vinted", "t", "u", 1.0))
    assert c.post("/api/account/delete", json={"password": "wrong-wrong"}).status_code == 401
    assert c.post("/api/account/delete", json={"password": "hunter2hunter2"}).status_code == 200
    db = wa.connect(DB)
    assert db.execute("SELECT COUNT(*) FROM web_accounts WHERE id=?", (conn_id,)).fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM hunts WHERE chat_id=?", (cid,)).fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM users WHERE chat_id=?", (cid,)).fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM web_alerts WHERE account_id=?", (conn_id,)).fetchone()[0] == 0
    assert c.get("/api/me").status_code == 401
    assert TestClient(app).get("/privacy.html").status_code == 200


def test_password_reset_flow(tmp_path, monkeypatch):
    import re as _re
    from snagd import webapi
    sent = []
    monkeypatch.setattr(webapi, "send_email", lambda to, subj, html, text: sent.append((to, text)) or True)
    c = client("forgot@x.com")
    TestClient(app).post("/api/password/forgot", json={"email": "nobody@x.com"})          # unknown: silent
    assert sent == []
    webapi._attempts.clear()
    assert TestClient(app).post("/api/password/forgot", json={"email": "Forgot@x.com"}).status_code == 200
    token = _re.search(r"#/reset/([\w-]+)", sent[0][1]).group(1)
    stored = wa.connect(DB).execute("SELECT token_hash FROM web_reset_tokens").fetchall()
    assert token not in [r[0] for r in stored]                                            # only the hash is kept
    phone = TestClient(app)
    assert phone.post("/api/password/reset", json={"token": token, "password": "brandnew-pass"}).status_code == 200
    assert phone.get("/api/me").status_code == 200                                         # logged in
    assert c.get("/api/me").status_code == 401                                             # old session signed out
    assert TestClient(app).post("/api/password/reset", json={"token": token, "password": "another-pass"}).status_code == 400
    webapi._attempts.clear()
    assert TestClient(app).post("/api/login", json={"email": "forgot@x.com", "password": "brandnew-pass"}).status_code == 200


def test_status_page_needs_key_and_hides_emails(monkeypatch):
    monkeypatch.setenv("STATUS_KEY", "k" * 32)
    c = TestClient(app)
    assert c.get("/api/status").status_code == 404 and c.get("/api/status?key=wrong").status_code == 404
    r = c.get("/api/status?key=" + "k" * 32)
    assert r.status_code == 200 and "counts" in r.json()
    assert "@x.com" not in r.text


def test_hunts_expire_extend_and_found():
    import time as _t
    from snagd.db import HuntDB
    c = client("exp@x.com")
    h = c.post("/api/hunts", json=RETRO).json()
    assert h["state"] == "on" and 13.9 * 86400 < h["expires_at"] - _t.time() <= 14 * 86400
    live = lambda: [x.id for x in HuntDB(DB).all_active_hunts()]
    assert h["id"] in live()
    wa.connect(DB).execute("UPDATE hunts SET expires_at=? WHERE id=?", (_t.time() - 1, h["id"]))
    assert h["id"] not in live()                                           # expired: poller skips it
    assert [x for x in c.get("/api/hunts").json() if x["id"] == h["id"]][0]["state"] == "expired"
    assert c.post("/api/hunts", json={**RETRO, "name": "slot freed"}).status_code == 200   # expired doesn't count
    wa.connect(DB).execute("UPDATE hunts SET active=0 WHERE name='slot freed'")
    e = c.post(f"/api/hunts/{h['id']}/extend").json()
    assert e["state"] == "on" and h["id"] in live()
    f = c.post(f"/api/hunts/{h['id']}/found").json()
    assert f["state"] == "found" and h["id"] not in live()


def test_lifecycle_reminds_once_and_pauses_idle():
    import time as _t
    from snagd import lifecycle
    from snagd.db import HuntDB
    sent = []
    fake = lambda db, acct, p: sent.append((acct, p["title"])) or 1
    c = client("life@x.com")
    acct = wa.connect(DB).execute("SELECT id FROM web_accounts WHERE email='life@x.com'").fetchone()[0]
    h = c.post("/api/hunts", json=RETRO).json()
    wa.connect(DB).execute("UPDATE hunts SET expires_at=? WHERE id=?", (_t.time() + 86400, h["id"]))
    lifecycle.run(DB, push=fake); lifecycle.run(DB, push=fake)
    assert sent.count((acct, "⏳ Still hunting?")) == 1                     # reminded once
    wa.connect(DB).execute("UPDATE web_accounts SET last_seen=? WHERE id=?", (_t.time() - 30 * 86400, acct))
    r = lifecycle.run(DB, push=fake)
    assert r["paused_hunts"] >= 1 and (acct, "Snagd paused your hunts") in sent
    assert h["id"] not in [x.id for x in HuntDB(DB).all_active_hunts()]
    c.get("/api/me")                                                        # coming back clears the idle flag
    assert wa.connect(DB).execute("SELECT idle_paused_at FROM web_accounts WHERE id=?", (acct,)).fetchone()[0] is None


def test_click_tracking_and_tracker(monkeypatch):
    from snagd.webapi import conn
    web = client("clicker@x.com")
    c = conn()
    acct = c.execute("SELECT id FROM web_accounts WHERE email='clicker@x.com'").fetchone()[0]
    web.post("/api/hunts", json=RETRO)
    cur = c.execute("""INSERT INTO web_alerts (account_id, hunt_id, hunt_name, uid, source, title, price, currency,
                       url, ts, initial) VALUES (?,?,?,?,?,?,?,?,?,?,0)""",
                    (acct, None, "Retro-X", "vinted:99", "vinted", "Retro-X navy M", 70.0, "GBP", "https://v/99", time.time()))
    alert_id = cur.lastrowid
    assert web.get("/api/alerts").json()[0]["id"] == alert_id
    r = web.get(f"/go/{alert_id}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://v/99"
    web.get(f"/go/{alert_id}", follow_redirects=False)
    row = c.execute("SELECT clicks, first_click FROM web_alerts WHERE id=?", (alert_id,)).fetchone()
    assert row[0] == 2 and row[1]
    assert web.get("/go/999999", follow_redirects=False).headers["location"] == "/#/alerts"   # unknown: home, not anywhere

    monkeypatch.setenv("STATUS_KEY", "k" * 32)
    assert web.get("/api/tracker?key=wrong").status_code == 404
    page = web.get("/api/tracker?key=" + "k" * 32)
    assert page.status_code == 200 and "clicker@x.com" in page.text and "Retro-X" in page.text
    from snagd.webapi import tracker_data
    me = [a for a in tracker_data(c)["accounts"] if a["email"] == "clicker@x.com"][0]
    assert me["alerts"] == 1 and me["opened"] == 1 and me["hunts"][0]["name"] == "Retro-X"


def test_push_link_goes_via_click_counter(monkeypatch):
    from snagd import webpush
    from snagd.models import Hunt, Listing
    sent = []
    monkeypatch.setattr(webpush, "send_push", lambda db, acct, payload: sent.append(payload) or 1)
    web = client("pushlink@x.com")
    from snagd.webapi import conn
    acct = conn().execute("SELECT id FROM web_accounts WHERE email='pushlink@x.com'").fetchone()[0]
    n = webpush.RoutingNotifier(None, DB)
    monkeypatch.setattr(n, "is_primed", lambda hid, src: True)
    h = Hunt(name="Retro-X", query="patagonia retro x"); h.id = 4242
    n.deliver(Listing("vinted", "77", "Retro-X", "https://v/77", 50.0, "GBP", "M", "Patagonia"), h, "x", wa.chat_id_for(acct))
    assert sent and sent[0]["url"].startswith("/go/")
