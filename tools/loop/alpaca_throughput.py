"""Measure the true cost of pulling trade prints, and check the odd-lot signal exists.

Before committing to a universe x window, we need three numbers:
  - how many trades one liquid stock-day actually contains
  - how many HTTP requests that takes (page size, rate limit)
  - what fraction of those prints are odd lots, and whether they are signable

Everything downstream scales off these.
"""

from __future__ import annotations

import json
import time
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
KEY = ENV["ALPACA_API_KEY"]
SECRET = ENV["ALPACA_API_SECRET"]
DATA = "https://data.alpaca.markets"


def get(path: str, params: dict) -> dict:
    url = DATA + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET},
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(2 + attempt * 3)
                continue
            raise
    raise RuntimeError("rate limited out")


def pull_day(symbol: str, day: str, start_utc: str, end_utc: str) -> dict:
    """Stream every trade in a window, return counts and odd-lot stats."""
    n_trades = 0
    n_odd = 0
    odd_buy = 0
    odd_sell = 0
    odd_shares = 0
    n_requests = 0
    last_price = None
    token = None
    t0 = time.time()

    while True:
        params = {
            "start": f"{day}T{start_utc}",
            "end": f"{day}T{end_utc}",
            "limit": 10000,
            "feed": "sip",
        }
        if token:
            params["page_token"] = token
        body = get(f"/v2/stocks/{symbol}/trades", params)
        n_requests += 1
        for tr in body.get("trades") or []:
            n_trades += 1
            size = tr.get("s", 0)
            price = tr.get("p", 0.0)
            conds = tr.get("c") or []
            # tick rule: sign against the previous print
            if last_price is None:
                sign = 0
            elif price > last_price:
                sign = 1
            elif price < last_price:
                sign = -1
            else:
                sign = 0
            last_price = price
            if "I" in conds or size < 100:
                n_odd += 1
                odd_shares += size
                if sign > 0:
                    odd_buy += size
                elif sign < 0:
                    odd_sell += size
        token = body.get("next_page_token")
        if not token:
            break

    elapsed = time.time() - t0
    return {
        "symbol": symbol,
        "day": day,
        "window": f"{start_utc}-{end_utc}",
        "trades": n_trades,
        "odd_lot_trades": n_odd,
        "odd_lot_share": round(n_odd / n_trades, 4) if n_trades else None,
        "odd_lot_shares": odd_shares,
        "odd_buy_shares": odd_buy,
        "odd_sell_shares": odd_sell,
        "odd_imbalance": round((odd_buy - odd_sell) / (odd_buy + odd_sell), 4)
        if (odd_buy + odd_sell) else None,
        "requests": n_requests,
        "seconds": round(elapsed, 1),
    }


def main() -> None:
    out = []
    # full regular session, one liquid name
    out.append(pull_day("AAPL", "2024-06-03", "13:30:00Z", "20:00:00Z"))
    print(json.dumps(out[-1]))
    # the two windows the signal actually needs
    out.append(pull_day("AAPL", "2024-06-03", "19:00:00Z", "20:00:00Z"))
    print(json.dumps(out[-1]))
    out.append(pull_day("AAPL", "2024-06-03", "11:00:00Z", "13:28:00Z"))
    print(json.dumps(out[-1]))
    # a mid-cap for contrast
    out.append(pull_day("NVR", "2024-06-03", "13:30:00Z", "20:00:00Z"))
    print(json.dumps(out[-1]))

    p = ROOT / "results" / "alpaca_throughput.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\nwrote {p}")


if __name__ == "__main__":
    main()
