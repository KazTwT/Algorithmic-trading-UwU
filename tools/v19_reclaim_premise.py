#!/usr/bin/env python3
"""V19 Reclaim premise test (event/flow lane, build gate).

Question this answers, and nothing else: does an as-filed issuer-repurchase
signal have *cross-sectional* forward-return power net of the data we actually
have, or is the whole buyback/HELIX/Reclaim lineage beta and survivorship?

This is deliberately NOT a portfolio engine and NOT promotion evidence. It is
the falsifier-first premise test the council asked for:

  signal  S_i = trailing annual PaymentsForRepurchaseOfCommonStock_i / ADV252_i
                  (ADV = trailing 252-session mean of close * volume)
  universe  the 69-name current-survivor snapshot (survivorship-biased)
  join      point-in-time: only facts with SEC `accepted` date <= decision date
  horizon   forward ~21 sessions, close-to-close (exploratory; next-open fills
            belong to the Stage-B runner, not this premise screen)
  metric    monthly cross-sectional Spearman IC and top-minus-bottom tercile
            long/short mean, with a plain t-stat

Keep gate (pre-registered, frozen): net long/short t >= 2.58 AND gross spread
>= 12%/yr. Anything less kills the repurchase mechanism; the +x% always-long
arm is the equity-beta/survivorship control, not evidence of alpha.

Data is streamed from the restored SEC FSDS panel. No downloads.

  python tools/v19_reclaim_premise.py \
      --panel data/sec_fundamentals/panel.csv.gz \
      --stocks-dir /tmp/v19_stocks --json

The committed stock snapshot lives at
`origin/loop/v11-stocks:data/yahoo_stocks` (69 CSVs); point --stocks-dir at a
checkout of it for exact reproduction.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

# ticker -> SEC CIK, derived deterministically from the FSDS `name` field.
# CVX/PLD/TSLA have no PaymentsForRepurchase rows in the restored panel.
TICKER_CIK = {
    "AAPL": "320193", "ABBV": "1551152", "ACN": "1143908", "ADBE": "796343",
    "AMAT": "6951", "AMD": "2488", "AMT": "1053507", "AMZN": "1018724",
    "AVGO": "1649338", "AXP": "4962", "BA": "12927", "BAC": "70858",
    "BLK": "1364742", "CAT": "18230", "CMCSA": "1166691", "COP": "1163165",
    "COST": "909832", "CRM": "1108524", "CSCO": "858877", "CVX": "93410",
    "DE": "315189", "DIS": "1744489", "DUK": "1326160", "GE": "40545",
    "GOOGL": "1652044", "GS": "886982", "HD": "354950", "HON": "773840",
    "IBM": "51143", "INTU": "896878", "JNJ": "200406", "JPM": "19617",
    "KO": "21344", "LIN": "1707925", "LLY": "59478", "LRCX": "707549",
    "MA": "1141391", "MCD": "63908", "MDLZ": "1103982", "META": "1326801",
    "MRK": "310158", "MS": "895421", "MSFT": "789019", "MU": "723125",
    "NEE": "753308", "NFLX": "1065280", "NKE": "320187", "NOW": "1373715",
    "NVDA": "1045810", "ORCL": "1341439", "PEP": "77476", "PFE": "78003",
    "PG": "80424", "PLD": "899881", "PYPL": "1633917", "QCOM": "804328",
    "SBUX": "829224", "SO": "92122", "T": "732717", "TMO": "97745",
    "TSLA": "1318605", "TXN": "97476", "UBER": "1821329", "UNH": "731766",
    "UPS": "1090727", "V": "1403161", "VZ": "732712", "WMT": "104169",
    "XOM": "34088",
}


def load_facts(panel: Path, wanted: set[str], strict_pit: bool = False):
    """Annual (qtrs=4) repurchase facts.

    Legacy mode (strict_pit=False): mode-collapse per (cik, period) and stamp the
    *earliest* accepted date. That is NOT lookahead-free: the modal value can be
    a later 10-K/A restatement carrying an early accepted date.

    strict_pit=True: keep every filing, dedupe on (accepted, period, value) and
    sort by accepted. The query loop then picks the most recent filing with
    accepted <= t, i.e. exactly what was public that day (no restatement leak).
    """
    rows: dict[str, list[tuple[str, str, float]]] = defaultdict(list)
    seen: dict[str, set] = defaultdict(set)
    op = gzip.open if panel.suffix == ".gz" else open
    with op(panel, "rt", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["tag"] != "PaymentsForRepurchaseOfCommonStock":
                continue
            cik = row["cik"]
            if cik not in wanted or row["qtrs"] != "4":
                continue
            try:
                val = float(row["value"])
            except (TypeError, ValueError):
                continue
            if val <= 0:
                continue
            acc = row["accepted"][:10]
            key = (acc, row["period"], round(val, 0))
            if key in seen[cik]:
                continue
            seen[cik].add(key)
            rows[cik].append((acc, row["period"], val))
    if strict_pit:
        facts = rows
        for cik in facts:
            facts[cik].sort()
        return facts

    raw: dict[tuple[str, str], Counter] = defaultdict(Counter)
    accepted: dict[tuple[str, str], str] = {}
    for cik, lst in rows.items():
        for acc, period, val in lst:
            key = (cik, period)
            raw[key][round(val, 0)] += 1
            if key not in accepted or acc < accepted[key]:
                accepted[key] = acc
    facts = defaultdict(list)
    for (cik, period), counts in raw.items():
        val, _ = counts.most_common(1)[0]
        facts[cik].append((accepted[(cik, period)], period, val))
    for cik in facts:
        facts[cik].sort()
    return facts


def load_prices(stocks_dir: Path):
    """date, open, high, low, close, VOLUME, adjclose (header is mislabelled)."""
    prices: dict[str, list[tuple[str, float, float, float]]] = {}
    for tk in TICKER_CIK:
        path = stocks_dir / f"{tk}.csv"
        if not path.exists():
            continue
        rows = []
        with path.open(newline="") as fh:
            rd = csv.reader(fh)
            next(rd, None)
            for parts in rd:
                if len(parts) < 7:
                    continue
                try:
                    rows.append((parts[0], float(parts[1]), float(parts[4]),
                                 float(parts[5])))
                except ValueError:
                    continue
        rows.sort()
        if rows:
            prices[tk] = rows
    return prices


def ranks(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    out = [0] * len(vals)
    for pos, i in enumerate(order):
        out[i] = pos + 1
    return out


def spearman(x, y):
    rx, ry = ranks(x), ranks(y)
    n = len(x)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((rx[i] - mx) * (ry[i] - my) for i in range(n))
    dx = sum((rx[i] - mx) ** 2 for i in range(n))
    dy = sum((ry[i] - my) ** 2 for i in range(n))
    den = math.sqrt(dx * dy)
    return num / den if den else 0.0


def tstat(vals):
    n = len(vals)
    if n < 2:
        return 0.0
    sd = statistics.pstdev(vals)
    return (sum(vals) / n) / (sd / math.sqrt(n)) if sd else 0.0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default="data/sec_fundamentals/panel.csv.gz")
    ap.add_argument("--stocks-dir", default="/tmp/v19_stocks")
    ap.add_argument("--horizon", type=int, default=21)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict-pit", action="store_true",
                    help="select the latest filing with accepted<=t (no global-mode collapse)")
    args = ap.parse_args(argv)

    panel = Path(args.panel)
    if not panel.exists():
        print(json.dumps({"status": "DATA_BLOCKED", "panel": str(panel)}))
        return 1
    facts = load_facts(panel, set(TICKER_CIK.values()), args.strict_pit)
    prices = load_prices(Path(args.stocks_dir))
    if not prices:
        print(json.dumps({"status": "DATA_BLOCKED",
                          "stocks_dir": args.stocks_dir}))
        return 1

    cal = [r[0] for r in prices["AAPL"]]
    idx = {tk: {r[0]: i for i, r in enumerate(rows)}
           for tk, rows in prices.items()}
    month_ends = [i - 1 for i in range(1, len(cal))
                  if cal[i][:7] != cal[i - 1][:7]]

    ics, ls, longs, used = [], [], [], []
    for mi in month_ends:
        tdate = cal[mi]
        fi = mi + args.horizon
        if fi >= len(cal):
            continue
        fdate = cal[fi]
        cross = []
        for tk, cik in TICKER_CIK.items():
            if tk not in prices or tdate not in idx[tk] or fdate not in idx[tk]:
                continue
            rows = prices[tk]
            di, dfo = idx[tk][tdate], idx[tk][fdate]
            if di < 60:
                continue
            val = None
            for acc, _period, v in facts.get(cik, []):
                if acc <= tdate:
                    val = v
                else:
                    break
            if not val:
                continue
            window = rows[max(0, di - 252):di]
            if not window:
                continue
            adv = sum(r[2] * r[3] for r in window) / len(window)
            if adv <= 0:
                continue
            c0, c1 = rows[di][2], rows[dfo][2]
            if c0 <= 0:
                continue
            cross.append((val / adv, c1 / c0 - 1.0))
        if len(cross) < 8:
            continue
        s = [c[0] for c in cross]
        r = [c[1] for c in cross]
        ics.append(spearman(s, r))
        longs.append(sum(r) / len(r))
        order = sorted(range(len(s)), key=lambda i: s[i])
        k = max(1, len(s) // 3)
        ls.append(sum(r[i] for i in order[-k:]) / k
                   - sum(r[i] for i in order[:k]) / k)
        used.append(tdate)

    def summ(v, ann):
        if not v:
            return {"n": 0}
        m = sum(v) / len(v)
        return {"n": len(v), "mean": m,
                "annualized": m * 12 if ann else None,
                "t": tstat(v),
                "pct_positive": sum(1 for x in v if x > 0) / len(v)}

    ic = summ(ics, False)
    ls_s = summ(ls, True)
    lg = summ(longs, True)
    keep = (ls_s.get("t", 0) >= 2.58
            and (ls_s.get("annualized") or 0) >= 0.12)
    out = {
        "status": "MEASURED",
        "survivorship_biased": True,
        "promotable": False,
        "note": ("Exploratory premise screen on the 69-name survivor snapshot; "
                 "close-to-close horizon; not a portfolio and not promotion."),
        "window": [used[0], used[-1]] if used else None,
        "months": len(used),
        "horizon_sessions": args.horizon,
        "ic": ic,
        "long_short": ls_s,
        "always_long_control": lg,
        "keep_gate": {"t_min": 2.58, "gross_spread_min": 0.12},
        "verdict": "KEEP" if keep else "KILL",
    }
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(f"months={out['months']} window={out['window']}")
        print(f"IC mean={ic['mean']:.4f} t={ic['t']:.2f}")
        print(f"LS {ls_s['mean']*100:.3f}%/mo ~{ls_s['annualized']*100:.2f}%/yr "
              f"t={ls_s['t']:.2f}")
        print(f"always-long {lg['mean']*100:.3f}%/mo "
              f"~{lg['annualized']*100:.2f}%/yr t={lg['t']:.2f}")
        print(f"verdict={out['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
