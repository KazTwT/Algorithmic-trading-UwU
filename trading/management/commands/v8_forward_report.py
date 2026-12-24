"""Pre-registered V8 forward-test read (``docs/v8_forward_test.md``).

Examples::

    python manage.py v8_forward_report
    python manage.py v8_forward_report --json

Read-only.  Before the interim date (126 forward sessions) it prints the
session count and computes nothing: the pre-registration forbids peeking at a
partial window.  At the interim date it records the numbers and takes no
action; at the decision date it applies the written rule.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Pre-registered V8 forward-test read: sessions elapsed and, at the decision date, the rule."

    def add_arguments(self, parser):
        parser.add_argument("--portfolio", type=str, default="", help="Portfolio name to evaluate.")
        parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")

    def handle(self, *args, **options):
        from portfolio.models import Portfolio
        from trading.services import v8_decay, v8_forward
        from trading.services.engine_v8 import V8Engine

        portfolio = None
        if options["portfolio"]:
            portfolio = Portfolio.objects.filter(name__iexact=options["portfolio"]).first()
            if portfolio is None:
                self.stderr.write(f"portfolio not found: {options['portfolio']}")
                return

        engine = V8Engine(portfolio=portfolio)
        panel = engine.load_panel()
        if panel.close.empty:
            self.stderr.write("no stored price panel for the V8 universe")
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
                "verdict": v8_forward.VERDICT_NOT_DUE,
            }
            self._emit(report, options["json"])
            return

        incumbent = engine.replay(panel)
        candidate = V8Engine(
            portfolio=portfolio, config={"rebal": v8_forward.REBAL_CANDIDATE}
        ).replay(panel)
        if incumbent is None or candidate is None:
            self.stderr.write(
                "replay failed: " + (engine.last_error or "unknown error")
            )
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
        self._emit(report, options["json"])

    def _emit(self, report, as_json):
        if as_json:
            self.stdout.write(json.dumps(report, indent=2, default=str))
            return
        self.stdout.write(
            f"V8 forward test: {report['sessions']} forward sessions since "
            f"{report['forward_start']} (interim {report['interim_sessions']}, "
            f"decision {report['decision_sessions']})"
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
