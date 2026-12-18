"""Cross-asset time-series momentum as an independent stream.

The 12 equity signals in sharpe_lab are all cross-sectional rankings of the same
price panel, so they are one bet (corr 0.78). This is a different bet: absolute
trend on 17 ETFs spanning equities, duration, credit, gold, silver, commodities,
REITs and the dollar. It asks "is this asset going up", not "is it going up more
than its peers", and it can be short.

The decisive number is the correlation of its daily returns to V8's, because
two streams of Sharpe S1 and S2 at correlation rho blend to
    S = (S1 + S2) / sqrt(2 + 2*rho)

Writes results/cross_asset.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8

ROOT = V8.ROOT
OUT = os.path.join(ROOT, "results", "cross_asset.json")
TS = os.path.join(ROOT, "data", "tsmom")

UNIVERSE = ["SPY", "QQQ", "IWM", "MDY", "EFA", "EEM", "EWJ", "TLT", "IEF",
            "LQD", "HYG", "GLD", "SLV", "DBC", "VNQ", "UUP"]
COST_BPS = 2.5
TARGET_VOL = 0.16
MAX_ASSET_LEV = 3.0


def load_etf(t):
    p = os.path.join(TS, f"{t}.csv")
    if not os.path.exists(p):
        return None
    df = pd.read_csv(p)
    raw = df["date"] if "date" in df.columns else df.iloc[:, 0]
    d = pd.to_datetime(raw, utc=True, errors="coerce")
    d = d.dt.tz_localize(None).dt.normalize()
    s = (df.assign(date=d).dropna(subset=["date"])
           .drop_duplicates("date").set_index("date")["close"].astype(float))
    return s.sort_index()


def metrics(eq, label):
    r = eq.pct_change().dropna()
    if len(r) < 120:
        return {"label": label, "n": int(len(r))}
    yrs = len(r) / 252.0
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1
    vol = r.std() * np.sqrt(252)
    sh = r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else 0.0
    dd = (eq / eq.cummax() - 1).min()
    return {"label": label, "n": int(len(r)), "cagr": float(cagr),
            "sharpe": float(sh), "dd": float(dd), "vol": float(vol)}


def build(px, horizons=(21, 63, 126, 252), volwin=60, rebal=5, target=TARGET_VOL):
    ret = px.pct_change()
    # multi-horizon absolute trend, averaged -> signal in [-1, 1]
    sig = sum(np.sign(px / px.shift(h) - 1.0) for h in horizons) / len(horizons)
    rv = ret.rolling(volwin).std() * np.sqrt(252)
    per_asset_vol = target / np.sqrt(len(px.columns))
    lev = (per_asset_vol / rv).clip(upper=MAX_ASSET_LEV)
    pos = (sig * lev).shift(1)                      # trade on yesterday's signal
    if rebal > 1:
        keep = pd.Series(np.arange(len(pos)) % rebal == 0, index=pos.index)
        pos = pos.where(keep, np.nan).ffill()
    gross = pos.abs().sum(axis=1)
    pr = (pos * ret).sum(axis=1)
    turn = (pos - pos.shift(1)).abs().sum(axis=1)
    pr = pr - turn * COST_BPS / 1e4
    # portfolio-level vol target
    rvp = pr.rolling(volwin).std() * np.sqrt(252)
    scale = (target / rvp).clip(upper=2.0).shift(1).fillna(0.0)
    pr = pr * scale
    eq = (1 + pr.fillna(0)).cumprod()
    return eq, pr, pos, gross


def main():
    series = {}
    for t in UNIVERSE:
        s = load_etf(t)
        if s is not None:
            series[t] = s
    px = pd.DataFrame(series).sort_index()
    px = px.loc["2004-01-01":]
    print(f"cross-asset panel {px.shape[0]}x{px.shape[1]}  {px.index[0].date()}..{px.index[-1].date()}")

    out = {"universe": list(px.columns), "panel": list(px.shape)}

    print("\n--- rebalance frequency sweep ---")
    best = None
    for reb in (1, 5, 21):
        eq, pr, pos, gross = build(px, rebal=reb)
        m = metrics(eq, f"xasset_reb{reb}")
        m["avg_gross"] = float(gross.replace(0, np.nan).mean())
        out[m["label"]] = m
        print(f"  {m['label']:<18} sh={m['sharpe']:+.3f} cagr={m['cagr']:+.2%} "
              f"dd={m['dd']:+.1%} vol={m['vol']:.1%} gross={m['avg_gross']:.2f}")
        if best is None or m["sharpe"] > out[best]["sharpe"]:
            best = m["label"]

    reb = int(best.split("reb")[1])
    eq, pr, pos, gross = build(px, rebal=reb)
    print(f"\nusing {best}")

    # V8 for comparison
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(TS, "SPY.csv"), C.index)
    rf = V8.load_series(os.path.join(TS, "SHY.csv"), C.index).pct_change().fillna(0.0)
    member = V8.load_membership(C.index, C.columns)
    veq, _ = V8.run(C, H, L, V, spy, rf, member)
    vr = veq.pct_change()

    j = pd.concat([pr.rename("x"), vr.rename("v8")], axis=1).dropna()
    j = j.loc[V8.START:]
    out["corr_vs_v8"] = float(j["x"].corr(j["v8"]))
    out["beta_vs_v8"] = float(np.polyfit(j["v8"], j["x"], 1)[0])
    print(f"\ncommon window {j.index[0].date()}..{j.index[-1].date()}  {len(j)}d")
    print(f"corr(xasset, V8) = {out['corr_vs_v8']:+.3f}   beta = {out['beta_vs_v8']:+.3f}")

    # rolling 2y correlation
    rc = j["x"].rolling(504).corr(j["v8"]).dropna()
    out["roll_corr"] = {"mean": float(rc.mean()), "min": float(rc.min()),
                        "max": float(rc.max()), "neg_frac": float((rc < 0).mean())}
    print(f"rolling 2y corr: mean={rc.mean():+.3f} min={rc.min():+.3f} max={rc.max():+.3f} "
          f"neg={100*(rc<0).mean():.0f}% of days")

    # blends
    print("\n--- blends (vol-matched) ---")
    sx, sv = j["x"].std(), j["v8"].std()
    out["blends"] = {}
    for w in (0.2, 0.3, 0.4, 0.5, 0.6):
        b = (1 - w) * j["v8"] / sv + w * j["x"] / sx
        b = b / b.std() * sv
        eqb = (1 + b).cumprod()
        m = metrics(eqb, f"blend_x{w}")
        out["blends"][f"x{w}"] = m
        print(f"  V8 {1-w:.0%} / xasset {w:.0%}   sh={m['sharpe']:+.3f} cagr={m['cagr']:+.2%} dd={m['dd']:+.1%}")

    # sub-periods
    print("\n--- sub-periods ---")
    out["subperiods"] = {}
    for lo, hi in (("2017-01-01", "2020-12-31"), ("2021-01-01", "2025-12-31")):
        s = j.loc[lo:hi]
        for col, nm in (("v8", "V8"), ("x", "xasset")):
            e = (1 + s[col]).cumprod()
            m = metrics(e, f"{nm}_{lo[:4]}")
            out["subperiods"][f"{nm}_{lo[:4]}"] = m
            print(f"  {lo[:4]}-{hi[:4]} {nm:<8} sh={m['sharpe']:+.3f} cagr={m['cagr']:+.2%} dd={m['dd']:+.1%}")
        b = 0.6 * s["v8"] / sv + 0.4 * s["x"] / sx
        b = b / b.std() * sv
        m = metrics((1 + b).cumprod(), f"blend_{lo[:4]}")
        out["subperiods"][f"blend_{lo[:4]}"] = m
        print(f"  {lo[:4]}-{hi[:4]} blend60/40 sh={m['sharpe']:+.3f} cagr={m['cagr']:+.2%} dd={m['dd']:+.1%}")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w"), indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
