"""V7 -- V6-inspired trend engine, rebuilt and improved.

Keeps V6's architecture:
  trend-quality entry, ATR risk sizing, pyramid-friendly (let winners run),
  regime filter, vol targeting, hard leverage cap.

Improves on V6:
  - universe: ~350 S&P names instead of 15 mega-cap tech (V6's universe is the
    single most crowded trade on earth; breadth is where the selection edge is)
  - entry: composite of 12-1 momentum, 6-1 momentum, trend t-stat, Kaufman ER,
    52w-high proximity, volatility contraction -- instead of R2 + ER alone
  - exit: chandelier (3xATR from 22d high) + 50d SMA break + rank buffer,
    instead of a flat 8% trailing stop
  - sizing: inverse-ATR risk parity with a realised-vol overlay

Writes results/v7_trend.json
"""
import glob
import json
import os

import numpy as np
import pandas as pd

ROOT = r"K:\Student\Documents\Algorithmic-trading-in-python"
DATA = os.path.join(ROOT, "data", "stage_a")
TSMOM = os.path.join(ROOT, "data", "tsmom")
OUT = os.path.join(ROOT, "results", "v7_trend.json")

COST_BPS = 5.0          # per side, liquid large caps
TAX = 0.28              # realised-gain haircut, applied to annual return
TARGET_VOL = 0.16
MAX_LEV = 1.25
MAX_NAME = 0.05
TOP_N = 20
RANK_BUFFER = 40
REBAL = 5               # trading days
MIN_DOLLAR_VOL = 5e6
WARMUP = 260


def load_panel():
    closes, highs, lows, vols = {}, {}, {}, {}
    for f in glob.glob(os.path.join(DATA, "*.csv")):
        t = os.path.basename(f)[:-4]
        try:
            df = pd.read_csv(f)
        except Exception:
            continue
        if not {"date", "close", "high", "low", "volume"} <= set(df.columns):
            continue
        d = pd.to_datetime(df["date"], utc=True, errors="coerce")
        d = d.dt.tz_localize(None).dt.normalize()
        df = (df.assign(date=d).dropna(subset=["date"])
                .drop_duplicates("date").set_index("date").sort_index())
        if len(df) < WARMUP + 60:
            continue
        closes[t] = df["close"].astype(float)
        highs[t] = df["high"].astype(float)
        lows[t] = df["low"].astype(float)
        vols[t] = df["volume"].astype(float)
    C = pd.DataFrame(closes).sort_index()
    H = pd.DataFrame(highs).reindex(C.index)
    L = pd.DataFrame(lows).reindex(C.index)
    V = pd.DataFrame(vols).reindex(C.index)
    return C, H, L, V


def load_spy(index):
    for p in (os.path.join(DATA, "SPY.csv"), os.path.join(TSMOM, "SPY.csv")):
        if not os.path.exists(p):
            continue
        df = pd.read_csv(p)
        if "date" in df.columns:
            raw = df["date"]
        else:
            raw = df.iloc[:, 0]
        d = pd.to_datetime(raw, utc=True, errors="coerce")
        d = d.dt.tz_localize(None).dt.normalize()
        s = (df.assign(date=d).dropna(subset=["date"])
               .drop_duplicates("date").set_index("date")["close"].astype(float))
        return s.reindex(index).ffill()
    return None


def zscore(df):
    return df.sub(df.mean(axis=1), axis=0).div(df.std(axis=1).replace(0, np.nan), axis=0)


def build_signals(C, H, L, V):
    ret = C.pct_change()
    tr = pd.concat([(H - L).stack(), (H - C.shift()).abs().stack(),
                    (L - C.shift()).abs().stack()], axis=1).max(axis=1).unstack()
    atr14 = tr.rolling(14).mean()
    atr10 = tr.rolling(10).mean()
    atr50 = tr.rolling(50).mean()

    mom_12_1 = C.shift(21) / C.shift(252) - 1.0
    mom_6_1 = C.shift(21) / C.shift(126) - 1.0
    tstat = ret.rolling(60).mean() / ret.rolling(60).std().replace(0, np.nan) * np.sqrt(60)
    ker = (C - C.shift(21)).abs() / C.diff().abs().rolling(21).sum().replace(0, np.nan)
    dist_high = C / C.rolling(252).max()
    volcon = -(atr10 / atr50.replace(0, np.nan))

    comp = (zscore(mom_12_1) + zscore(mom_6_1) + zscore(tstat)
            + zscore(ker) + zscore(dist_high) + zscore(volcon)) / 6.0

    sma200 = C.rolling(200).mean()
    sma50 = C.rolling(50).mean()
    dollar_vol = (C * V).rolling(60).median()
    chandelier = H.rolling(22).max() - 3.0 * atr14
    atr_pct = atr14 / C

    return dict(comp=comp, sma200=sma200, sma50=sma50, dollar_vol=dollar_vol,
                chandelier=chandelier, atr_pct=atr_pct, ret=ret)


def run(C, H, L, V, spy, top_n=TOP_N, use_regime=True, use_chandelier=True,
        rebal=REBAL, target_vol=TARGET_VOL, lowvol=False):
    S = build_signals(C, H, L, V)
    comp, sma200, sma50 = S["comp"], S["sma200"], S["sma50"]
    dvol, chand, atrp, ret = S["dollar_vol"], S["chandelier"], S["atr_pct"], S["ret"]
    retf = ret.fillna(0.0)
    if lowvol:
        comp = comp - zscore(ret.rolling(60).std())

    spy_sma = spy.rolling(200).mean() if spy is not None else None
    dates = C.index
    n = len(dates)

    pos = {}
    cash = 1.0
    equity = np.ones(n)
    turnover_total = 0.0
    n_rebal = 0
    held_hist = []

    for i in range(n):
        if i > 0:
            for t in list(pos):
                r = retf.iat[i, C.columns.get_loc(t)]
                pos[t] *= (1.0 + r)
        pv = cash + sum(pos.values())
        equity[i] = pv

        if i < WARMUP or i % rebal != 0:
            continue

        # regime
        gross = 1.0
        if use_regime and spy_sma is not None:
            s_now, s_ma = spy.iat[i], spy_sma.iat[i]
            if not (np.isfinite(s_now) and np.isfinite(s_ma)) or s_now < s_ma:
                gross = 0.5

        row_comp = comp.iloc[i]
        elig = row_comp.notna() & (C.iloc[i] > sma200.iloc[i]) & (dvol.iloc[i] > MIN_DOLLAR_VOL)
        if use_chandelier:
            elig &= C.iloc[i] > chand.iloc[i]
        elig &= atrp.iloc[i].notna() & (atrp.iloc[i] > 0)

        cand = row_comp[elig].sort_values(ascending=False)
        if len(cand) == 0:
            continue

        # rank buffer: keep existing names that are still in the top RANK_BUFFER
        keep = [t for t in pos if t in cand.index[:RANK_BUFFER]]
        new = [t for t in cand.index[:top_n] if t not in keep]
        picks = (keep + new)[:top_n]
        if not picks:
            continue

        inv = 1.0 / atrp.iloc[i][picks]
        w = inv / inv.sum()

        # realised-vol overlay on the current book
        look = retf.iloc[max(0, i - 60):i][picks]
        if len(look) > 20:
            port_r = (look * w).sum(axis=1)
            rv = port_r.std() * np.sqrt(252)
            if np.isfinite(rv) and rv > 1e-6:
                gross *= float(np.clip(target_vol / rv, 0.2, MAX_LEV))
        gross = min(gross, MAX_LEV)

        w = (w * gross).clip(upper=MAX_NAME)
        if w.sum() > 0:
            w = w / w.sum() * min(w.sum(), MAX_LEV)

        target = {t: pv * float(w[t]) for t in w.index}
        traded = set(target) | set(pos)
        cost = sum(abs(target.get(t, 0.0) - pos.get(t, 0.0)) for t in traded) * COST_BPS / 1e4
        turnover_total += sum(abs(target.get(t, 0.0) - pos.get(t, 0.0)) for t in traded) / max(pv, 1e-9)
        n_rebal += 1
        held_hist.append(len(picks))

        pos = target
        cash = pv - sum(pos.values()) - cost

    eq = pd.Series(equity, index=dates)
    return eq, dict(turnover_per_rebal=turnover_total / max(n_rebal, 1),
                    avg_positions=float(np.mean(held_hist)) if held_hist else 0.0,
                    rebalances=n_rebal)


def metrics(eq, label):
    r = eq.pct_change().dropna()
    if len(r) < 50:
        return {"label": label, "error": "too short"}
    years = len(r) / 252.0
    total = eq.iloc[-1] / eq.iloc[0]
    cagr = total ** (1.0 / years) - 1.0
    vol = r.std() * np.sqrt(252)
    sharpe = (r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else 0.0
    dd = (eq / eq.cummax() - 1.0).min()
    return {"label": label, "cagr": round(float(cagr), 4), "cagr_after_tax": round(float(cagr * (1 - TAX)), 4),
            "vol": round(float(vol), 4), "sharpe": round(float(sharpe), 3),
            "max_dd": round(float(dd), 4), "years": round(years, 2),
            "final_x": round(float(total), 3)}


def main():
    C, H, L, V = load_panel()
    spy = load_spy(C.index)
    print(f"panel {C.shape[0]} days x {C.shape[1]} names")

    results = {}

    eq, info = run(C, H, L, V, spy)
    results["v7_full"] = metrics(eq, "V7 full (broad universe)")
    results["v7_full"].update(info)

    eq2, info2 = run(C, H, L, V, spy, use_regime=False)
    results["v7_no_regime"] = metrics(eq2, "V7 no regime filter")
    results["v7_no_regime"].update(info2)

    eq3, info3 = run(C, H, L, V, spy, use_chandelier=False)
    results["v7_no_chandelier"] = metrics(eq3, "V7 no chandelier exit")
    results["v7_no_chandelier"].update(info3)

    # V6-like: 15 mega-cap tech only
    v6 = [t for t in ["AAPL", "MSFT", "NVDA", "AVGO", "AMD", "INTC", "TXN", "AMAT",
                      "QCOM", "MU", "ADBE", "CRM", "CSCO", "ACN", "IBM"] if t in C.columns]
    if len(v6) >= 10:
        eq4, info4 = run(C[v6], H[v6], L[v6], V[v6], spy, top_n=8)
        results["v6_universe"] = metrics(eq4, "V6 universe (15 mega-cap tech)")
        results["v6_universe"].update(info4)

    if spy is not None:
        results["spy_bh"] = metrics(spy.dropna(), "SPY buy & hold")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(results, f, indent=2)

    for k, v in results.items():
        if "error" in v:
            print(f"{k}: {v['error']}")
            continue
        print(f"{v['label']:<34} CAGR {v['cagr']*100:6.2f}%  after-tax {v['cagr_after_tax']*100:6.2f}%  "
              f"vol {v['vol']*100:5.1f}%  Sharpe {v['sharpe']:5.2f}  DD {v['max_dd']*100:6.1f}%  "
              f"x{v['final_x']:.2f}")


if __name__ == "__main__":
    main()
