import sqlite3
from datetime import datetime

from snagd import watchdog as w

NOW = datetime(2026, 12, 3, 14, 0, 0)


def log(*lines):
    return "\n".join(lines)


def test_healthy():
    t = log("03/12 13:55:10 INFO snagd.engine: sites: depop=2ok/0fail ebay=2ok/0fail vinted=2ok/0fail",
            "03/12 13:55:11 INFO root: Cycle done — 0 new match(es). Sleeping 180s.")
    p = w.parse_poller_log(t, NOW)
    assert p["last_cycle"] < 300
    assert w.problems_from(p, True, True) == {}


def test_poller_stalled_or_never_ran():
    stale = w.parse_poller_log("03/12 13:20:00 INFO root: Cycle done — 0 new match(es).", NOW)
    assert "poller" in w.problems_from(stale, True, True)
    assert "poller" in w.problems_from(w.parse_poller_log("", NOW), True, True)


def test_site_blocked_only_when_every_search_fails():
    blocked = log(*[f"03/12 13:{m}:00 INFO snagd.engine: sites: depop=0ok/2fail vinted=2ok/0fail" for m in (40, 45, 50)],
                  "03/12 13:55:00 INFO root: Cycle done — 0 new match(es).")
    probs = w.problems_from(w.parse_poller_log(blocked, NOW), True, True)
    assert list(probs) == ["site:depop"]
    flaky = log("03/12 13:40:00 INFO snagd.engine: sites: depop=0ok/2fail",
                "03/12 13:45:00 INFO snagd.engine: sites: depop=2ok/0fail",
                "03/12 13:50:00 INFO snagd.engine: sites: depop=0ok/2fail",
                "03/12 13:55:00 INFO root: Cycle done — 0 new match(es).")
    assert w.problems_from(w.parse_poller_log(flaky, NOW), True, True) == {}     # one good cycle = fine
    old = log("03/12 12:00:00 INFO snagd.engine: sites: depop=0ok/9fail",
              "03/12 13:55:00 INFO root: Cycle done — 0 new match(es).")
    assert w.problems_from(w.parse_poller_log(old, NOW), True, True) == {}       # outside the 30-min window


def test_web_and_tunnel_down():
    ok = w.parse_poller_log("03/12 13:59:00 INFO root: Cycle done", NOW)
    assert set(w.problems_from(ok, False, False)) == {"web", "tunnel"}


def test_alerts_once_then_all_clear(monkeypatch):
    sent, restarted = [], []
    monkeypatch.setattr(w, "notify_owner", lambda t, b: sent.append(t))
    monkeypatch.setattr(w, "restart", lambda s: restarted.append(s))
    monkeypatch.setattr(w, "http_ok", lambda url, timeout=10: False)
    monkeypatch.setattr(w, "backup", lambda now: None)
    state = {"open": {}, "last_backup": ""}
    w.check_once(state, NOW)
    w.check_once(state, NOW)                                  # same problem again: no second alert
    assert sent.count("⚠️ Snagd problem") == len(state["open"]) and restarted == ["start_web.cmd"] * 2
    monkeypatch.setattr(w, "http_ok", lambda url, timeout=10: True)
    monkeypatch.setattr(w, "parse_poller_log", lambda text, now: {"last_cycle": 60, "fails": {}, "oks": {}})
    w.check_once(state, NOW)
    assert state["open"] == {} and "✅ Snagd recovered" in sent


def test_backup_rotates(tmp_path, monkeypatch):
    src = tmp_path / "snagd.db"
    with sqlite3.connect(src) as c:
        c.execute("create table t(x)"); c.execute("insert into t values (1)")
    monkeypatch.setattr(w, "ROOT", tmp_path)
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "b"))
    for d in range(1, 18):
        w.backup(datetime(2026, 12, d, 3, 0))
    files = sorted((tmp_path / "b").glob("snagd-*.db"))
    assert len(files) == 14 and files[-1].name == "snagd-2026-12-17.db"
    assert sqlite3.connect(files[-1]).execute("select x from t").fetchone() == (1,)
