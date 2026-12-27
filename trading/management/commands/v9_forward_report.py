"""Pre-registered V9 forward-test read (``docs/v9_forward_test.md``).

Examples::

    python manage.py v9_forward_report
    python manage.py v9_forward_report --json

Read-only.  Before the interim date (126 forward sessions) it prints the
session count and computes nothing: the pre-registration forbids peeking at a
partial window.  At the interim date it records the numbers and takes no
action; at the decision date it applies the written rule.

The forward window starts at the first V9 paper cycle
(``SystemSettings.v9_forward_start``).  The sample is the extended one
(``trading.services.v8_extended``): the research CSV panel, which reproduces
the published headline, spliced with the live DB bars after the CSV panel's
last session.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Pre-registered V9 forward-test read: sessions elapsed and, at the decision date, the rule."

    def add_arguments(self, parser):
        parser.add_argument("--portfolio", type=str, default="", help="V9 paper portfolio name.")
        parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")

    def handle(self, *args, **options):
        from portfolio.models import Portfolio
        from trading.models import SystemSettings
        from trading.services import v8_decay, v8_extended, v9_forward
        from trading.services.engine_v8 import V8Engine
        from trading.services.strategy_v8 import DEFAULT_V8_CONFIG, REBAL_ANCHOR, replay
        from trading.services.strategy_v9 import DEFAULT_V9_CONFIG, replay_v9

        settings_obj = SystemSettings.get_settings()
        start = settings_obj.v9_forward_start
        if start is None:
            report = {
                "stage": v9_forward.STAGE_NOT_DUE,
                "sessions": 0,
                "interim_sessions": v9_forward.INTERIM_SESSIONS,
                "decision_sessions": v9_forward.DECISION_SESSIONS,
                "sessions_to_interim": v9_forward.INTERIM_SESSIONS,
                "sessions_to_decision": v9_forward.DECISION_SESSIONS,
                "forward_start": None,
                "verdict": v9_forward.VERDICT_NOT_DUE,
                "message": (
                    "the V9 paper book has not traded yet: the forward window "
                    "starts at the first V9 paper cycle"
                ),
            }
            self._emit(report, options["json"])
            return

        portfolio = None
        if options["portfolio"]:
            portfolio = Portfolio.objects.filter(name__iexact=options["portfolio"]).first()
            if portfolio is None:
                self.stderr.write(f"portfolio not found: {options['portfolio']}")
                return
        elif settings_obj.v9_portfolio_id:
            portfolio = settings_obj.v9_portfolio

        engine = V8Engine(portfolio=portfolio)
        try:
            panel, references, info = v8_extended.load_extended(engine=engine)
        except (CommandError, ValueError) as exc:
            self.stderr.write(str(exc))
            return

        sessions = v9_forward.forward_sessions(panel.dates, start)
        stage = v9_forward.stage_for(sessions)
        if stage == v9_forward.STAGE_NOT_DUE:
            report = {
                "stage": stage,
                "sessions": sessions,
                "interim_sessions": v9_forward.INTERIM_SESSIONS,
                "decision_sessions": v9_forward.DECISION_SESSIONS,
                "sessions_to_interim": v9_forward.INTERIM_SESSIONS - sessions,
                "sessions_to_decision": v9_forward.DECISION_SESSIONS - sessions,
                "forward_start": str(start),
                "panel": info,
                "verdict": v9_forward.VERDICT_NOT_DUE,
            }
            self._emit(report, options["json"])
            return

        try:
            incumbent = replay(
                panel, references, DEFAULT_V8_CONFIG, start=REBAL_ANCHOR, strict=True
            )
            candidate = replay_v9(
                panel, references, DEFAULT_V9_CONFIG, start=REBAL_ANCHOR, strict=True
            )
        except ValueError as exc:
            self.stderr.write(f"replay failed: {exc}")
            return

        live_returns = None
        points = v8_decay.daily_equity(portfolio, since=start)
        live_returns = v9_forward.live_returns_from_equity(points)

        report = v9_forward.evaluate_forward(
            incumbent.equity,
            candidate.equity,
            start=start,
            live_returns=live_returns,
        )
        report["panel"] = info
        self._emit(report, options["json"])

    def _emit(self, report, as_json):
        if as_json:
            self.stdout.write(json.dumps(report, indent=2, default=str))
            return
        if report.get("forward_start") is None:
            self.stdout.write(
                "V9 forward test: not started — the window opens at the first "
                "V9 paper cycle. Nothing computed."
            )
            return
        self.stdout.write(
            f"V9 forward test: {report['sessions']} forward sessions since "
            f"{report['forward_start']} (interim {report['interim_sessions']}, "
            f"decision {report['decision_sessions']})"
        )
        panel = report.get("panel") or {}
        if panel:
            self.stdout.write(
                f"  sample {panel.get('first')}..{panel.get('last')}  "
                f"{panel.get('sessions')} sessions  "
                f"(CSV to {panel.get('csv_last')}, live tail {panel.get('tail_sessions')})"
            )
        if report["stage"] == "not_due":
            self.stdout.write(
                f"  not due: {report['sessions_to_interim']} sessions to the interim "
                f"read, {report['sessions_to_decision']} to the decision. "
                "Nothing computed."
            )
            return
        inc = report["incumbent"]
        cand = report["candidate"]
        self.stdout.write(
            f"  V8         CAGR {inc['cagr'] * 100:.2f}%  Sharpe {inc['sharpe']:.3f}  "
            f"maxDD {inc['maxdd'] * 100:.2f}%  n {inc['n']}"
        )
        self.stdout.write(
            f"  V9         CAGR {cand['cagr'] * 100:.2f}%  Sharpe {cand['sharpe']:.3f}  "
            f"maxDD {cand['maxdd'] * 100:.2f}%  n {cand['n']}"
        )
        boot = report["extended_bootstrap"]
        self.stdout.write(
            f"  forward dSharpe {report['forward_dsharpe']:+.4f}  "
            f"extended bootstrap p5 {boot['p5']:+.4f} (n {boot['n']})"
        )
        self.stdout.write(
            f"  V9 verdict: {report['verdict']}  "
            f"live Sharpe: {report['live_sharpe']}"
        )
        self.stdout.write(
            "  A verdict is a written instruction for the operator, not an automatic "
            "switch. See docs/v9_forward_test.md."
        )
