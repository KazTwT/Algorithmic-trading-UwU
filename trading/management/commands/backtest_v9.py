"""Replay Strategy V9 over the stored CSV panel and compare to the iteration-12 claim.

V9 is the paper candidate: V8's picks and four beta caps with the drawdown-gated
correlation up-scale (``trading.services.strategy_v9``).  This command is the
reproduction check — it must print 55.18% / 1.6055 / −23.51% / 30.20% vol, the
numbers ``tools/loop/v9_iter12.py`` recorded for H33 ``t0.18_h1.1``.

Usage::

    py manage.py backtest_v9
    py manage.py backtest_v9 --json results/v9_backtest.json
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict

from django.conf import settings as django_settings
from django.core.management.base import BaseCommand

from trading.management.commands.backtest_v8 import (
    load_membership,
    load_panel,
    load_reference,
)
from trading.services.strategy_v9 import DEFAULT_V9_CONFIG, replay_v9, stats

#: The iteration-12 H33 ``t0.18_h1.1`` result this command is measured against.
CLAIM = {
    "cagr": 55.18,
    "sharpe": 1.6055,
    "maxdd": -23.51,
    "vol": 30.20,
}


class Command(BaseCommand):
    help = "Replay Strategy V9 over the CSV panel and compare to the iteration-12 claim."

    def add_arguments(self, parser):
        parser.add_argument("--start", default="2017-01-03", help="First decision session.")
        parser.add_argument("--end", default="2025-12-30", help="Last panel session.")
        parser.add_argument("--json", default=None, help="Write the full result to this path.")

    def handle(self, *args, **options):
        root = str(django_settings.BASE_DIR)
        config = DEFAULT_V9_CONFIG
        panel = load_panel(root, end=options["end"])
        panel.member = load_membership(root, panel.dates, panel.close.columns)
        references = {
            ticker: load_reference(root, ticker, panel.dates)
            for ticker in ("SPY", "QQQ", "HYG", "IWM")
        }

        self.stdout.write(
            f"panel {panel.close.shape[0]}x{panel.close.shape[1]}  "
            f"{panel.dates[0].date()}..{panel.dates[-1].date()}"
        )

        result = replay_v9(panel, references, config, start=options["start"], strict=True)
        sample = result.sample_returns(options["start"])
        metrics = stats(sample)

        self.stdout.write("")
        self.stdout.write(
            f"  CAGR {metrics['cagr'] * 100:7.2f}%   Sharpe {metrics['sharpe']:6.3f}   "
            f"maxDD {metrics['maxdd'] * 100:7.2f}%   vol {metrics['vol'] * 100:6.2f}%"
        )
        self.stdout.write(
            f"  {metrics['n']} sessions  {metrics['start']}..{metrics['end']}  "
            f"$100k -> ${metrics['final_100k']:,.0f}"
        )
        self.stdout.write(
            f"  {result.info['rebalances']} rebalances  "
            f"avg gross {result.info['avg_gross']:.3f}x  "
            f"turnover {result.info['turnover_per_rebal']:.3f}/rebal  "
            f"peak lev {result.info['peak_lev']:.3f}x  "
            f"gated {result.info['gated_rebalances']}"
        )

        delta: Dict[str, Any] = {
            "cagr_pp": round(metrics["cagr"] * 100 - CLAIM["cagr"], 4),
            "sharpe": round(metrics["sharpe"] - CLAIM["sharpe"], 4),
            "maxdd_pp": round(metrics["maxdd"] * 100 - CLAIM["maxdd"], 4),
            "vol_pp": round(metrics["vol"] * 100 - CLAIM["vol"], 4),
        }
        self.stdout.write("")
        self.stdout.write(
            f"  vs iteration-12 claim: CAGR {delta['cagr_pp']:+.2f}pp  "
            f"Sharpe {delta['sharpe']:+.3f}  maxDD {delta['maxdd_pp']:+.2f}pp  "
            f"vol {delta['vol_pp']:+.2f}pp"
        )
        if abs(delta["cagr_pp"]) > 0.05 or abs(delta["sharpe"]) > 0.005:
            self.stdout.write(
                self.style.WARNING(
                    "  WARNING: this replay does not reproduce the iteration-12 claim; "
                    "do not quote either number until the gap is explained."
                )
            )

        if options["json"]:
            payload = {
                "claim": CLAIM,
                "metrics": metrics,
                "delta_vs_claim": delta,
                "info": result.info,
                "config": config.as_dict(),
                "start": options["start"],
                "end": options["end"],
            }
            path = options["json"]
            if not os.path.isabs(path):
                path = os.path.join(root, path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
            self.stdout.write(f"  wrote {path}")
