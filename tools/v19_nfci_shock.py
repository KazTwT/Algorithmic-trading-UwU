"""Deterministic runner for V19 NFCI shock-absorber (macro lane lineage).

Universe is the committed 69-name large-cap snapshot (survivorship-biased,
NON-PROMOTABLE until a point-in-time membership file exists)::

    python tools/v19_nfci_shock.py --stocks /tmp/v19_stocks \
        --macro /tmp/v19_macro --start 2010-01-04 --end 2026-12-08

23/5 arms (there is no continuous 23/5 tape in daily OHLC; these are structural
hypotheses)::

    python tools/v19_nfci_shock.py --arms

Ablation (state timing vs always-long, beta basket vs all names, inverse
universe, 1x, 2x costs)::

    python tools/v19_nfci_shock.py --ablation --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.strategy_v19_nfci_shock import (  # noqa: E402
    DEFAULT_MACRO,
    DEFAULT_STOCKS,
    run,
    summarize,
)


def _fmt(tag: str, s: dict) -> str:
    return (
        f"{tag:34s} CAGR {s['cagr']*100:8.2f}%  DD {s['max_drawdown']*100:8.2f}%  "
        f"WDay {s['worst_day']*100:7.2f}%  WMon {s['worst_month']*100:7.2f}%  "
        f"rec {s['recovery_months']:5.1f}mo"
    )


def _clean(d: dict) -> dict:
    return {k: (round(v, 4) if isinstance(v, (int, float)) else v)
            for k, v in d.items()}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stocks", default=str(DEFAULT_STOCKS))
    ap.add_argument("--macro", default=str(DEFAULT_MACRO))
    ap.add_argument("--universe", default="stocks", choices=["stocks", "etf17"])
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-08")
    ap.add_argument("--leverage", type=float, default=2.5)
    ap.add_argument("--armed-leverage", type=float, default=0.5,
                    help="exposure while NFCI armed but not easing (0 = cash)")
    ap.add_argument("--top-n", type=int, default=5)
    ap.add_argument("--cost-bps", type=float, default=15.0)
    ap.add_argument("--vol-target", type=float, default=0.0,
                    help="annualised in-market vol cap; 0 disables")
    ap.add_argument("--crash-brake", type=float, default=0.0,
                    help="5-session basket-return exit threshold (e.g. -0.08); 0 disables")
    ap.add_argument("--brake-cooldown", type=int, default=10)
    ap.add_argument("--rate-veto", action="store_true",
                    help="veto armed half-position when 10y +50bp/63d and curve inverted")
    ap.add_argument("--state-memory", type=int, default=26,
                    help="weeks a tight NFCI print keeps the book armed (13 = old baseline)")
    ap.add_argument("--arm", default="session",
                    choices=["session", "intraday", "overnight"])
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    def one(arm: str, leverage: float | None = None,
            armed: float | None = None, cost: float | None = None):
        return run(
            stocks_dir=args.stocks, macro_dir=args.macro,
            universe=args.universe,
            leverage=args.leverage if leverage is None else leverage,
            top_n=args.top_n,
            cost_bps=args.cost_bps if cost is None else cost,
            start=args.start, end=args.end, mode=arm,
            armed_leverage=args.armed_leverage if armed is None else armed,
            vol_target=args.vol_target,
            crash_brake=args.crash_brake,
            brake_cooldown=args.brake_cooldown,
            rate_veto_on=args.rate_veto,
            state_memory_weeks=args.state_memory,
        )

    if args.arms or args.ablation:
        print(f"NFCI_SHOCK  {args.start}..{args.end}  top_n {args.top_n}  "
              f"lev {args.leverage}  armed_lev {args.armed_leverage}  "
              f"mem {args.state_memory}w  cost {args.cost_bps:.1f}bp")
        rows: dict[str, dict] = {}
        for arm in ("session", "intraday", "overnight"):
            r = one(arm)
            rows[arm] = summarize(r)
            print(_fmt(arm, r.stats))
            print(f"    overnight P&L {r.stats.get('start','')}..  "
                  f"cum_overnight {float((1.0+r.overnight).prod()-1.0):.2%}  "
                  f"cum_intraday {float((1.0+r.intraday).prod()-1.0):.2%}")
        if args.ablation:
            print("\n-- ablation (session arm) --")
            full = one("session")
            rows["full"] = summarize(full)
            print(_fmt("full", full.stats))
            for tag, kwargs in (
                ("armed_0(no partial)", {"armed": 0.0}),
                ("armed_1.0", {"armed": 1.0}),
                ("leverage_1x", {"leverage": 1.0, "armed": 0.0}),
                ("leverage_3x", {"leverage": 3.0, "armed": 0.0}),
                ("cost_2x", {"cost": args.cost_bps * 2.0}),
            ):
                r = one("session", **kwargs)
                rows[tag] = summarize(r)
                print(_fmt(tag, r.stats))
            # always-long same basket, 1x (timing ablation is inside run()).
            for tag, stats in full.ablation.items():
                if tag in rows:
                    continue
                rows[tag] = {"stats": stats}
                print(_fmt(f"run:{tag}", stats))
        if args.json:
            print("\n" + json.dumps(
                {k: {kk: vv for kk, vv in v.items() if kk != "equity"}
                 for k, v in rows.items()}, indent=2))
        return

    r = one(args.arm)
    print(_fmt(args.arm, r.stats))
    print(f"cum_overnight {float((1.0+r.overnight).prod()-1.0):.2%}  "
          f"cum_intraday {float((1.0+r.intraday).prod()-1.0):.2%}")
    if args.json:
        print(json.dumps(_clean(summarize(r)), indent=2))


if __name__ == "__main__":
    main()
