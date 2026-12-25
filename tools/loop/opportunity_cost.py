"""Item 1 — opportunity-cost report for the V8 headline book.

Answers the question the flat stretches raise: when the book is flat or
underwater, what did the alternatives do over the same window?  Every number
is computed from the tracked headline series (``results/headline4_returns.csv``)
and the same benchmark helpers the rest of the program uses, so the report is
reproducible from a clean checkout.

Definitions (also written into the JSON and the markdown):

* flat month      — a calendar month whose return is between -3% and +3%
* underwater      — equity below its prior high-water mark
* underwater stretch — peak -> recovery, measured in sessions
* time in cash    — mean of max(0, 1 - leverage): the share of NAV not invested
* defensive session — leverage below 1.0x
* opportunity cost — what a benchmark earned over the same window

Outputs ``results/opportunity_cost.json`` and ``results/OPPORTUNITY_COST.md``.
The app reads the published copy in ``trading/services/v8_opportunity.py``.
"""

from __future__ import annotations

import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import headline_book as HB  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(HERE))
RESULTS = os.path.join(ROOT, "results")
PATHS = os.path.join(RESULTS, "flat_paths.csv")
DIAG = os.path.join(RESULTS, "flat_diag.json")
OUT_JSON = os.path.join(RESULTS, "opportunity_cost.json")
OUT_MD = os.path.join(RESULTS, "OPPORTUNITY_COST.md")

BENCHMARKS = ("SPY", "QQQ", "T-bills", "60/40")
WINDOWS = ((63, "3m"), (126, "6m"), (252, "12m"))

DEFINITIONS = {
    "flat_month": "calendar-month return between -3% and +3%",
    "underwater": "equity below its prior high-water mark",
    "underwater_stretch": "peak -> recovery, in sessions",
    "time_in_cash": "mean of max(0, 1 - leverage): the share of NAV not invested",
    "defensive_session": "leverage below 1.0x",
    "opportunity_cost": "what a benchmark earned over the same window",
}


def _pct(x: float) -> float:
    return round(float(x) * 100.0, 2)


def _series_stats(r: pd.Series) -> dict:
    r = r.dropna()
    eq = (1.0 + r).cumprod()
    dd = eq / eq.cummax() - 1.0
    s = HB.stats(r)
    return {
        "cagr": round(s["cagr"] * 100.0, 2),
        "sharpe": round(s["sharpe"], 4),
        "maxdd": round(s["max_dd"] * 100.0, 2),
        "vol": round(float(r.std() * np.sqrt(252.0)) * 100.0, 2),
        "time_underwater_pct": round(float((dd < 0).mean()) * 100.0, 1),
    }


def _rolling(r: pd.Series, w: int) -> pd.Series:
    return (1.0 + r).rolling(w).apply(np.prod, raw=True) - 1.0


def _window_return(r: pd.Series, end, w: int) -> float:
    """Total return of the ``w`` sessions ending at ``end`` (inclusive)."""
    pos = r.index.get_loc(end)
    seg = r.iloc[pos - w + 1 : pos + 1]
    return float((1.0 + seg).prod() - 1.0)


def _span_return(r: pd.Series, start, end) -> float:
    seg = r.loc[start:end]
    return float((1.0 + seg).prod() - 1.0)


def _annualised(total: float, sessions: int) -> float:
    """Annualise a total return over ``sessions`` (252-session year)."""
    if sessions <= 0:
        return 0.0
    return float((1.0 + total) ** (252.0 / sessions) - 1.0)


def _episodes(r: pd.Series) -> list:
    return HB.underwater_episodes(r)


def build() -> dict:
    r = HB.cached()
    idx = r.index
    bench = {
        "SPY": HB.spy_returns(idx),
        "QQQ": HB.qqq_returns(idx),
        "T-bills": HB.tbill_returns(idx),
        "60/40": HB.sixty_forty(idx),
    }
    paths = pd.read_csv(PATHS, index_col=0, parse_dates=True)
    lev = paths["lev"].reindex(idx).astype(float)
    cash = (1.0 - lev).clip(lower=0.0)

    out = {
        "n": int(len(r)),
        "start": str(idx[0].date()),
        "end": str(idx[-1].date()),
        "definitions": DEFINITIONS,
        "book": _series_stats(r),
        "benchmarks": {name: _series_stats(s) for name, s in bench.items()},
    }

    # --- worst rolling 3/6/12m, with the same-window benchmark returns ------
    worst = {}
    for w, label in WINDOWS:
        rr = _rolling(r, w).dropna()
        end = rr.idxmin()
        row = {
            "min": _pct(rr.min()),
            "min_date": str(end.date()),
            "p10": _pct(rr.quantile(0.10)),
            "median": _pct(rr.median()),
            "frac_neg": round(float((rr < 0).mean()) * 100.0, 1),
            "frac_lt5": round(float((rr < 0.05).mean()) * 100.0, 1),
            "same_window": {
                name: _pct(_window_return(s, end, w)) for name, s in bench.items()
            },
        }
        worst[label] = row
    out["worst_rolling"] = worst

    # --- longest underwater stretches, with the benchmark over the same span -
    eps = sorted(_episodes(r), key=lambda e: -e["sessions"])[:5]
    longest = []
    for e in eps:
        end = e["recovered"] or str(idx[-1].date())
        longest.append(
            {
                **e,
                "same_window": {
                    name: _pct(_span_return(s, e["peak"], end))
                    for name, s in bench.items()
                },
            }
        )
    out["longest_underwater"] = longest
    out["underwater_episodes"] = len(_episodes(r))

    # --- time in cash / defensive exposure -----------------------------------
    out["time_in_cash"] = {
        "mean_lev": round(float(lev.mean()), 3),
        "median_lev": round(float(lev.median()), 3),
        "mean_cash_weight": round(float(cash.mean()), 3),
        "cash_weight_pct": round(float(cash.mean()) * 100.0, 1),
        "lev_lt_1_pct": round(float((lev < 1.0).mean()) * 100.0, 1),
        "lev_lt_half_pct": round(float((lev < 0.5).mean()) * 100.0, 1),
        "lev_zero_pct": round(float((lev <= 1e-9).mean()) * 100.0, 1),
        "lev_gt_25_pct": round(float((lev > 2.5).mean()) * 100.0, 1),
    }

    # --- the published flat windows, with every benchmark --------------------
    flat_windows = []
    if os.path.exists(DIAG):
        with open(DIAG, "r", encoding="utf-8") as fh:
            diag = json.load(fh)
        for row in diag:
            start, end = row["window"].split("..")
            seg = r.loc[start:end]
            sessions = int(row["sessions"])
            totals = {
                "book": float((1.0 + seg).prod() - 1.0),
                "spy": _span_return(bench["SPY"], start, end),
                "qqq": _span_return(bench["QQQ"], start, end),
                "t_bills": _span_return(bench["T-bills"], start, end),
                "sixty_forty": _span_return(bench["60/40"], start, end),
            }
            flat_windows.append(
                {
                    "window": row["window"],
                    "sessions": sessions,
                    # Annualised, to match the published flat-window table.
                    **{
                        key: _pct(_annualised(value, sessions))
                        for key, value in totals.items()
                    },
                    "total": {key: _pct(value) for key, value in totals.items()},
                    "lev_mean": row["lev_mean"],
                    "lev_lt_1": row["lev_lt1"],
                    "note": row.get("note", ""),
                }
            )
    out["flat_windows"] = flat_windows

    # --- monthly shape --------------------------------------------------------
    monthly = (1.0 + r).resample("ME").prod() - 1.0
    out["monthly"] = {
        "months": int(len(monthly)),
        "negative": int((monthly < 0).sum()),
        "flat": int((monthly.abs() < 0.03).sum()),
        "worst": _pct(monthly.min()),
        "worst_month": str(monthly.idxmin().strftime("%Y-%m")),
        "best": _pct(monthly.max()),
        "best_month": str(monthly.idxmax().strftime("%Y-%m")),
    }
    return out


def _md(d: dict) -> str:
    b = d["book"]
    lines = [
        "# Opportunity cost — the V8 headline book",
        "",
        f"{d['n']} sessions, {d['start']}..{d['end']}.  Headline book: "
        f"{b['cagr']}% CAGR, Sharpe {b['sharpe']}, maxDD {b['maxdd']}%, "
        f"vol {b['vol']}%.",
        "",
        "## Definitions",
        "",
    ]
    for k, v in d["definitions"].items():
        lines.append(f"- **{k}** — {v}")
    lines += [
        "",
        "## The book against the alternatives, same window",
        "",
        "| series | CAGR | Sharpe | maxDD | vol | time underwater |",
        "|---|---|---|---|---|---|",
    ]
    for name, s in [("V8 headline", b)] + list(d["benchmarks"].items()):
        lines.append(
            f"| {name} | {s['cagr']}% | {s['sharpe']} | {s['maxdd']}% | "
            f"{s['vol']}% | {s['time_underwater_pct']}% |"
        )
    lines += [
        "",
        "## Worst rolling windows, and what the alternatives did",
        "",
        "| window | worst | date | SPY | QQQ | T-bills | 60/40 |",
        "|---|---|---|---|---|---|---|",
    ]
    for label in ("3m", "6m", "12m"):
        w = d["worst_rolling"][label]
        sw = w["same_window"]
        lines.append(
            f"| {label} | {w['min']}% | {w['min_date']} | {sw['SPY']}% | "
            f"{sw['QQQ']}% | {sw['T-bills']}% | {sw['60/40']}% |"
        )
    lines += [
        "",
        "## Longest underwater stretches",
        "",
        "| peak | trough | recovered | depth | sessions | SPY | QQQ | T-bills | 60/40 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for e in d["longest_underwater"]:
        sw = e["same_window"]
        lines.append(
            f"| {e['peak']} | {e['trough']} | {e['recovered'] or 'open'} | "
            f"{e['depth']}% | {e['sessions']} | {sw['SPY']}% | {sw['QQQ']}% | "
            f"{sw['T-bills']}% | {sw['60/40']}% |"
        )
    t = d["time_in_cash"]
    lines += [
        "",
        "## Time in cash / defensive exposure",
        "",
        f"- mean leverage {t['mean_lev']}x, median {t['median_lev']}x",
        f"- mean cash weight {t['cash_weight_pct']}% of NAV",
        f"- leverage below 1.0x in {t['lev_lt_1_pct']}% of sessions, "
        f"below 0.5x in {t['lev_lt_half_pct']}%, zero in {t['lev_zero_pct']}%",
        f"- leverage above 2.5x in {t['lev_gt_25_pct']}% of sessions",
        "",
        "## The flat windows, with every benchmark (annualised)",
        "",
        "| window | sessions | book | SPY | QQQ | T-bills | 60/40 | avg lev |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for w in d["flat_windows"]:
        lines.append(
            f"| {w['window']} | {w['sessions']} | {w['book']}% | {w['spy']}% | "
            f"{w['qqq']}% | {w['t_bills']}% | {w['sixty_forty']}% | "
            f"{w['lev_mean']}x |"
        )
    m = d["monthly"]
    lines += [
        "",
        "## Monthly shape",
        "",
        f"{m['months']} months: {m['negative']} negative, {m['flat']} flat "
        f"(|return| < 3%). Worst {m['worst']}% ({m['worst_month']}), best "
        f"{m['best']}% ({m['best_month']}).",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    data = build()
    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    with open(OUT_MD, "w", encoding="utf-8") as fh:
        fh.write(_md(data))
    print(json.dumps(data["book"]))
    print(json.dumps(data["time_in_cash"]))
    for label in ("3m", "6m", "12m"):
        w = data["worst_rolling"][label]
        print(label, w["min"], w["min_date"], w["same_window"])
    for w in data["flat_windows"]:
        print(w["window"], w["book"], w["spy"], w["qqq"], w["t_bills"], w["sixty_forty"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
