"""Probe what the Alpaca free tier actually exposes.

We need three things for the overnight order-flow design:
  1. historical trades with exchange codes and sizes  -> odd-lot flow
  2. historical quotes                                -> midpoint signing
  3. opening/closing auction prints                   -> the capacity filter

This script asks for each and reports the HTTP status and a sample, so we know
where the free tier's ceiling is before building anything on top of it.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_env() -> dict[str, str]:
    env = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


ENV = load_env()
KEY = ENV.get("ALPACA_API_KEY") or os.environ.get("ALPACA_API_KEY", "")
SECRET = ENV.get("ALPACA_API_SECRET") or os.environ.get("ALPACA_API_SECRET", "")
DATA = "https://data.alpaca.markets"


def get(path: str, params: dict | None = None) -> tuple[int, object]:
    url = DATA + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "APCA-API-KEY-ID": KEY,
            "APCA-API-SECRET-KEY": SECRET,
            "accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        return e.code, body
    except Exception as e:  # noqa: BLE001
        return -1, str(e)[:300]


def show(label: str, status: int, body: object, keys: int = 3) -> None:
    print(f"\n--- {label}")
    print(f"    status {status}")
    if status != 200:
        print(f"    {body}")
        return
    if isinstance(body, dict):
        for k, v in body.items():
            if isinstance(v, list):
                print(f"    {k}: {len(v)} items")
                for item in v[:keys]:
                    print(f"      {json.dumps(item)[:220]}")
            else:
                print(f"    {k}: {json.dumps(v)[:220]}")
    else:
        print(f"    {str(body)[:300]}")


def main() -> None:
    print(f"key {KEY[:8]}... secret {'set' if SECRET else 'MISSING'}")
    if not KEY or not SECRET:
        raise SystemExit("missing credentials")

    # 1. auth / account
    req = urllib.request.Request(
        "https://paper-api.alpaca.markets/v2/account",
        headers={"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            acct = json.loads(r.read().decode())
        print(f"\naccount ok: status={acct.get('status')} "
              f"equity={acct.get('equity')} currency={acct.get('currency')}")
    except Exception as e:  # noqa: BLE001
        print(f"\naccount FAILED: {e}")

    # 2. historical trades, both feeds
    for feed in ("iex", "sip"):
        s, b = get("/v2/stocks/AAPL/trades",
                   {"start": "2024-06-03T14:00:00Z", "end": "2024-06-03T14:05:00Z",
                    "limit": 5, "feed": feed})
        show(f"trades AAPL feed={feed}", s, b)

    # 3. how far back does history go
    for start in ("2016-01-05", "2020-01-06", "2024-01-02"):
        s, b = get("/v2/stocks/AAPL/trades",
                   {"start": f"{start}T14:30:00Z", "end": f"{start}T14:31:00Z",
                    "limit": 2, "feed": "sip"})
        show(f"trades history from {start}", s, b, keys=1)

    # 4. quotes
    s, b = get("/v2/stocks/AAPL/quotes",
               {"start": "2024-06-03T14:00:00Z", "end": "2024-06-03T14:00:10Z",
                "limit": 3, "feed": "sip"})
    show("quotes AAPL sip", s, b)

    # 5. auctions - the capacity filter depends on this
    for path in ("/v2/stocks/AAPL/auctions", "/v2/stocks/auctions"):
        s, b = get(path, {"start": "2024-06-03", "end": "2024-06-04",
                          "limit": 5, "feed": "sip"})
        show(f"auctions {path}", s, b)

    # 6. bars, for the daily panel
    s, b = get("/v2/stocks/AAPL/bars",
               {"start": "2024-06-01", "end": "2024-06-05", "timeframe": "1Day",
                "limit": 5, "feed": "sip"})
    show("daily bars AAPL sip", s, b)

    # 7. overnight session bars - the 23/5 angle
    s, b = get("/v2/stocks/AAPL/bars",
               {"start": "2024-06-03T00:00:00Z", "end": "2024-06-03T08:00:00Z",
                "timeframe": "5Min", "limit": 5, "feed": "sip"})
    show("overnight 5min bars AAPL sip", s, b)


if __name__ == "__main__":
    main()
