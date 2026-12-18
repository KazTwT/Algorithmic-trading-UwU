"""Pull odd-lot order flow from Alpaca SIP prints, in parallel, resumably.

Two windows per stock-day:
  close  15:30-16:00 ET  -> where closing-auction positioning shows up
  pre    07:00-09:28 ET  -> where the next-morning imbalance forms

Signing uses the tick rule with carry-forward on zero ticks. The naive version
(assign 0 when price is unchanged) left ~68% of odd-lot shares unsigned on AAPL,
which is most of the signal thrown away.

Output is JSONL, one record per stock-day, so a crash costs one day not the run.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = "https://data.alpaca.markets"
OUT = ROOT / "data" / "orderflow" / "flow.jsonl"

# Alpaca Basic allows 200 historical requests/min. Stay under it.
RATE_PER_MIN = 170
_lock = threading.Lock()
_window_start = time.time()
_window_count = 0


def load_env() -> dict[str, str]:
    env = {}
    p = ROOT / ".env"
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


def throttle() -> None:
    global _window_start, _window_count
    with _lock:
        now = time.time()
        if now - _window_start >= 60.0:
            _window_start = now
            _window_count = 0
        _window_count += 1
        over = _window_count - RATE_PER_MIN
    if over > 0:
        time.sleep(min(60.0, over * 60.0 / RATE_PER_MIN))


def get(path: str, params: dict) -> dict:
    url = DATA + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url, headers={"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET}
    )
    for attempt in range(5):
        throttle()
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(2 + attempt * 4)
                continue
            raise
        except Exception:  # noqa: BLE001
            time.sleep(2 + attempt * 4)
    raise RuntimeError(f"gave up on {path}")


def scan(symbol: str, day: str, start: str, end: str) -> dict:
    """Stream one window, accumulate odd-lot signed volume."""
    n = 0
    odd_n = 0
    odd_sh = 0
    buy = 0
    sell = 0
    last_price = None
    last_sign = 0
    token = None

    while True:
        params = {
            "start": f"{day}T{start}",
            "end": f"{day}T{end}",
            "limit": 10000,
            "feed": "sip",
        }
        if token:
            params["page_token"] = token
        body = get(f"/v2/stocks/{symbol}/trades", params)
        for tr in body.get("trades") or []:
            n += 1
            size = tr.get("s", 0)
            price = tr.get("p", 0.0)
            if last_price is None:
                sign = 0
            elif price > last_price:
                sign = 1
            elif price < last_price:
                sign = -1
            else:
                sign = last_sign  # carry forward, do not zero out
            last_price = price
            if sign != 0:
                last_sign = sign
            if "I" in (tr.get("c") or []) or size < 100:
                odd_n += 1
                odd_sh += size
                if sign > 0:
                    buy += size
                elif sign < 0:
                    sell += size
        token = body.get("next_page_token")
        if not token:
            break

    signed = buy + sell
    return {
        "trades": n,
        "odd_trades": odd_n,
        "odd_shares": odd_sh,
        "buy": buy,
        "sell": sell,
        "signed_share": round(signed / odd_sh, 4) if odd_sh else None,
        "imb": round((buy - sell) / signed, 4) if signed else None,
    }


def one(symbol: str, day: str) -> dict:
    rec = {"symbol": symbol, "day": day}
    try:
        rec["close"] = scan(symbol, day, "19:30:00Z", "20:00:00Z")
        rec["pre"] = scan(symbol, day, "11:00:00Z", "13:28:00Z")
    except Exception as e:  # noqa: BLE001
        rec["error"] = str(e)[:200]
    return rec


def main() -> None:
    universe = json.loads((ROOT / "data" / "orderflow" / "universe.json").read_text())
    days = json.loads((ROOT / "data" / "orderflow" / "days.json").read_text())

    OUT.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                if "error" not in r:
                    done.add((r["symbol"], r["day"]))
            except Exception:  # noqa: BLE001
                pass
    print(f"resume: {len(done)} stock-days already done", flush=True)

    todo = [(s, d) for s in universe for d in days if (s, d) not in done]
    print(f"todo: {len(todo)} stock-days, {len(universe)} names x {len(days)} days",
          flush=True)
    if not todo:
        return

    t0 = time.time()
    written = 0
    with OUT.open("a", encoding="utf-8") as fh, ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(one, s, d): (s, d) for s, d in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            rec = fut.result()
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            written += 1
            if i % 50 == 0 or i == len(todo):
                el = time.time() - t0
                rate = i / el * 60
                eta = (len(todo) - i) / max(rate, 1e-9)
                print(f"{i}/{len(todo)}  {rate:.0f}/min  eta {eta:.0f}min",
                      flush=True)
    print(f"done {written} in {(time.time()-t0)/60:.1f}min", flush=True)


if __name__ == "__main__":
    main()
