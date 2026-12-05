#!/usr/bin/env python3
"""V11 paper-trade cycle.

Decides on the last completed session's close, then rebalances an Alpaca *paper*
account toward the V11 target book. Cash-only, no margin, hard paper guard.

Run: python tools/v11_paper.py --dry-run
     python tools/v11_paper.py --cap 50000
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trading.services.strategy_v11 import (  # noqa: E402
    V11Candidate,
    V11Frame,
    V11State,
    generate_v11_decision,
)
from trading.services.historical_simulator import (  # noqa: E402
    V11_REAL_SECTORS,
    V11_REAL_TICKERS,
)

TRADE_API = (os.environ.get("ALPACA_BASE_URL") or "https://paper-api.alpaca.markets").rstrip("/")
KEY = os.environ.get("ALPACA_API_KEY", "").strip()
SECRET = os.environ.get("ALPACA_SECRET_KEY", "").strip()
DATA_API = "https://data.alpaca.markets"

HISTORY_DAYS = 500
MIN_DELTA = 250.0
CASH_BUFFER = 0.05


def die(msg: str) -> None:
    print(f"ABORT: {msg}", file=sys.stderr)
    raise SystemExit(2)


def guard() -> None:
    if not KEY or not SECRET:
        die("ALPACA_API_KEY / ALPACA_SECRET_KEY not set")
    if "paper" not in TRADE_API:
        die(f"refusing non-paper endpoint: {TRADE_API}")
    if not KEY.startswith("PK"):
        die("refusing non-paper key (paper keys start with PK)")


def http(method: str, url: str, body: dict | None = None, timeout: int = 30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("APCA-API-KEY-ID", KEY)
    req.add_header("APCA-API-SECRET-KEY", SECRET)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            if exc.code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            die(f"{method} {url} -> {exc.code}: {detail}")
        except urllib.error.URLError as exc:
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            die(f"{method} {url} -> {exc.reason}")
    return {}


def fetch_bars(symbols: list[str]) -> dict[str, list[dict]]:
    start = (date.today() - timedelta(days=HISTORY_DAYS * 2)).isoformat()
    out: dict[str, list[dict]] = {}
    page = None
    for _ in range(10):
        q = {
            "symbols": ",".join(symbols),
            "timeframe": "1Day",
            "start": start,
            "limit": "10000",
            "adjustment": "all",
            "feed": "iex",
        }
        if page:
            q["page_token"] = page
        payload = http("GET", f"{DATA_API}/v2/stocks/bars?{urllib.parse.urlencode(q)}")
        for sym, rows in (payload.get("bars") or {}).items():
            out.setdefault(sym, []).extend(rows)
        page = payload.get("next_page_token")
        if not page:
            break
    return out


def closes(bars: list[dict]) -> list[float]:
    return [float(b["c"]) for b in bars]


def sma(values: list[float], n: int) -> float:
    if len(values) < n:
        return 0.0
    return sum(values[-n:]) / n


def ret(values: list[float], n: int) -> float:
    if len(values) <= n or values[-1 - n] <= 0:
        return 0.0
    return values[-1] / values[-1 - n] - 1.0


def ann_vol(values: list[float], n: int) -> float:
    if len(values) <= n:
        return 0.0
    window = values[-(n + 1):]
    rets = [math.log(window[i] / window[i - 1]) for i in range(1, len(window)) if window[i - 1] > 0]
    if len(rets) < 2:
        return 0.0
    return statistics.pstdev(rets) * math.sqrt(252)


def atr_pct(bars: list[dict], n: int = 14) -> float:
    if not bars:
        return 0.0
    window = bars[-n:]
    last = closes(window)[-1]
    if last <= 0:
        return 0.0
    spans = [(float(b["h"]) - float(b["l"])) / last for b in window if float(b.get("c", 0)) > 0]
    return sum(spans) / len(spans) if spans else 0.0


def build_frame(bars: dict[str, list[dict]], equity: float) -> V11Frame:
    spy = bars.get("SPY") or []
    spy_close = closes(spy)
    candidates = []
    for ticker in V11_REAL_TICKERS:
        rows = bars.get(ticker) or []
        if len(rows) < 210:
            continue
        c = closes(rows)
        if c[-1] < 1.0:
            continue
        dv = [
            float(r["c"]) * float(r.get("v", 0))
            for r in rows[-20:]
        ]
        candidates.append(
            V11Candidate(
                ticker=ticker,
                sector=V11_REAL_SECTORS.get(ticker, "Other"),
                close=c[-1],
                sma200=sma(c, 200),
                sma50=sma(c, 50),
                ret_21=ret(c, 21),
                ret_63=ret(c, 63),
                ret_126=ret(c, 126),
                ret_252=ret(c, 252),
                vol_63=ann_vol(c, 63) or 0.20,
                atr_pct=atr_pct(rows),
                dollar_volume=(sum(dv) / len(dv)) if dv else 0.0,
            )
        )
    if not candidates:
        die("no eligible candidates built from market data")
    if len(candidates) < 12:
        die(f"only {len(candidates)} eligible names; refusing to trade a degraded universe")
    return V11Frame(
        as_of=date.today().isoformat(),
        market_close=spy_close[-1] if spy_close else 0.0,
        market_sma200=sma(spy_close, 200),
        market_vol20=ann_vol(spy_close, 20),
        candidates=tuple(candidates),
        equity=equity,
    )


def positions_map() -> dict[str, dict]:
    rows = http("GET", f"{TRADE_API}/v2/positions")
    return {p["symbol"]: p for p in rows if float(p.get("qty", 0)) != 0}


def todays_order_ids() -> set[str]:
    today = datetime.now(timezone.utc).date().isoformat()
    ids: set[str] = set()
    for status in ("open", "closed"):
        q = {"status": status, "limit": "500"}
        if status == "closed":
            q["after"] = f"{today}T00:00:00Z"
        rows = http("GET", f"{TRADE_API}/v2/orders?{urllib.parse.urlencode(q)}")
        for row in rows or []:
            cid = row.get("client_order_id") or ""
            if cid.startswith("v11-"):
                ids.add(cid)
    return ids


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--cap", type=float, default=0.0, help="cap gross notional (0 = full equity)")
    ap.add_argument("--max-gross", type=float, default=1.0)
    args = ap.parse_args()

    guard()
    account = http("GET", f"{TRADE_API}/v2/account")
    equity = float(account["equity"])
    last_equity = float(account.get("last_equity") or equity)
    if last_equity > 0 and equity < last_equity * 0.95:
        die(
            f"daily loss guard: equity {equity:.2f} is below 95% of prior close "
            f"{last_equity:.2f}; no new orders today"
        )
    cash = float(account["cash"])
    capital = min(equity, args.cap) if args.cap > 0 else equity
    gross_cap = capital * args.max_gross

    bars = fetch_bars(list(V11_REAL_TICKERS))
    frame = build_frame(bars, capital)
    decision = generate_v11_decision(
        frame,
        V11State(),
        {
            "cash_only": True,
            "max_gross": 1.0,
            "margin_limit": 0.0,
            "rebalance_sessions": 1,
            "min_dollar_volume": 100_000.0,
        },
    )

    weights = {t.ticker: float(t.weight) for t in decision.targets}
    total = sum(weights.values())
    if total > args.max_gross and total > 0:
        weights = {k: v * args.max_gross / total for k, v in weights.items()}
        total = args.max_gross

    held = positions_map()
    current = {s: float(p.get("market_value", 0)) for s, p in held.items()}
    prices = {s: float(p.get("current_price") or 0) for s, p in held.items()}

    targets = {t: w * capital for t, w in weights.items()}

    print(f"as_of={frame.as_of} regime={decision.regime} equity={equity:.2f} capital={capital:.2f}")
    print(f"gross_target={total:.2%} brake={decision.brake_multiplier} targets={len(targets)}")
    for t in sorted(targets, key=lambda k: -targets[k]):
        print(f"  {t:5s} {weights[t]:7.2%}  target ${targets[t]:10,.0f}  now ${current.get(t, 0):10,.0f}")

    sell, buy = [], []
    for sym in set(list(current) + list(targets)):
        delta = targets.get(sym, 0.0) - current.get(sym, 0.0)
        if sym in held and targets.get(sym, 0.0) <= 0.01 * capital:
            sell.append((sym, "exit", 0.0))
        elif delta <= -max(MIN_DELTA, 0.01 * capital) and sym in held:
            sell.append((sym, "trim", abs(delta)))
        elif delta >= max(MIN_DELTA, 0.01 * capital):
            buy.append((sym, delta))

    orders: list[dict] = []
    seen = todays_order_ids()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")

    for sym, kind, amount in sell:
        if sym not in held:
            continue
        qty = float(held[sym].get("qty", 0))
        if kind == "trim" and prices.get(sym):
            qty = min(qty, max(1.0, math.floor(amount / prices[sym])))
        if qty <= 0:
            continue
        cid = f"v11-{stamp}-{sym}-sell"
        if cid in seen:
            print(f"skip {sym}: already ordered today")
            continue
        orders.append({"symbol": sym, "qty": str(int(qty)) if qty >= 1 else f"{qty:.6f}",
                       "side": "sell", "type": "market", "time_in_force": "day",
                       "client_order_id": cid})

    budget = max(0.0, cash * (1.0 - CASH_BUFFER) + sum(
        float(held[s].get("market_value", 0)) for s, _, _ in sell if s in held
    ))
    room = min(budget, max(0.0, gross_cap - (sum(current.values()) - sum(
        float(held[s].get("market_value", 0)) for s, _, _ in sell if s in held
    ))))
    wanted = sum(a for _, a in buy)
    scale = min(1.0, room / wanted) if wanted > 0 else 0.0

    for sym, amount in buy:
        notional = round(amount * scale, 2)
        if notional < MIN_DELTA:
            continue
        cid = f"v11-{stamp}-{sym}-buy"
        if cid in seen:
            print(f"skip {sym}: already ordered today")
            continue
        orders.append({"symbol": sym, "notional": f"{notional:.2f}", "side": "buy",
                       "type": "market", "time_in_force": "day", "client_order_id": cid})

    print(f"orders: {len(orders)} (scale={scale:.2f}, cash={cash:.2f}, room={room:.2f})")
    results = []
    for order in orders:
        if args.dry_run:
            print(f"  DRY {order['side']:4s} {order['symbol']:5s} {order.get('qty') or order.get('notional')}")
            results.append({**order, "status": "dry_run"})
            continue
        placed = http("POST", f"{TRADE_API}/v2/orders", order)
        print(f"  {placed.get('status','?'):9s} {order['side']:4s} {order['symbol']:5s} "
              f"{order.get('qty') or order.get('notional')} id={placed.get('id','')[:8]}")
        results.append({k: placed.get(k) for k in ("id", "symbol", "side", "qty", "notional", "status")})
        time.sleep(0.3)

    report = {
        "as_of": frame.as_of,
        "regime": decision.regime,
        "equity": equity,
        "capital": capital,
        "gross_target": total,
        "targets": weights,
        "orders": results,
        "dry_run": args.dry_run,
    }
    Path("tools/loop/v11-paper-last.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
