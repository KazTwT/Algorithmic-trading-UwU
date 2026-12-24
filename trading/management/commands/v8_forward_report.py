"""Pre-registered V8 forward-test read (``docs/v8_forward_test.md``).

Examples::

    python manage.py v8_forward_report
    python manage.py v8_forward_report --json

Read-only.  Before the interim date (126 forward sessions) it prints the
session count and computes nothing: the pre-registration forbids peeking at a
partial window.  At the interim date it records the numbers and takes no
action; at the decision date it applies the written rule.

The sample is the extended one (``trading.services.v8_extended``): the research
CSV panel, which reproduces the published headline, spliced with the live DB
bars after the CSV panel's last session.  The live DB panel alone starts
2024-01-02, so it cannot carry the sweep's 2,260-session sample.
"""

from __future__ import annotations

import json
from dataclasses import replace

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Pre-registered V8 forward-test read: sessions elapsed and, at the decision date, the rule."

    def add_arguments(self, parser):
        parser.add_argument("--portfolio", type=str, default="", help="Portfolio name to evaluate.")
        parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")

    def handle(self, *args, **options):
        from portfolio.models import Portfolio
        from trading.services import v8_decay, v8_extended, v8_forward
        from trading.services.engine_v8 import V8Engine
        from trading.services.strategy_v8 import DEFAULT_V8_CONFIG, REBAL_ANCHOR, replay

        portfolio = None
        if options["portfolio"]:
            portfolio = Portfolio.objects.filter(name__iexact=options["portfolio"]).first()
            if portfolio is None:
                self.stderr.write(f"portfolio not found: {options['portfolio']}")
                return

        engine = V8Engine(portfolio=portfolio)
        try:
            panel, references, info = v8_extended.load_extended(engine=engine)
        except (CommandError, ValueError) as exc:
            self.stderr.write(str(exc))
            return

        sessions = v8_forward.forward_sessions(panel.dates)
        stage = v8_forward.stage_for(sessions)
        if stage == v8_forward.STAGE_NOT_DUE:
            report = {
                "stage": stage,
                "sessions": sessions,
                "interim_sessions": v8_forward.INTERIM_SESSIONS,
                "decision_sessions": v8_forward.DECISION_SESSIONS,
                "sessions_to_interim": v8_forward.INTERIM_SESSIONS - sessions,
                "sessions_to_decision": v8_forward.DECISION_SESSIONS - sessions,
                "forward_start": str(v8_forward.FORWARD_START),
                "interim_date": str(v8_forward.INTERIM_DATE),
                "decision_date": str(v8_forward.DECISION_DATE),
                "panel": info,
                "verdict": v8_forward.VERDICT_NOT_DUE,
            }
            self._emit(report, options["json"])
            return

        try:
            incumbent = replay(
                panel, references, DEFAULT_V8_CONFIG, start=REBAL_ANCHOR, strict=True
            )
            candidate = replay(
                panel,
                references,
                replace(DEFAULT_V8_CONFIG, rebal=v8_forward.REBAL_CANDIDATE),
                start=REBAL_ANCHOR,
                strict=True,
            )
        except ValueError as exc:
            self.stderr.write(f"replay failed: {exc}")
            return

        live_returns = None
        points = v8_decay.daily_equity(portfolio, since=v8_forward.FORWARD_START)
        if len(points) > 1:
            import pandas as pd

            live_returns = (
                pd.Series(
                    [value for _, value in points],
                    index=pd.to_datetime([day for day, _ in points]),
                )
                .pct_change(fill_method=None)
                .dropna()
            )

        report = v8_forward.evaluate_forward(
            incumbent.equity, candidate.equity, live_returns=live_returns
        )
        report["panel"] = info
        self._emit(report, options["json"])

    def _emit(self, report, as_json):
        if as_json:
            self.stdout.write(json.dumps(report, indent=2, default=str))
            return
        panel = report.get("panel") or {}
        self.stdout.write(
            f"V8 forward test: {report['sessions']} forward sessions since "
            f"{report['forward_start']} (interim {report['interim_sessions']}, "
            f"decision {report['decision_sessions']})"
        )
        if panel:
            self.stdout.write(
                f"  sample {panel.get('first')}..{panel.get('last')}  "
                f"{panel.get('sessions')} sessions  "
                f"(CSV to {panel.get('csv_last')}, live tail {panel.get('tail_sessions')})"
            )
        if report["stage"] == "not_due":
            self.stdout.write(
                f"  not due: {report['sessions_to_interim']} sessions to the interim "
                f"read ({report['interim_date']}), {report['sessions_to_decision']} "
                f"to the decision ({report['decision_date']}). Nothing computed."
            )
            return
        inc = report["incumbent"]
        cand = report["candidate"]
        self.stdout.write(
            f"  incumbent  CAGR {inc['cagr'] * 100:.2f}%  Sharpe {inc['sharpe']:.3f}  "
            f"maxDD {inc['maxdd'] * 100:.2f}%  n {inc['n']}"
        )
        self.stdout.write(
            f"  rebal 7    CAGR {cand['cagr'] * 100:.2f}%  Sharpe {cand['sharpe']:.3f}  "
            f"maxDD {cand['maxdd'] * 100:.2f}%  n {cand['n']}"
        )
        boot = report["extended_bootstrap"]
        self.stdout.write(
            f"  forward dSharpe {report['forward_dsharpe']:+.4f}  "
            f"extended bootstrap p5 {boot['p5']:+.4f} (n {boot['n']})"
        )
        self.stdout.write(
            f"  rebal 7 verdict: {report['rebal_verdict']}  "
            f"60-day window: {report['window_verdict']}  "
            f"read: {report['verdict']}"
        )
        self.stdout.write(
            "  A verdict is a written instruction for the operator, not an automatic "
            "switch. See docs/v8_forward_test.md."
        )
