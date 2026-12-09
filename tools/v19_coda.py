"""Deterministic runner for the V19 CODA ETF-constituent basis engine.

Reproduce::

    python tools/v19_coda.py --data data/yahoo \
        --stocks-data data/yahoo_stocks --start 2010-01-04 \
        --end 2026-12-02 --capital 250000

The stock snapshot is current survivors only: every result is
survivorship-biased and non-promotable.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402
from trading.services.strategy_v19_coda import (  # noqa: E402
    SECTOR_STOCKS,
    BarSet,
    CodaConfig,
    run_coda,
)


def _barset_single(ticker: str, bars) -> BarSet:
    dates = [b.date for b in bars]
    return BarSet(
        dates,
        {ticker: [float(b.open) for b in bars]},
        {ticker: [float(b.high) for b in bars]},
        {ticker: [float(b.low) for b in bars]},
        {ticker: [float(b.close) for b in bars]},
        {ticker: [float(b.volume) for b in bars]},
        {d: i for i, d in enumerate(dates)},
    )


def _load(data_dir: str, stocks_dir: str, start: date, end: date):
    sectors = list(SECTOR_STOCKS)
    raw = {}
    for t in sectors:
        p = Path(data_dir) / f"{t}.csv"
        if not p.exists():
            raise SystemExit(f"DATA BLOCKER: missing {p}")
        raw[t] = [b for b in load_yahoo_csv(p) if start <= b.date <= end]
        if len(raw[t]) < 100:
            raise SystemExit(f"DATA BLOCKER: {t} only {len(raw[t])} bars")
    common = sorted(set.intersection(*[set(b.date for b in raw[t]) for t in sectors]))
    idx = {t: {b.date: b for b in raw[t]} for t in sectors}
    etf = BarSet(
        common,
        {t: [float(idx[t][d].open) for d in common] for t in sectors},
        {t: [float(idx[t][d].high) for d in common] for t in sectors},
        {t: [float(idx[t][d].low) for d in common] for t in sectors},
        {t: [float(idx[t][d].close) for d in common] for t in sectors},
        {t: [float(idx[t][d].volume) for d in common] for t in sectors},
        {d: i for i, d in enumerate(common)},
    )
    stocks = {}
    for syms in SECTOR_STOCKS.values():
        for sym in syms:
            if sym in stocks:
                continue
            p = Path(stocks_dir) / f"{sym}.csv"
            if not p.exists():
                continue
            bars = [b for b in load_yahoo_csv(p) if start <= b.date <= end]
            if len(bars) >= 80:
                stocks[sym] = _barset_single(sym, bars)
    if not stocks:
        raise SystemExit(f"DATA BLOCKER: no stock CSVs under {stocks_dir}")
    return etf, stocks


def _fmt(r, capital):
    return (
        f"{r['cagr']*100:7.2f}% {r['max_drawdown']*100:8.2f}% "
        f"{r['worst_day']*100:7.2f}% {r['worst_month']*100:8.2f}% "
        f"{r['sharpe']:6.2f} {r['calmar']:6.2f} {r['recovery_months']:6.1f} "
        f"{r['trades']:5d} ovn>{r['overnight_pnl']/capital*100:+6.2f}% "
        f"intra>{r['intraday_pnl']/capital*100:+6.2f}% cost>${r['cost_total']:,.0f}"
    )


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--stocks-data", default="data/yahoo_stocks")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=250000.0)
    ap.add_argument("--arms", default="intraday,session,overnight")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--blotter", default=None)
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    etf, stocks = _load(args.data, args.stocks_data, start, end)
    cfg = CodaConfig()

    print(f"# V19 CODA  data={args.data} stocks={args.stocks_data}  {start}..{end}  cap=${args.capital:,.0f}")
    print(f"# {len(SECTOR_STOCKS)} sector ETFs, {len(stocks)} constituent series; "
          f"stock snapshot = current survivors (survivorship-biased)")
    print(f"# close signal -> next open fill; 2x(half-spread+impact); "
          f"+{cfg.overnight_extra_bps:.0f}bps overnight; no financing (gross<=1)\n")
    hdr = (f"{'arm':<14}{'CAGR':>9}{'MaxDD':>10}{'WorstD':>9}{'WorstM':>10}"
           f"{'Sharpe':>7}{'Calmar':>7}{'RecMo':>7}{'nTrad':>6} {'overnight':>12} {'intraday':>12} {'cost':>12}")
    print(hdr)
    print("-" * len(hdr))

    results = {}
    for arm in [a.strip() for a in args.arms.split(",") if a.strip()]:
        r = run_coda(etf, stocks, SECTOR_STOCKS, arm, cfg, args.capital, start, end)
        results[arm] = {k: v for k, v in r.items() if k not in ("equity_curve", "trade_log")}
        print(f"{arm:<14}{_fmt(r, args.capital)}")
        if args.blotter and arm == "intraday":
            with open(args.blotter, "w", encoding="utf-8") as fh:
                fh.write("ticker,entry_date,exit_date,entry_price,exit_price,ret,reason,pnl\n")
                for t in r["trade_log"]:
                    fh.write(f"{t.ticker},{t.entry_date},{t.exit_date},{t.entry_price:.4f},"
                             f"{t.exit_price:.4f},{t.ret:.6f},{t.reason},{t.pnl:.2f}\n")

    if args.ablation:
        print("\n# Ablations on intraday (each component must add return or DD protection)")
        base = run_coda(etf, stocks, SECTOR_STOCKS, "intraday", cfg, args.capital, start, end)
        variants = {
            "no_dispersion_gate": {"use_dispersion_gate": False},
            "etf_gap_only": {"use_basis": False},
            "no_stop": {"use_stop": False},
            "sign_flip": {"sign_flip": True},
            "z_0.5": {"z_enter": 0.5},
            "z_1.5": {"z_enter": 1.5},
        }
        for name, override in variants.items():
            c2 = replace(cfg, **override)
            r = run_coda(etf, stocks, SECTOR_STOCKS, "intraday", c2, args.capital, start, end)
            dc = (r["cagr"] - base["cagr"]) * 100
            dd = (r["max_drawdown"] - base["max_drawdown"]) * 100
            print(f"{name:<22}{_fmt(r, args.capital)}  dCAGR={dc:+.2f}pp dMaxDD={dd:+.2f}pp")
            results[name] = {k: v for k, v in r.items() if k not in ("equity_curve", "trade_log")}

    print("\nJSON:")
    print(json.dumps(results, default=str, indent=2))


if __name__ == "__main__":
    main()
