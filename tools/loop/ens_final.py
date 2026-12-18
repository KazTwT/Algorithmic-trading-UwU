"""
Two last questions on the regime ensemble (the only live lead):

1. The ensemble emits a continuous gross in [floor, 1]. The binary filter's best
   floor was 0.5. Does the continuous version agree, or does it want to go deeper?
2. Survival is the real objective and it rose monotonically with vol target
   (45.6 -> 56.7 -> 63.0). MAX_LEV is 1.25 and gross is already ~113%, so how far
   can the vol target go before the leverage cap bites?

Use --single for the delivered V8 research configuration, with no file writes.
The original sweep writes results/ens_final.json.
"""
import argparse
import os
import sys
import json
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import make_comp
import edge_hunt as EH
from honest_ladder import survival

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "ens_final.json")
BEST = (1, 1, 1, 0, 0, 0)
TOP_N = 6
ALL8 = [100, 125, 150, 175, 200, 225, 250, 300]


def load_inputs():
    C, H, L, V = V8.load_panel()
    if (pd.Timestamp(V8.START) not in C.index or C.index[-1] != pd.Timestamp(V8.END)
            or C.index.get_loc(V8.START) < max(V8.WARMUP, max(ALL8) - 1)):
        raise ValueError("V8 requires both sample endpoints and full warmup")
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    member = V8.load_membership(C.index, C.columns)
    if not member.loc[V8.START:].any(axis=1).all():
        raise ValueError("No covered constituents on a required session")
    S = V8.build_signals(C, H, L, V, member)
    comp = make_comp(S["components"], BEST)
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]

    votes = []
    for n in ALL8:
        ma = spy.rolling(n).mean()
        votes.append((spy > ma).astype(float).where(ma.notna()))
    v = sum(votes) / float(len(votes))
    return (C, H, L, V, spy, None, member, comp, sma200, dvol, atrp, ret), v


def coverage(C, V):
    """Count reference sessions before intersecting with the available prices."""
    rows = []
    for ticker, symbol, span in V8.membership_intervals(C.index, C.columns):
        quoted = tradable = 0
        if symbol in C:
            valid = C[symbol].iloc[span].notna()
            quoted = int(valid.sum())
            tradable = int((valid & (V[symbol].iloc[span] > 0)).sum())
        days = span.stop - span.start
        rows.append((ticker, symbol if symbol in C else "", C.index[span.start].date(),
                     C.index[span.stop - 1].date(), days, quoted, tradable, days - tradable))
    return pd.DataFrame(rows, columns=["ticker", "price_symbol", "first_session", "last_session",
                                      "required", "quoted", "tradable", "missing"])


def final_curve():
    args, votes = load_inputs()
    eq, info = EH.engine(*args, top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N,
                         target_vol=0.50, regime_series=0.5 + 0.5 * votes)
    info["coverage"] = coverage(args[0].loc[V8.START:], args[3].loc[V8.START:])
    return eq, info


def single():
    eq, info = final_curve()
    audit = info["coverage"]
    r = V8.sample_returns(eq)
    success, median, p10 = survival(r)
    return dict(V8.metrics(eq, "V8 research / partial universe"),
                start=V8.START, end=str(eq.index[-1].date()), n_returns=len(r),
                member_days=int(audit.required.sum()), tradable_days=int(audit.tradable.sum()),
                tickers=int(audit.ticker.nunique()),
                covered=int(audit.loc[audit.tradable > 0, "ticker"].nunique()),
                rebalances=info["rebalances"], avg_gross=info["avg_gross"],
                avg_lev=info["avg_lev"], peak_lev=info["peak_lev"],
                over_cap_days=info["over_cap_days"], over_cap_fills=info["over_cap_fills"],
                over_name_fills=info["over_name_fills"], peak_fill_name=info["peak_fill_name"],
                turnover_per_rebal=info["turnover_per_rebal"],
                survival=success, median_final=median, p10_final=p10)


def main():
    args, v = load_inputs()

    def run(tv, floor):
        g = floor + (1.0 - floor) * v
        eq, info = EH.engine(*args,
                             top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N,
                             target_vol=tv, regime_series=g)
        m = V8.metrics(eq, "x")
        r = V8.sample_returns(eq)
        surv, med, p10 = survival(r)
        return dict(target_vol=tv, floor=floor, cagr=round(m["cagr"], 4),
                    sharpe=round(m["sharpe"], 4), max_dd=round(m["max_dd"], 4),
                    vol=round(m["vol"], 4), avg_gross=round(info["avg_gross"], 4),
                    survival=round(surv, 4), median_final=round(med, 0),
                    p10_final=round(p10, 0))

    out = {"floor_sweep": [], "vol_ladder": []}
    print("-- 1. ensemble floor, vol50 --")
    print("%-6s %7s %6s %7s %6s %7s %7s" % ("floor", "cagr", "sharpe", "maxdd", "vol", "gross", "surv"))
    for fl in (0.0, 0.25, 0.5, 0.75):
        r = run(0.50, fl)
        out["floor_sweep"].append(r)
        print("%-6.2f %6.2f%% %6.3f %6.1f%% %5.1f%% %6.1f%% %6.1f%%" % (
            fl, r["cagr"] * 100, r["sharpe"], r["max_dd"] * 100, r["vol"] * 100,
            r["avg_gross"] * 100, r["survival"] * 100))

    print("\n-- 2. vol ladder, ensemble floor 0.5 --")
    print("%-6s %7s %6s %7s %6s %7s %7s" % ("vol", "cagr", "sharpe", "maxdd", "vol", "gross", "surv"))
    for tv in (0.32, 0.40, 0.50, 0.55, 0.60, 0.65, 0.70):
        r = run(tv, 0.5)
        out["vol_ladder"].append(r)
        print("%-6.2f %6.2f%% %6.3f %6.1f%% %5.1f%% %6.1f%% %6.1f%%" % (
            tv, r["cagr"] * 100, r["sharpe"], r["max_dd"] * 100, r["vol"] * 100,
            r["avg_gross"] * 100, r["survival"] * 100))

    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print("\nwrote", OUT)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--single", action="store_true", help="Run the delivered configuration only")
    if parser.parse_args().single:
        print(json.dumps(single(), allow_nan=False))
    else:
        main()
