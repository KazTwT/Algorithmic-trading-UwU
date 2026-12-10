#!/usr/bin/env python3
"""Score a V19 candidate against the operator's real plan, after tax.

The plan (locked by the operator):
  - $100,000 invested in March 2027.
  - Compounds until September 2030 (3.5 years).
  - Four withdrawals of $100,000 net, September 2030 through June 2034.
  - Path A: the portfolio pays tuition.
  - Path B: tuition is paid elsewhere, the portfolio compounds untouched.
  - Never force a tuition reserve; report both paths.

Inputs are measured backtest metrics, not a future equity curve, so the model
projects the measured CAGR forward and applies the tax schedule. This is a
planning score, not a forecast. Rates are estimates, not tax advice.

Usage:
  python tools/v19_score.py --cagr 0.42 --max-dd 0.45
  python tools/v19_score.py --cagr 0.38 --max-dd 0.28 --turnover 0.8 --json
  python tools/v19_score.py --selftest
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date
import json

START = date(2027, 3, 1)
SCHOOL_START = date(2030, 9, 1)
SCHOOL_END = date(2034, 6, 1)
WITHDRAWAL_DATES = (
    date(2030, 9, 1),
    date(2031, 9, 1),
    date(2032, 9, 1),
    date(2033, 9, 1),
)
WITHDRAWAL_NET = 100_000.0
START_EQUITY = 100_000.0

# Planning estimates, federal + state blended. Override on the command line.
DEFAULT_ST_RATE = 0.37
DEFAULT_LT_RATE = 0.20
DEFAULT_TURNOVER = 0.50

GATE_CAGR = 0.35
GATE_DD = 0.30


def years_between(a: date, b: date) -> float:
    return (b - a).days / 365.25


@dataclass
class Result:
    path: str
    terminal_pretax: float = 0.0
    terminal_after_tax: float = 0.0
    taxes_paid: float = 0.0
    withdrawals_net: float = 0.0
    ruin: bool = False
    ruin_at: str | None = None
    notes: list[str] = field(default_factory=list)
    # (tax, years-remaining) for the twin untaxed reconciliation.
    tax_events: list[tuple[float, float]] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "terminal_pretax": round(self.terminal_pretax, 2),
            "terminal_after_tax": round(self.terminal_after_tax, 2),
            "taxes_paid": round(self.taxes_paid, 2),
            "withdrawals_net": round(self.withdrawals_net, 2),
            "ruin": self.ruin,
            "ruin_at": self.ruin_at,
            "notes": self.notes,
        }


def grow(value: float, basis: float, cagr: float, years: float) -> tuple[float, float]:
    if years <= 0:
        return value, basis
    return value * (1.0 + cagr) ** years, basis


def liquidate(
    value: float, basis: float, lt_rate: float, result: Result, rem_years: float = 0.0
) -> float:
    gain = value - basis
    tax = max(0.0, gain) * lt_rate
    result.taxes_paid += tax
    result.tax_events.append((tax, rem_years))
    return value - tax


def withdraw_net(
    value: float,
    basis: float,
    need: float,
    lt_rate: float,
    result: Result,
    rem_years: float = 0.0,
) -> tuple[float, float, float] | None:
    """Sell enough to net ``need`` cash, paying tax on the realized gain.

    Returns (new_value, new_basis, tax) or None if the portfolio cannot fund it.
    Average-cost basis is used, which is deliberately conservative for a
    long-only, low-turnover book.
    """
    if value <= 0:
        return None
    unrealized = value - basis
    if unrealized > 0:
        # G = need + tax, tax = lt_rate * (G / value) * unrealized
        denom = 1.0 - lt_rate * (unrealized / value)
        if denom <= 1e-9:
            return None
        gross = need / denom
    else:
        gross = need  # harvesting a loss: no tax due
    if gross > value + 1e-6:
        return None
    sold_fraction = gross / value
    tax = lt_rate * max(0.0, unrealized) * sold_fraction
    new_value = value - gross
    new_basis = basis * (1.0 - sold_fraction)
    result.taxes_paid += tax
    result.tax_events.append((tax, rem_years))
    result.withdrawals_net += need
    return new_value, new_basis, tax


def apply_turnover_tax(
    value: float,
    basis: float,
    turnover: float,
    rate: float,
    result: Result,
    rem_years: float = 0.0,
) -> tuple[float, float]:
    """Realize ``turnover`` of the unrealized gain at ``rate``.

    A turnover fraction <= 1.0/yr implies an average holding period of at least
    one year, so the caller passes the long-term rate. Higher turnover blends in
    the short-term rate.
    """
    if turnover <= 0 or value <= basis:
        return value, basis
    realized = turnover * (value - basis)
    tax = realized * rate
    result.taxes_paid += tax
    result.tax_events.append((tax, rem_years))
    # A sold-and-repurchased slice has basis equal to the *net cash* reinvested
    # (proceeds minus the tax paid out of them), so basis grows by the realized
    # gain only after the tax is removed.  Adding the raw gain (the old bug)
    # pushed basis above the post-tax value and made the terminal liquidation
    # charge $0 once turnover >= 1.
    return value - tax, basis + realized - tax


def simulate(
    *,
    cagr: float,
    max_dd: float,
    st_rate: float,
    lt_rate: float,
    turnover: float,
    withdrawals: bool,
    stress_dd: float | None = None,
    start_equity: float = START_EQUITY,
) -> Result:
    result = Result(path="A" if withdrawals else "B")
    value = start_equity
    basis = start_equity

    # Annual tax drag from trading, Path B and Path A alike.
    # Applied at each compounding year; a stop-and-go approximation.
    horizon = years_between(START, SCHOOL_END)
    steps = 8
    dt = horizon / steps
    events = sorted(WITHDRAWAL_DATES) if withdrawals else []
    cursor = START

    for i in range(steps):
        step_start = cursor
        step_end = START + (SCHOOL_END - START) * ((i + 1) / steps)
        # Drawdown stress, applied on the step that ends before school starts.
        if stress_dd and step_start <= SCHOOL_START <= step_end:
            value *= 1.0 - abs(stress_dd)
            result.notes.append(
                f"applied {abs(stress_dd):.0%} drawdown stress at "
                f"{step_end.isoformat()}"
            )
        value, basis = grow(value, basis, cagr, dt)
        # Turnover <= 1.0/yr means the average lot is held over a year, so the
        # drag is long-term. Above that, blend toward the short-term rate.
        blend = min(1.0, max(0.0, turnover - 1.0))
        realized_rate = lt_rate * (1.0 - blend) + st_rate * blend
        # Years still to compound after this step's tax leaves the portfolio.
        rem = dt * (steps - 1 - i)
        value, basis = apply_turnover_tax(
            value, basis, min(turnover, 1.0), realized_rate, result, rem_years=rem
        )
        if withdrawals:
            due = [d for d in events if step_start < d <= step_end]
            for when in due:
                out = withdraw_net(
                    value,
                    basis,
                    WITHDRAWAL_NET,
                    lt_rate,
                    result,
                    rem_years=years_between(when, SCHOOL_END),
                )
                if out is None:
                    result.ruin = True
                    result.ruin_at = when.isoformat()
                    result.terminal_pretax = value
                    result.terminal_after_tax = 0.0
                    return result
                value, basis, _ = out
        cursor = step_end

    result.terminal_pretax = value
    result.terminal_after_tax = liquidate(value, basis, lt_rate, result, rem_years=0.0)
    return result


def score(**kwargs) -> dict:
    a = simulate(withdrawals=True, **kwargs)
    b = simulate(withdrawals=False, **kwargs)
    stressed = simulate(withdrawals=True, stress_dd=kwargs["max_dd"], **kwargs)
    cagr = kwargs["cagr"]
    dd = kwargs["max_dd"]
    gate = {
        "cagr_ok": cagr >= GATE_CAGR,
        "dd_ok": dd <= GATE_DD,
        "path_a_funds_school": not a.ruin,
        "path_b_after_tax_ok": b.terminal_after_tax >= 100_000,
    }
    gate["pass"] = all(
        gate[k] for k in ("cagr_ok", "dd_ok", "path_a_funds_school")
    )
    required = solve_required_cagr(
        max_dd=dd,
        st_rate=kwargs["st_rate"],
        lt_rate=kwargs["lt_rate"],
        turnover=kwargs["turnover"],
    )
    # Twin untaxed ledger: identical gross growth, no tax.  Every tax payment
    # is compounded to the horizon, so the after-tax terminal must equal
    # pre_untaxed - sum(compounded tax) to within 1%.  This is the Gatekeeper
    # reconciliation; without it the after-tax number is not citable.
    horizon = years_between(START, SCHOOL_END)
    pre_untaxed = kwargs["start_equity"] * (1.0 + cagr) ** horizon
    compounded_tax = sum(t * (1.0 + cagr) ** rem for t, rem in b.tax_events)
    recon_gap = b.terminal_after_tax - (pre_untaxed - compounded_tax)
    recon_pct = abs(recon_gap) / pre_untaxed if pre_untaxed else 0.0
    twin = {
        "pre_untaxed_terminal": round(pre_untaxed, 2),
        "compounded_tax": round(compounded_tax, 2),
        "post_implied": round(pre_untaxed - compounded_tax, 2),
        "post_actual": round(b.terminal_after_tax, 2),
        "gap": round(recon_gap, 2),
        "gap_pct": round(recon_pct, 6),
        "reconciled_le_1pct": recon_pct <= 0.01,
    }
    return {
        "inputs": {
            "cagr": cagr,
            "max_dd": dd,
            "st_rate": kwargs["st_rate"],
            "lt_rate": kwargs["lt_rate"],
            "turnover": kwargs["turnover"],
            "start_equity": kwargs["start_equity"],
        },
        "path_a_withdrawals": a.as_dict(),
        "path_a_sequence_stress": stressed.as_dict(),
        "path_b_compound": b.as_dict(),
        "twin_reconciliation": twin,
        "required_cagr_for_100k_left": required,
        "gate": gate,
    }


def solve_required_cagr(
    *,
    max_dd: float,
    st_rate: float,
    lt_rate: float,
    turnover: float,
    target: float = 100_000.0,
    lo: float = 0.0,
    hi: float = 3.0,
) -> float | None:
    """Smallest CAGR whose Path A funds school and still leaves ``target``.

    Path A is the binding path: it must survive four $100k withdrawals after
    tax. Returns None if even 300%/yr cannot do it.
    """
    def ok(cagr: float) -> bool:
        r = simulate(
            cagr=cagr,
            max_dd=max_dd,
            st_rate=st_rate,
            lt_rate=lt_rate,
            turnover=turnover,
            withdrawals=True,
        )
        return (not r.ruin) and r.terminal_after_tax >= target

    if not ok(hi):
        return None
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if ok(mid):
            hi = mid
        else:
            lo = mid
    return hi


def fmt_money(x: float) -> str:
    return f"${x:,.0f}"


def report(payload: dict) -> None:
    inp = payload["inputs"]
    print("V19 PLAN SCORE (after tax, estimates)")
    print(
        f"  measured CAGR {inp['cagr']:.2%}   max DD {inp['max_dd']:.2%}   "
        f"turnover {inp['turnover']:.0%}"
    )
    print(f"  rates: short {inp['st_rate']:.0%} / long {inp['lt_rate']:.0%}")
    print()
    for key, label in (
        ("path_a_withdrawals", "A: portfolio pays tuition"),
        ("path_a_sequence_stress", "A: same, crash right before school"),
        ("path_b_compound", "B: tuition paid elsewhere, untouched"),
    ):
        row = payload[key]
        status = "RUIN" if row["ruin"] else fmt_money(row["terminal_after_tax"])
        print(f"  {label}")
        print(
            f"    pre-tax end {fmt_money(row['terminal_pretax']):>12}   "
            f"after-tax end {status:>12}   taxes paid {fmt_money(row['taxes_paid'])}"
        )
    print()
    gate = payload["gate"]
    print(
        "  GATE "
        + ("PASS" if gate["pass"] else "REJECT")
        + f"   (35% CAGR {gate['cagr_ok']}, 30% DD {gate['dd_ok']}, "
        f"school funded {gate['path_a_funds_school']})"
    )
    twin = payload.get("twin_reconciliation")
    if twin is not None:
        print(
            f"  TWIN pre_untaxed {fmt_money(twin['pre_untaxed_terminal'])} "
            f"- compounded tax {fmt_money(twin['compounded_tax'])} = "
            f"{fmt_money(twin['post_implied'])} vs post {fmt_money(twin['post_actual'])}"
        )
        print(
            f"  RECONCILE gap {twin['gap_pct']:.4%} "
            f"({'OK' if twin['reconciled_le_1pct'] else 'FAIL >1%'})"
        )
    required = payload.get("required_cagr_for_100k_left")
    if required is None:
        print("  REQUIRED CAGR: above 300% - the plan cannot work on this tax path")
    else:
        print(
            f"  REQUIRED CAGR to fund school and leave $100k after tax: "
            f"{required:.1%}"
        )


def selftest() -> int:
    # 35% for 3.5 years is ~2.87x before tax.
    value = 100_000 * (1.35**3.5)
    assert 280_000 < value < 295_000, value
    r = simulate(
        cagr=0.35,
        max_dd=0.30,
        st_rate=0.0,
        lt_rate=0.0,
        turnover=0.0,
        withdrawals=True,
    )
    assert not r.ruin, r
    assert r.withdrawals_net == 400_000, r.withdrawals_net
    r2 = simulate(
        cagr=0.10,
        max_dd=0.30,
        st_rate=0.0,
        lt_rate=0.0,
        turnover=0.0,
        withdrawals=True,
    )
    assert r2.ruin, "10% should not fund 400k of withdrawals"
    taxed = simulate(
        cagr=0.35,
        max_dd=0.30,
        st_rate=0.37,
        lt_rate=0.20,
        turnover=0.5,
        withdrawals=True,
    )
    assert taxed.terminal_after_tax < r.terminal_after_tax
    # Regression guard for the basis bug: at turnover >= 1 the old code added
    # the raw gain to basis and understated tax; the repaired after-tax Path B
    # at 22.82% / 1.5x is 298,448.46, not 320,760.49.
    fixed = score(
        cagr=0.2282,
        max_dd=0.4379,
        st_rate=DEFAULT_ST_RATE,
        lt_rate=DEFAULT_LT_RATE,
        turnover=1.5,
        start_equity=START_EQUITY,
    )
    assert abs(fixed["path_b_compound"]["terminal_after_tax"] - 298_448.46) < 1.0, fixed[
        "path_b_compound"
    ]
    assert fixed["twin_reconciliation"]["reconciled_le_1pct"], fixed["twin_reconciliation"]
    print("selftest OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cagr", type=float)
    parser.add_argument("--max-dd", type=float)
    parser.add_argument("--st-rate", type=float, default=DEFAULT_ST_RATE)
    parser.add_argument("--lt-rate", type=float, default=DEFAULT_LT_RATE)
    parser.add_argument("--turnover", type=float, default=DEFAULT_TURNOVER)
    parser.add_argument("--start-equity", type=float, default=START_EQUITY)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--twin",
        action="store_true",
        help="include the twin untaxed ledger reconciliation (always computed)",
    )
    parser.add_argument(
        "--sweep",
        action="store_true",
        help="run the turnover 0/0.5/1/1.5/4 reconciliation grid and exit",
    )
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if args.sweep:
        if args.cagr is None or args.max_dd is None:
            parser.error("--sweep needs --cagr and --max-dd")
        # Known outputs from the pre-repair scorer (bug: basis += gain).
        notional = {1.5: 320_760.49, 4.0: 297_062.64}
        rows = []
        for t in (0.0, 0.5, 1.0, 1.5, 4.0):
            p = score(
                cagr=args.cagr,
                max_dd=args.max_dd,
                st_rate=args.st_rate,
                lt_rate=args.lt_rate,
                turnover=t,
                start_equity=args.start_equity,
            )
            rows.append(
                {
                    "turnover": t,
                    "path_b_after_tax": p["path_b_compound"]["terminal_after_tax"],
                    "compounded_tax": p["twin_reconciliation"]["compounded_tax"],
                    "reconcile_gap_pct": p["twin_reconciliation"]["gap_pct"],
                    "reconciled": p["twin_reconciliation"]["reconciled_le_1pct"],
                    "required_cagr": p["required_cagr_for_100k_left"],
                    "old_buggy_after_tax": notional.get(t),
                    "overstatement_vs_buggy": (
                        round(notional[t] - p["path_b_compound"]["terminal_after_tax"], 2)
                        if t in notional
                        else None
                    ),
                }
            )
        print(json.dumps(rows, indent=2))
        return 0
    if args.cagr is None or args.max_dd is None:
        parser.error("--cagr and --max-dd are required (or use --selftest)")
    if args.max_dd < 0:
        parser.error("--max-dd must be a positive magnitude")
    payload = score(
        cagr=args.cagr,
        max_dd=args.max_dd,
        st_rate=args.st_rate,
        lt_rate=args.lt_rate,
        turnover=args.turnover,
        start_equity=args.start_equity,
    )
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        report(payload)
    return 0 if payload["gate"]["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
