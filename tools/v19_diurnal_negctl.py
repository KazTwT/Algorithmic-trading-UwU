"""Deterministic negative-control runner for V19 DIURNAL.

This does NOT promote a candidate. It runs the frozen DIURNAL signal on the
mandated 69-stock snapshot (survivorship-biased, non-promotable) plus SPY and
prints the 23/5 arms, so the intraday lane's kill is reproducible.

Reproduce the kill::

    python tools/v19_diurnal_negctl.py --stocks /tmp/v19_stocks \
        --spy /tmp/v19_extra/SPY.csv --start 2010-01-04 --end 2026-12-02 \
        --cost-mult 2.0 --json

Probe the free IEX tape for the auction-basis experiment's data blocker::

    python tools/v19_diurnal_negctl.py --iex-probe

The auction-basis signal needs a 04:00-09:29 ET premarket VWAP and a premarket
participation ratio. The free Alpaca IEX feed has no premarket bars and starts
only around 2020-08, so the 2019-01-01 window is unobservable. This runner
reports that blocker rather than fabricating a daily-bar substitute.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402
import trading.services.strategy_v19_diurnal as diurnal  # noqa: E402

DATA_HOST = "https://data.alpaca.markets"
PROBE_SYMBOL = "AAPL"
PROBE_SESSIONS = (
    ("2019-06-03", "2019-06-03"),
    ("2020-07-01", "2020-07-01"),
    ("2020-08-03", "2020-08-03"),
    ("2024-01-02", "2024-01-02"),
)
PREMARKET_PROBE = ("2025-06-02", "2025-06-02")


def _load_dir(data_dir: Path, tickers, start, end, min_bars=60):
    bars = {}
    for t in tickers:
        path = data_dir / f"{t}.csv"
        if not path.exists():
            continue
        series = [b for b in load_yahoo_csv(path)
                  if start <= b.date <= end and b.close > 0 and 0.1 < b.open < 100_000]
        if len(series) >= min_bars:
            bars[t] = series
    return bars


def _iex_bars(symbol, start_utc, end_utc, limit=3):
    key = os.environ.get("ALPACA_API_KEY", "")
    secret = os.environ.get("ALPACA_SECRET_KEY", "")
    if not key or not secret:
        raise SystemExit("DATA BLOCKER: ALPACA_API_KEY / ALPACA_SECRET_KEY unset")
    url = (f"{DATA_HOST}/v2/stocks/{symbol}/bars?timeframe=1Min&limit={limit}"
           f"&feed=iex&adjustment=all&start={start_utc}&end={end_utc}")
    req = urllib.request.Request(url, headers={
        "APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret,
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp).get("bars") or []


def probe_iex():
    print(f"IEX probe {PROBE_SYMBOL} feed=iex host={DATA_HOST}")
    for session, _ in PROBE_SESSIONS:
        bars = _iex_bars(PROBE_SYMBOL, f"{session}T14:30:00Z", f"{session}T21:00:00Z", 1)
        print(f"  regular session {session}: {len(bars)} bar(s)"
              + (f" first={bars[0]['t']}" if bars else ""))
    day, _ = PREMARKET_PROBE
    pre = _iex_bars(PROBE_SYMBOL, f"{day}T08:00:00Z", f"{day}T13:29:00Z", 3)
    early = _iex_bars(PROBE_SYMBOL, f"{day}T13:30:00Z", f"{day}T13:35:00Z", 1)
    print(f"  premarket 04:00-09:29 ET {day}: {len(pre)} bar(s)")
    print(f"  first cash-session bar {day}: "
          + (early[0]["t"] if early else "none"))
    if not pre:
        raise SystemExit(
            "DATA BLOCKER: no 04:00-09:29 ET IEX premarket bars on the free "
            "Alpaca feed; premarket VWAP and participation are unobservable. "
            "The opening-cross-vs-premarket-VWAP basis cannot be computed.")


def _run_arms(args):
    stocks = Path(args.stocks)
    tickers = sorted(p.stem for p in stocks.glob("*.csv"))
    if not tickers:
        raise SystemExit(f"DATA BLOCKER: no CSVs in {stocks}")
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    bars = _load_dir(stocks, tickers, start, end)
    spy_path = Path(args.spy)
    if not spy_path.exists():
        raise SystemExit(f"DATA BLOCKER: SPY csv missing at {spy_path}")
    spy = [b for b in load_yahoo_csv(spy_path)
           if start <= b.date <= end and b.close > 0]
    if len(spy) < 60:
        raise SystemExit(f"DATA BLOCKER: {spy_path} only {len(spy)} bars")
    bars["SPY"] = spy
    common = sorted(set.intersection(*[set(b.date for b in v) for v in bars.values()]))
    effective = (common[0], common[-1], len(common)) if common else (start, end, 0)
    print(f"universe {len(bars)-1} stocks + SPY (survivorship-biased, "
          f"non-promotable)  requested {start}..{end}  "
          f"effective {effective[0]}..{effective[1]} ({effective[2]} sessions, "
          f"common intersection)  cost x{args.cost_mult}  "
          f"capital ${args.capital:,.0f}")

    original = diurnal.EQUITY_TICKERS
    diurnal.EQUITY_TICKERS = tuple(sorted(bars))
    out = {}
    try:
        for arm in ("intraday", "flatten_at_open", "session"):
            cfg = diurnal.DiurnalConfig(cost_mult=args.cost_mult)
            r = diurnal.run_diurnal(bars, cfg, arm=arm, start=start,
                                    end=end, capital=args.capital)
            out[arm] = {
                "cagr": r["cagr"], "max_drawdown": r["max_drawdown"],
                "worst_day": r["worst_day"],
                "worst_month": r["worst_month_true"],
                "cost_total": r["cost_total"],
                "overnight_pnl": r["overnight_pnl"],
                "intraday_pnl": r["intraday_pnl"],
                "n_entries": r["n_entries"],
            }
            print(f"{arm:16s} CAGR {r['cagr']*100:7.2f}%  DD {r['max_drawdown']*100:7.2f}%  "
                  f"WDay {r['worst_day']*100:6.2f}%  WMon {r['worst_month_true']*100:7.2f}%  "
                  f"overnight ${r['overnight_pnl']:,.0f}  intraday ${r['intraday_pnl']:,.0f}  "
                  f"cost ${r['cost_total']:,.0f}")
    finally:
        diurnal.EQUITY_TICKERS = original
    if args.json:
        print(json.dumps({"strategy": "DIURNAL-negative-control", "effective_window": [str(effective[0]), str(effective[1])], "arms": out}, indent=2))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stocks", default="/tmp/v19_stocks")
    ap.add_argument("--spy", default="/tmp/v19_extra/SPY.csv")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=250_000.0)
    ap.add_argument("--cost-mult", type=float, default=2.0)
    ap.add_argument("--iex-probe", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.iex_probe:
        probe_iex()
    else:
        _run_arms(args)


if __name__ == "__main__":
    main()
