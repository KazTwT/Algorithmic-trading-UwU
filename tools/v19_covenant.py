"""Deterministic runner for V19 COVENANT (as-filed buyback + LT deferral).

The tax-lane decisive test: identical as-filed buyback signal, long-hold arm A
vs forced-fast-turnover arm B, harvest-on vs harvest-off, on the same window,
costs and next-open fills.

Reproduce (free data only)::

    python tools/v19_covenant.py --data /tmp/v19_sp1500 \
        --fundamentals data/sec_fundamentals/panel.csv.gz \
        --tickers data/sec_fundamentals/company_tickers.json \
        --start 2012-01-03 --end 2024-12-31 --split-year 2022 \
        --cost-bps 40 --overnight-bps 25 --json-out /tmp/covenant.json

Stock snapshots are survivorship-biased and non-promotable; the SEC panel is
point-in-time as-filed and ends 2024-12-31.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402
from trading.services.strategy_v19_covenant import (  # noqa: E402
    CovenantBook,
    CovenantConfig,
    Fundamentals,
)
from trading.services.strategy_v19_sequester import Panel, stats  # noqa: E402


def _load_prices(data_dir: Path, start: date, end: date) -> dict:
    bars = {}
    for path in sorted(data_dir.glob("*.csv")):
        ticker = path.stem
        if ticker.startswith("^") or ticker.lower() in ("sectors",):
            continue
        try:
            seq = load_yahoo_csv(path)
        except Exception:
            continue
        seq = [b for b in seq if start <= b.date <= end]
        if len(seq) < 260:
            continue
        bars[ticker] = seq
    return bars


def _load_ciks(path: Path, tickers) -> dict:
    if not path.is_file():
        return {}
    payload = json.load(open(path))
    rows = payload.values() if isinstance(payload, dict) else payload
    want = set(tickers)
    out = {}
    for row in rows:
        tk = str(row.get("ticker", "")).upper()
        if tk in want:
            out[tk] = int(row["cik_str"])
    return out


def _first_on_or_after(days, target):
    for d in days:
        if d >= target:
            return d
    return None


def _signal_days(panel: Panel, start, end):
    days = panel.dates_in(start, end)
    quarterly = []
    monthly = []
    for year in range(start.year, end.year + 1):
        for month in (1, 4, 7, 10):
            d = _first_on_or_after(days, date(year, month, 2))
            if d is not None:
                quarterly.append(d)
        for month in range(2, 13):
            d = _first_on_or_after(days, date(year, month, 1))
            if d is not None:
                monthly.append(d)
    first = days[0]
    quarterly = sorted(set(quarterly) | {first})
    monthly = sorted(set(monthly) - set(quarterly))
    return quarterly, monthly


def _run(panel, fund, cik_of, cfg, start, end, signals, harvests):
    book = CovenantBook(panel, fund, cik_of, cfg)
    res = book.run(start, end, signals, harvests)
    st = stats(res["equity"], res["dates"])
    years = st.get("years", 1.0)
    res["stats"] = st
    res["after_tax_cagr"] = (res["after_tax_final"]) ** (1.0 / years) - 1.0 if years > 0 else 0.0
    res["n_trades"] = len(res["trades"])
    return res


def _buy_hold(panel, start, end, cfg):
    names = sorted(panel.raw)
    days = panel.dates_in(start, end)
    d0, d1 = days[0], days[-1]
    p0 = {t: panel.open_on(t, d0) or panel.last_close(t, d0) for t in names}
    eq = []
    for d in days:
        val = n = 0
        for t in names:
            a, b = p0.get(t), panel.last_close(t, d)
            if a and b:
                val += b / a
                n += 1
        eq.append(val / n if n else 1.0)
    st = stats(eq, days)
    fee = (cfg.cost_bps + cfg.overnight_surcharge_bps) / 1e4
    pre = eq[-1] * (1.0 - fee)
    after = pre - max(0.0, pre - 1.0) * cfg.lt_rate
    years = st.get("years", 1.0)
    st["after_tax_cagr"] = after ** (1.0 / years) - 1.0
    return st


def _fmt(label, res):
    st = res["stats"]
    return (
        f"{label:22s} preCAGR {st['cagr']*100:7.2f}%  "
        f"postCAGR {res['after_tax_cagr']*100:7.2f}%  "
        f"DD {st['max_drawdown']*100:7.2f}%  "
        f"wday {st['worst_day']*100:6.2f}%  wmonth {st['worst_month']*100:7.2f}%  "
        f"taxPaid {res['tax_paid']*100:6.2f}%  trades {res['n_trades']:5d}  "
        f"harvNot {res.get('harvest_notional',0)*100:6.1f}%  "
        f"ovn {res.get('overnight_pnl',0)*100:+6.1f}%"
    )


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/tmp/v19_sp1500")
    ap.add_argument("--fundamentals", default="data/sec_fundamentals/panel.csv.gz")
    ap.add_argument("--tickers", default="data/sec_fundamentals/company_tickers.json")
    ap.add_argument("--start", default="2012-01-03")
    ap.add_argument("--end", default="2024-12-31")
    ap.add_argument("--cost-bps", type=float, default=40.0)
    ap.add_argument("--overnight-bps", type=float, default=25.0)
    ap.add_argument("--top-n", type=int, default=5)
    ap.add_argument("--rank-mode", choices=("bby", "ncs"), default="bby")
    ap.add_argument("--split-year", type=int, default=0)
    ap.add_argument("--json-out", default="")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    raw = _load_prices(Path(args.data), start - timedelta(days=460), end)
    if not raw:
        raise SystemExit(f"DATA BLOCKER: no usable CSVs under {args.data}")
    panel = Panel(raw)
    cik_of = _load_ciks(Path(args.tickers), raw.keys())
    if not cik_of:
        raise SystemExit("DATA BLOCKER: no ticker->CIK map; cannot join as-filed panel")
    fund = Fundamentals(args.fundamentals, cik_of.values())
    print(f"universe {len(raw)} names, {len(cik_of)} CIK-mapped; "
          f"panel tags present { {k:v for k,v in fund.present.items()} }")

    signals, harvests = _signal_days(panel, start, end)
    base = CovenantConfig(top_n=args.top_n, cost_bps=args.cost_bps,
                          overnight_surcharge_bps=args.overnight_bps,
                          rank_mode=args.rank_mode)
    arms = {
        "A_long_hold_harvest": base,
        "B_fast_harvest": CovenantConfig(top_n=args.top_n, cost_bps=args.cost_bps,
                                          overnight_surcharge_bps=args.overnight_bps,
                                          use_min_hold=False, rank_mode=args.rank_mode),
        "A_long_hold_noharv": CovenantConfig(top_n=args.top_n, cost_bps=args.cost_bps,
                                             overnight_surcharge_bps=args.overnight_bps,
                                             use_harvest=False, rank_mode=args.rank_mode),
        "B_fast_noharv": CovenantConfig(top_n=args.top_n, cost_bps=args.cost_bps,
                                        overnight_surcharge_bps=args.overnight_bps,
                                        use_min_hold=False, use_harvest=False,
                                        rank_mode=args.rank_mode),
    }
    out = {}
    print(f"signals {len(signals)}  harvests {len(harvests)}  {start}..{end}")
    for label, cfg in arms.items():
        res = _run(panel, fund, cik_of, cfg, start, end, signals, harvests)
        out[label] = res
        print(_fmt(label, res))
    bh = _buy_hold(panel, start, end, base)
    print(f"{'BH_equal_weight':22s} postCAGR {bh['after_tax_cagr']*100:7.2f}%  "
          f"DD {bh['max_drawdown']*100:7.2f}%")
    out["buy_hold"] = bh

    if args.split_year:
        sy = date(args.split_year, 1, 1)
        print(f"\n--- dev/holdout split at {sy} ---")
        for seg, (s, e) in (("dev", (start, sy)), ("holdout", (sy, end))):
            sig, har = _signal_days(panel, s, e)
            for label in ("A_long_hold_harvest", "B_fast_harvest",
                          "A_long_hold_noharv"):
                r = _run(panel, fund, cik_of, arms[label], s, e, sig, har)
                b = _buy_hold(panel, s, e, arms[label])
                print(f"{seg:7s} {label:22s} post {r['after_tax_cagr']*100:7.2f}%  "
                      f"DD {r['stats']['max_drawdown']*100:7.2f}%  "
                      f"BH {b['after_tax_cagr']*100:7.2f}%  "
                      f"edge {(r['after_tax_cagr']-b['after_tax_cagr'])*100:+6.2f}pp")
                out[f"{seg}_{label}"] = {
                    "after_tax_cagr": r["after_tax_cagr"],
                    "max_drawdown": r["stats"]["max_drawdown"],
                    "pre_cagr": r["stats"]["cagr"],
                    "buy_hold_post": b["after_tax_cagr"],
                }

    if args.json_out:
        slim = {}
        for k, r in out.items():
            if k == "buy_hold" or "after_tax_cagr" in r and "stats" not in r:
                slim[k] = r
                continue
            slim[k] = {
                "pre_cagr": r["stats"]["cagr"],
                "after_tax_cagr": r["after_tax_cagr"],
                "max_drawdown": r["stats"]["max_drawdown"],
                "worst_day": r["stats"]["worst_day"],
                "worst_month": r["stats"]["worst_month"],
                "tax_paid": r["tax_paid"],
                "realized_st": r["realized_st"],
                "realized_lt": r["realized_lt"],
                "n_trades": r["n_trades"],
                "harvest_notional": r.get("harvest_notional", 0.0),
                "overnight_pnl": r.get("overnight_pnl", 0.0),
                "intraday_pnl": r.get("intraday_pnl", 0.0),
            }
        Path(args.json_out).write_text(json.dumps(slim, indent=2, default=str))
        print(f"wrote {args.json_out}")


if __name__ == "__main__":
    main()
