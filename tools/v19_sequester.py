"""Deterministic runner for V19 SEQUESTER (tax-lot deferral book).

Reproduce on the survivorship-biased 69-name snapshot::

    # data lives on loop/v11-stocks:
    #   git archive origin/loop/v11-stocks data/yahoo_stocks | tar -x
    python tools/v19_sequester.py --data /tmp/v19_stocks \
        --start 2016-01-04 --end 2026-12-07 --capital 100000

Survivorship-biased snapshot -> diagnostic only, never promotion evidence.
No downloads, no broker, no live code.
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
from trading.services.strategy_v19_sequester import (  # noqa: E402
    Panel,
    SequesterBook,
    SequesterConfig,
    rank_targets,
    stats,
)


def _load(data_dir: Path, start: date, end: date) -> dict:
    bars = {}
    for path in sorted(data_dir.glob("*.csv")):
        ticker = path.stem
        if ticker.startswith("^") or ticker.lower() == "sectors":
            continue
        try:
            seq = load_yahoo_csv(path)
        except Exception:
            continue
        seq = [b for b in seq if start <= b.date <= end]
        if len(seq) < 260:
            continue
        bars[ticker] = seq
    if not bars:
        raise SystemExit(f"DATA BLOCKER: no usable CSVs under {data_dir}")
    return bars


def _first_on_or_after(dates, target):
    for d in dates:
        if d >= target:
            return d
    return None


def _signal_days(panel: Panel, start: date, end: date, harvest_cadence: str = "monthly"):
    """Annual reselection (Jan) plus a harvest cadence.

    ``quarterly`` is the original lineage baseline; ``monthly`` is the one
    change kept in this cycle (more opportunities to bank the harvest option).
    """
    annual = []
    harvest = []
    if harvest_cadence == "quarterly":
        for year in range(start.year, end.year + 1):
            for month, bucket in ((1, annual), (4, harvest), (7, harvest), (10, harvest)):
                d = _first_on_or_after(panel.dates_in(start, end), date(year, month, 2))
                if d is not None:
                    bucket.append(d)
    elif harvest_cadence == "monthly":
        for year in range(start.year, end.year + 1):
            d = _first_on_or_after(panel.dates_in(start, end), date(year, 1, 2))
            if d is not None:
                annual.append(d)
            for month in range(2, 13):
                d = _first_on_or_after(panel.dates_in(start, end), date(year, month, 1))
                if d is not None:
                    harvest.append(d)
    else:
        raise SystemExit(f"unknown harvest cadence {harvest_cadence}")
    annual = sorted(set(annual))
    first = panel.dates_in(start, end)[0]
    if first not in annual:
        annual.insert(0, first)
    harvest = sorted(set(harvest) - set(annual))
    return annual, harvest


def _run_arm(panel: Panel, cfg: SequesterConfig, start, end, signals, harvests):
    book = SequesterBook(panel, cfg)
    res = book.run(start, end, signals, harvests)
    st = stats(res["equity"], res["dates"])
    years = st.get("years", 1.0)
    res["stats"] = st
    res["after_tax_cagr"] = (
        (res["after_tax_final"]) ** (1.0 / years) - 1.0 if years > 0 else 0.0
    )
    res["n_trades"] = len(res["trades"])
    res["turnover_proxy"] = res["n_trades"]
    return res


def _buy_hold(panel: Panel, start, end, cfg: SequesterConfig):
    names = sorted(panel.raw)
    d0 = panel.dates_in(start, end)[0]
    d1 = panel.dates_in(start, end)[-1]
    p0 = {t: panel.open_on(t, d0) or panel.last_close(t, d0) for t in names}
    p1 = {t: panel.last_close(t, d1) for t in names}
    eq = []
    for d in panel.dates_in(start, end):
        val = 0.0
        n = 0
        for t in names:
            a, b = p0.get(t), panel.last_close(t, d)
            if a and b:
                val += b / a
                n += 1
        eq.append(val / n if n else 1.0)
    dts = panel.dates_in(start, end)
    st = stats(eq, dts)
    fee = cfg.cost_bps / 1e4
    pre = eq[-1] * (1.0 - fee)
    # long-term liquidation of the gain
    gain = pre - 1.0
    after = pre - max(0.0, gain) * cfg.lt_rate
    years = st.get("years", 1.0)
    st["after_tax_cagr"] = after ** (1.0 / years) - 1.0
    st["pre_tax_final"] = pre
    st["after_tax_final"] = after
    return st


def _fmt(label, res):
    st = res["stats"]
    return (
        f"{label:26s} preCAGR {st['cagr']*100:7.2f}%  "
        f"postCAGR {res.get('after_tax_cagr', 0)*100:7.2f}%  "
        f"DD {st['max_drawdown']*100:7.2f}%  "
        f"wday {st['worst_day']*100:6.2f}%  "
        f"wmonth {st['worst_month']*100:7.2f}%  "
        f"taxPaid {res.get('tax_paid', 0)*100:5.2f}%  "
        f"trades {res.get('n_trades', 0):5d}  "
        f"ovn {res.get('overnight_pnl', 0)*100:+6.2f}%  "
        f"intra {res.get('intraday_pnl', 0)*100:+6.2f}%"
    )


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo_stocks")
    ap.add_argument("--start", default="2016-01-04")
    ap.add_argument("--end", default="2026-12-07")
    ap.add_argument("--capital", type=float, default=100000.0)
    ap.add_argument("--json-out", default="")
    ap.add_argument("--harvest-cadence", default="monthly",
                    choices=("quarterly", "monthly"))
    ap.add_argument("--cost-bps", type=float, default=20.0)
    ap.add_argument("--overnight-bps", type=float, default=0.0)
    ap.add_argument("--split-year", type=int, default=0,
                    help="if >0, also print dev/holdout split at Jan 1 of this year")
    ap.add_argument("--primary", default="locked", choices=("locked", "no_lock"),
                    help="the lineage's one treatment change this cycle")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    raw = _load(Path(args.data), start - timedelta(days=420), end)
    panel = Panel(raw)
    signals, harvests = _signal_days(panel, start, end, args.harvest_cadence)
    print(f"universe {len(raw)} names  {start}..{end}  "
          f"cadence {args.harvest_cadence}  signals {len(signals)}  "
          f"harvests {len(harvests)}  cost {args.cost_bps}bps "
          f"+ ovn {args.overnight_bps}bps")

    base = SequesterConfig(
        cost_bps=args.cost_bps,
        overnight_surcharge_bps=args.overnight_bps,
    )
    arms = {
        "A_locked_full": base,
        "D_no_lock": SequesterConfig(
            cost_bps=args.cost_bps,
            overnight_surcharge_bps=args.overnight_bps,
            use_lock=False,
        ),
        "B_no_harvest": SequesterConfig(
            cost_bps=args.cost_bps,
            overnight_surcharge_bps=args.overnight_bps,
            use_harvest=False,
        ),
        "E_equal_weight_nolock": SequesterConfig(
            cost_bps=args.cost_bps,
            overnight_surcharge_bps=args.overnight_bps,
            use_invvol=False,
            use_lock=False,
        ),
        "H_top5_nolock": SequesterConfig(
            cost_bps=args.cost_bps,
            overnight_surcharge_bps=args.overnight_bps,
            top_n=5,
            use_lock=False,
        ),
    }
    out = {}
    for label, cfg in arms.items():
        res = _run_arm(panel, cfg, start, end, signals, harvests)
        out[label] = res
        print(_fmt(label, res))

    bh = _buy_hold(panel, start, end, base)
    print(
        f"{'BH_equal_weight_69':26s} preCAGR {bh['cagr']*100:7.2f}%  "
        f"postCAGR {bh['after_tax_cagr']*100:7.2f}%  "
        f"DD {bh['max_drawdown']*100:7.2f}%  "
        f"wday {bh['worst_day']*100:6.2f}%  wmonth {bh['worst_month']*100:7.2f}%"
    )
    out["buy_hold"] = bh

    if args.split_year:
        sy = date(args.split_year, 1, 1)
        print(f"\n--- dev/holdout split at {sy} ---")
        for seg, (s, e) in (("dev", (start, sy)), ("holdout", (sy, end))):
            sig, har = _signal_days(panel, s, e, args.harvest_cadence)
            for label, cfg in (("A_locked", base),
                               ("D_no_lock", arms["D_no_lock"])):
                r = _run_arm(panel, cfg, s, e, sig, har)
                b = _buy_hold(panel, s, e, cfg)
                print(
                    f"{seg:7s} {label:11s} postCAGR "
                    f"{r['after_tax_cagr']*100:7.2f}%  DD "
                    f"{r['stats']['max_drawdown']*100:7.2f}%  "
                    f"BH {b['after_tax_cagr']*100:7.2f}%  "
                    f"edge {(r['after_tax_cagr']-b['after_tax_cagr'])*100:+5.2f}pp"
                )

    if args.json_out:
        slim = {}
        for k, r in out.items():
            if k == "buy_hold":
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
                "overnight_pnl": r["overnight_pnl"],
                "intraday_pnl": r["intraday_pnl"],
            }
        Path(args.json_out).write_text(json.dumps(slim, indent=2), encoding="utf-8")
        print(f"wrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
