"""Value + Quality long-short sleeve from SEC XBRL, strictly point-in-time.

Signal (Asness-Moskowitz-Pedersen 2013 / Novy-Marx 2013):
    EBIT_EV = OperatingIncomeLoss_TTM / (mcap + long-term debt - cash)
    GP_A    = (Revenues_TTM - COGS_TTM) / Assets
    B_M     = StockholdersEquity / mcap
Cross-sectional z-scores, equal-weight composite, dollar-neutral top-20 /
bottom-20, monthly (21-session) rebalance, 2.5bp per side.

Every fundamental is gated on its `filed` date, so nothing is visible before
it was public.  Membership filter is the same dated S&P file the V8 audit uses.

Run:  python -B tools/loop/val_qual.py
"""
import glob
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
import ens_final as EF
from honest_ladder import survival

FUND = os.path.join(V8.ROOT, "data", "sec", "fund")
REBAL = 21
TOP = 20
COST_BPS = 2.5
MARGIN = 0.015


# ---------------------------------------------------------------- fundamentals
def load_fund():
    out = {}
    for p in glob.glob(os.path.join(FUND, "*.json")):
        with open(p) as f:
            d = json.load(f)
        out[d["ticker"]] = d["concepts"]
    return out


def _q(rows, asof):
    """Quarterly flow rows filed on or before asof, earliest filing per period."""
    best = {}
    for r in rows:
        if not r.get("start") or not r.get("filed") or r["filed"] > asof:
            continue
        d = (pd.Timestamp(r["end"]) - pd.Timestamp(r["start"])).days
        if not (70 <= d <= 110):
            continue
        k = r["end"]
        if k not in best or r["filed"] < best[k]["filed"]:
            best[k] = r
    return sorted(best.values(), key=lambda x: x["end"])


def ttm(rows, asof):
    q = _q(rows, asof)
    if len(q) < 4:
        return None
    last4 = q[-4:]
    span = (pd.Timestamp(last4[-1]["end"]) - pd.Timestamp(last4[0]["start"])).days
    if not (300 <= span <= 400):
        return None
    return float(sum(r["val"] for r in last4))


def level(rows, asof):
    """Latest instantaneous value filed on or before asof."""
    best = None
    for r in rows:
        if not r.get("filed") or r["filed"] > asof or r["end"] > asof:
            continue
        if best is None or r["end"] > best["end"] or (
                r["end"] == best["end"] and r["filed"] < best["filed"]):
            best = r
    return None if best is None else float(best["val"])


def first_of(concepts, names, fn, asof):
    for n in names:
        rows = concepts.get(n)
        if not rows:
            continue
        v = fn(rows, asof)
        if v is not None:
            return v
    return None


def shares_of(concepts, asof):
    v = first_of(concepts, ["EntityCommonStockSharesOutstanding"], level, asof)
    if v:
        return v
    q = _q(concepts.get("WeightedAverageNumberOfDilutedSharesOutstanding", []), asof)
    return float(q[-1]["val"]) if q else None


def raw_ratios(concepts, price, asof):
    sh = shares_of(concepts, asof)
    if not sh or not price or price <= 0:
        return None
    mcap = price * sh
    ebit = first_of(concepts, ["OperatingIncomeLoss"], ttm, asof)
    rev = first_of(concepts, ["Revenues",
                              "RevenueFromContractWithCustomerExcludingAssessedTax"], ttm, asof)
    cogs = first_of(concepts, ["CostOfGoodsAndServicesSold", "CostOfRevenue"], ttm, asof)
    assets = first_of(concepts, ["Assets"], level, asof)
    eq = first_of(concepts, ["StockholdersEquity",
                             "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
                  level, asof)
    ltd = first_of(concepts, ["LongTermDebtNoncurrent", "LongTermDebt"], level, asof) or 0.0
    cash = first_of(concepts, ["CashAndCashEquivalentsAtCarryingValue"], level, asof) or 0.0
    ev = mcap + ltd - cash
    out = {}
    if ebit is not None and ev > 0:
        out["ebit_ev"] = ebit / ev
    if rev is not None and cogs is not None and assets and assets > 0:
        out["gp_a"] = (rev - cogs) / assets
    if eq is not None and mcap > 0:
        out["b_m"] = eq / mcap
    return out or None


# --------------------------------------------------------------------- signal
def zscore(s):
    s = s.astype(float)
    lo, hi = s.quantile(0.01), s.quantile(0.99)
    s = s.clip(lo, hi)
    sd = s.std(ddof=0)
    if not sd or not np.isfinite(sd):
        return None
    return (s - s.mean()) / sd


def score_at(C, member, fund, d):
    asof = d.strftime("%Y-%m-%d")
    px = C.loc[d]
    rows = {}
    for t in C.columns:
        if not member.at[d, t] or not np.isfinite(px.get(t, np.nan)):
            continue
        c = fund.get(t)
        if not c:
            continue
        r = raw_ratios(c, float(px[t]), asof)
        if r:
            rows[t] = r
    if len(rows) < 60:
        return None
    df = pd.DataFrame(rows).T
    parts = []
    for col in ("ebit_ev", "gp_a", "b_m"):
        if col in df:
            z = zscore(df[col].dropna())
            if z is not None:
                parts.append(z)
    if not parts:
        return None
    comp = pd.concat(parts, axis=1).mean(axis=1, skipna=True)
    return comp.dropna()


# ------------------------------------------------------------------- backtest
def sleeve(C, member, fund, start, end):
    idx = C.index
    ret = C.pct_change()
    days = idx[(idx >= pd.Timestamp(start)) & (idx <= pd.Timestamp(end))]
    rebals = list(days[::REBAL])
    w = {}
    out = pd.Series(0.0, index=days)
    cost = pd.Series(0.0, index=days)
    hist = []
    for k, d in enumerate(rebals):
        sc = score_at(C, member, fund, d)
        if sc is None or len(sc) < 2 * TOP:
            continue
        longs = list(sc.nlargest(TOP).index)
        shorts = list(sc.nsmallest(TOP).index)
        tgt = {t: 1.0 / (2 * TOP) for t in longs}
        tgt.update({t: -1.0 / (2 * TOP) for t in shorts})
        turn = sum(abs(tgt.get(t, 0.0) - w.get(t, 0.0))
                   for t in set(tgt) | set(w))
        cost.at[d] = turn * COST_BPS / 1e4
        w = tgt
        hist.append((d, len(sc), turn))
        nxt = rebals[k + 1] if k + 1 < len(rebals) else days[-1]
        hold = days[(days > d) & (days <= nxt)]
        for t in hold:
            r = ret.loc[t]
            out.at[t] = sum(wt * r.get(nm, 0.0) for nm, wt in w.items()
                            if np.isfinite(r.get(nm, np.nan)))
    out = out - cost
    return out, hist


def stats(r, label):
    eq = (1.0 + r).cumprod()
    m = V8.metrics(eq, label)
    return m


def main():
    fund = load_fund()
    print(f"fundamental files: {len(fund)}")
    C, H, L, V = V8.load_panel()
    member = V8.load_membership(C.index, C.columns)

    r_val, hist = sleeve(C, member, fund, V8.START, V8.END)
    r_val = r_val[r_val.index >= pd.Timestamp(V8.START)]
    print(f"rebalances: {len(hist)}  avg names scored: "
          f"{np.mean([h[1] for h in hist]):.0f}  avg turnover: "
          f"{np.mean([h[2] for h in hist]):.2f}")

    m = stats(r_val, "val_qual")
    print("standalone: cagr %.2f%%  sharpe %.3f  maxdd %.1f%%  vol %.1f%%" % (
        m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100, m["vol"] * 100))

    eq8, info8 = EF.final_curve()
    r8 = V8.sample_returns(eq8)
    common = r8.index.intersection(r_val.index)
    r8, rv = r8.loc[common], r_val.loc[common]
    corr = float(np.corrcoef(r8, rv)[0, 1])
    print(f"corr with V8: {corr:+.3f}")

    print("\n%-22s %7s %7s %7s %7s" % ("blend", "cagr", "sharpe", "maxdd", "vol"))
    rows = []
    for w8, wv in ((1.00, 0.25), (0.90, 0.35), (0.80, 0.45)):
        gross = w8 + wv
        drag = max(0.0, gross - 1.0) * MARGIN / 252.0
        rb = w8 * r8 + wv * rv - drag
        mb = stats(rb, "blend")
        rows.append((f"{w8:.2f}v8+{wv:.2f}val", mb))
        print("%-22s %6.2f%% %7.3f %6.1f%% %6.1f%%" % (
            f"{w8:.2f}v8+{wv:.2f}val", mb["cagr"] * 100, mb["sharpe"],
            mb["max_dd"] * 100, mb["vol"] * 100))

    base = stats(r8, "v8")
    print("%-22s %6.2f%% %7.3f %6.1f%% %6.1f%%" % (
        "v8 alone", base["cagr"] * 100, base["sharpe"],
        base["max_dd"] * 100, base["vol"] * 100))

    print("\nsub-periods (sharpe)")
    for a, b in (("2017-01-03", "2020-12-31"), ("2021-01-01", "2025-12-30")):
        s8 = stats(r8.loc[a:b], "x")["sharpe"]
        sv = stats(rv.loc[a:b], "x")["sharpe"]
        sb = stats((1.00 * r8 + 0.25 * rv).loc[a:b], "x")["sharpe"]
        print(f"  {a}..{b}  v8 {s8:.3f}  val {sv:.3f}  blend {sb:.3f}")

    print("\nkill gates")
    print(f"  corr <= -0.15        : {corr:+.3f}  {'PASS' if corr <= -0.15 else 'FAIL'}")
    print(f"  standalone >= 0.30   : {m['sharpe']:.3f}  "
          f"{'PASS' if m['sharpe'] >= 0.30 else 'FAIL'}")
    best = max(rows, key=lambda x: x[1]["sharpe"])
    print(f"  best blend beats v8  : {best[1]['sharpe']:.3f} vs {base['sharpe']:.3f}  "
          f"{'PASS' if best[1]['sharpe'] > base['sharpe'] else 'FAIL'}")

    out = dict(
        standalone={k: round(float(m[k]), 4) for k in ("cagr", "sharpe", "max_dd", "vol")},
        v8={k: round(float(base[k]), 4) for k in ("cagr", "sharpe", "max_dd", "vol")},
        corr=round(float(corr), 4),
        blends={name: {k: round(float(v[k]), 4) for k in ("cagr", "sharpe", "max_dd", "vol")}
                for name, v in rows},
        rebalances=len(hist),
        avg_names=round(float(np.mean([h[1] for h in hist])), 1),
        avg_turnover=round(float(np.mean([h[2] for h in hist])), 4),
        gates=dict(corr_ok=bool(corr <= -0.15), standalone_ok=bool(m["sharpe"] >= 0.30),
                   blend_beats_v8=bool(best[1]["sharpe"] > base["sharpe"])))
    p = os.path.join(V8.ROOT, "results", "val_qual.json")
    with open(p, "w") as f:
        json.dump(out, f, indent=1)
    print("\nwrote", p)


if __name__ == "__main__":
    main()
