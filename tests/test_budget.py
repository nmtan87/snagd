import sqlite3
from datetime import datetime

from snagd import proxy_budget as pb


def db_with(gb, month="2026-12"):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE proxy_usage (month TEXT PRIMARY KEY, bytes INTEGER NOT NULL)")
    c.execute("INSERT INTO proxy_usage VALUES (?,?)", (month, int(gb * 1e9)))
    return c


def test_default_budget_and_off_without_proxy(monkeypatch):
    monkeypatch.setenv("SCRAPE_PROXY", "http://u:p@h:1")
    monkeypatch.delenv("PROXY_BUDGET_GB", raising=False)
    assert pb.status(db_with(1), datetime(2026, 12, 16))["budget_gb"] == 15
    monkeypatch.delenv("SCRAPE_PROXY", raising=False)
    monkeypatch.setenv("PROXY_BUDGET_GB", "15")
    assert pb.status(db_with(99), datetime(2026, 12, 20))["level"] == 0


def test_levels(monkeypatch):
    monkeypatch.setenv("SCRAPE_PROXY", "http://u:p@h:1")
    monkeypatch.setenv("PROXY_BUDGET_GB", "15")
    mid = datetime(2026, 12, 16, 12)                         # ~half the month gone
    assert pb.status(db_with(4), mid)["level"] == 0          # projected ~8 GB
    assert pb.status(db_with(6.5), mid)["level"] == 1        # projected ~13 GB (>80%)
    assert pb.status(db_with(9), mid)["level"] == 2          # projected ~18 GB
    assert pb.status(db_with(15), mid)["level"] == 3         # used up
    assert pb.status(db_with(1), datetime(2026, 12, 1, 9))["level"] == 0      # first days: no projection
    assert pb.status(db_with(15, "2026-11"), datetime(2026, 12, 2))["level"] == 0  # new month resets


def test_meter_and_flush(monkeypatch):
    monkeypatch.setenv("SCRAPE_PROXY", "http://u:p@h:1")
    c = sqlite3.connect(":memory:")
    pb.add(450_000); pb.add(80_000)
    pb.flush(c, datetime(2026, 12, 3))
    used = c.execute("SELECT bytes FROM proxy_usage WHERE month='2026-12'").fetchone()[0]
    assert used == 530_000 + 2 * pb.HEADER_OVERHEAD


def test_engine_stops_proxied_sites_at_level_3(monkeypatch, tmp_path):
    from snagd.config import Settings
    from snagd.db import HuntDB
    from snagd.engine import Engine
    from snagd.models import Hunt, Listing
    from snagd.store import SeenStore
    monkeypatch.setenv("SCRAPE_PROXY", "http://u:p@h:1")
    monkeypatch.setenv("PROXY_BUDGET_GB", "1")
    path = str(tmp_path / "s.db")
    db = HuntDB(path)
    db.upsert_user(1, "u")
    db.add_hunt(1, Hunt(name="h", query="q", sources=["vinted", "ebay"], expand_synonyms=False))
    db.conn.execute("CREATE TABLE IF NOT EXISTS proxy_usage (month TEXT PRIMARY KEY, bytes INTEGER NOT NULL)")
    db.conn.execute("INSERT INTO proxy_usage VALUES (?,?)", (datetime.now().strftime("%Y-%m"), int(2e9)))
    db.conn.commit()
    calls = []
    class S:
        def __init__(self, n): self.n = n
        def safe_search(self, q, limit=30): calls.append(self.n); return []
    monkeypatch.setattr("snagd.watchdog.notify_owner", lambda t, b: calls.append("notified"))
    eng = Engine(Settings(60, [], None, None, None, None, "EBAY_GB", "vinted.co.uk", "gb", "GBP"),
                 SeenStore(path), db, None)
    eng.sources = {"vinted": S("vinted"), "ebay": S("ebay")}
    eng.run_once()
    assert "vinted" not in calls and "ebay" in calls and "notified" in calls


def test_settle_hysteresis():
    from snagd.proxy_budget import settle
    st = lambda level, proj: {"level": level, "budget_gb": 15, "projected_gb": proj}
    assert settle(st(2, 16), 0) == 2                 # rises straight away
    assert settle(st(1, 14), 2) == 2                 # just under budget: hold at 2
    assert settle(st(1, 13), 2) == 1                 # comfortably under (13 < 13.5): step down
    assert settle(st(0, 11.5), 1) == 1               # 11.5 > 0.9*12: hold
    assert settle(st(0, 10), 1) == 0
    assert settle(st(0, None), 3) == 0               # new month resets
