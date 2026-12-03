"""Why does Depop return 403 on the server? Tries a few ways of fetching one search page
and prints only status codes and sizes (no secrets). Run on the server:

  sudo -u snagd /opt/snagd/venv/bin/python /opt/snagd/app/deploy/depop_proxy_probe.py

Uses well under 20 MB of proxy data.
"""
import os
import sys
import time
from urllib.parse import urlsplit, urlunsplit

sys.path.insert(0, "/opt/snagd/app")
from snagd.config import load_dotenv  # noqa: E402

load_dotenv("/opt/snagd/app/.env")
from curl_cffi import requests as cr  # noqa: E402

PROXY = os.environ.get("SCRAPE_PROXY", "")
URL = "https://www.depop.com/search/"
PARAMS = {"q": "Patagonia nano puff", "sort": "newlyListed"}


def with_port(proxy: str, port: int) -> str:
    p = urlsplit(proxy)
    netloc = p.netloc.rsplit(":", 1)[0] + f":{port}"
    return urlunsplit((p.scheme, netloc, p.path, p.query, p.fragment))


def attempt(label, proxy=None, impersonate="chrome", warm=False):
    s = cr.Session(impersonate=impersonate)
    s.headers.update({"Accept-Language": "en-GB,en;q=0.9"})
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
    try:
        if warm:
            h = s.get("https://www.depop.com/", timeout=25)
            time.sleep(2)
            warm_note = f" (home {h.status_code})"
        else:
            warm_note = ""
        r = s.get(URL, params=PARAMS, headers={"Accept": "text/html"}, timeout=25)
        server = r.headers.get("server", "?")
        print(f"{label:<44} {r.status_code}  {len(r.content)//1024} KB  server={server}{warm_note}")
    except Exception as e:  # noqa: BLE001
        print(f"{label:<44} ERROR {type(e).__name__}: {str(e)[:80]}")
    time.sleep(2)


if not PROXY:
    print("SCRAPE_PROXY not set")
port = urlsplit(PROXY).port if PROXY else None
print(f"proxy host port: {port}")
attempt("1. no proxy (server's own IP)")
attempt("2. proxy, chrome", PROXY)
attempt("3. proxy, safari", PROXY, impersonate="safari17_0")
attempt("4. proxy, chrome, homepage first", PROXY, warm=True)
if PROXY:
    attempt("5. sticky proxy IP (port 10000), chrome", with_port(PROXY, 10000))
    attempt("6. sticky proxy IP, homepage first", with_port(PROXY, 10001), warm=True)
    attempt("7. sticky proxy IP, safari", with_port(PROXY, 10002), impersonate="safari17_0")
