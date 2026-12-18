"""Price-based hysteresis: trailing stops, hard stops, take-profit + re-entry band.

V8 already has a *rank* band (hold until a name falls out of the top 40, buy only
the top 10). What it has no concept of is price. A name can round-trip from +30%
to -10% while staying rank 12 the whole way, and V8 will sit through all of it.

The rule being tested, in the user's words: buy at 100, sell at 99, buy again at
100, sell at 110, and only re-buy at 105. Two ideas are bundled there:

  1. an exit threshold and a re-entry threshold that are NOT the same, so there
     is a dead zone in which the strategy does nothing. This is hysteresis, and
     its whole purpose is to stop the strategy paying costs to flip a position
     back and forth across a single boundary.
  2. exits triggered by price path (peak since entry, gain since entry) rather
     than by cross-sectional rank.

Stops are checked on the close, not the intraday low. Using the low would fire
more often and look better, but it also assumes you get filled at the stop price
rather than gapping through it, which is the classic way a stop-loss backtest
lies to you.

Writes results/stops.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8

OUT = os.path.join(V8.ROOT, "results", "stops.json")


def run_stops(C, H, L, V, spy, rf, member, top_n=10, trail=None, hard_stop=None,
              take_profit=None, reentry=0.05, cooldown=0, use_regime=True,
              lag=1, cost_bps=V8.COST_BPS, target_vol=V8.TARGET_VOL,
              start=V8.START, rank_buffer=V8.RANK_BUFFER, rebal=V8.REBAL,
              atr_mult=None, dd_brake=None, dd_restore=0.5):
    S = V8.build_signals(C, H, L, V)
    comp, sma200 = S["comp"], S["sma200"]
    dvol, atrp, ret = S["dollar_vol"], S["atr_pct"], S["ret"]
    retf = ret.fillna(0.0)
    spy_sma = spy.rolling(200).mean() if spy is not None else None

    dates = C.index
    n = len(dates)
    i0 = int(np.searchsorted(dates.values, np.datetime64(start)))
    cols = list(C.columns)
    cidx = {t: k for k, t in enumerate(cols)}
    Cv, retv = C.values, retf.values
    compv, sma200v = comp.values, sma200.values
    dvolv, atrpv = dvol.values, atrp.values
    atr14v = (atrp * C).values
    memv = member.values if member is not None else None

    pos, entry, peak = {}, {}, {}
    armed = {}          # ticker -> take-profit exit price, waiting for pullback
    cool = {}           # ticker -> day index it becomes eligible again
    braked = [False]
    cash = 1.0
    equity = np.ones(n)
    turnover = 0.0
    n_stop = n_tp = n_rank = 0
    gross_hist = []

    for i in range(n):
        if i > 0 and cash > 0 and rf is not None:
            r = rf.iat[i]
            if np.isfinite(r):
                cash *= (1.0 + r)
        if i > 0:
            for t in list(pos):
                k = cidx[t]
                pos[t] *= (1.0 + retv[i, k])
                px = Cv[i, k]
                if np.isfinite(px) and px > peak.get(t, px):
                    peak[t] = px
        pv = cash + sum(pos.values())
        equity[i] = pv

        # ---------- daily price-based exits ----------
        if i >= max(V8.WARMUP, i0) and pos:
            for t in list(pos):
                k = cidx[t]
                px = Cv[i, k]
                if not np.isfinite(px):
                    continue
                e = entry.get(t, px)
                pk = peak.get(t, px)
                reason = None
                if trail is not None and pk > 0 and px <= pk * (1.0 - trail):
                    reason = "stop"
                if hard_stop is not None and e > 0 and px <= e * (1.0 - hard_stop):
                    reason = "stop"
                if atr_mult is not None:
                    a = atr14v[i, k]
                    if np.isfinite(a) and a > 0 and px <= pk - atr_mult * a:
                        reason = "stop"
                if take_profit is not None and e > 0 and px >= e * (1.0 + take_profit):
                    reason = "tp"
                if reason is None:
                    continue
                val = pos.pop(t)
                cash += val
                turnover += val / max(pv, 1e-9)
                entry.pop(t, None)
                peak.pop(t, None)
                if reason == "tp":
                    armed[t] = px
                    n_tp += 1
                else:
                    n_stop += 1
                    if cooldown > 0:
                        cool[t] = i + cooldown

        # ---------- scheduled rank rebalance ----------
        if i < max(V8.WARMUP, i0) or i % rebal != 0:
            continue
        j = i - lag
        if j < V8.WARMUP:
            continue

        gross = 1.0
        if use_regime and spy_sma is not None:
            s_now, s_ma = spy.iat[j], spy_sma.iat[j]
            if not (np.isfinite(s_now) and np.isfinite(s_ma)) or s_now < s_ma:
                gross = 0.5
        if dd_brake is not None:
            pk_eq = equity[:i + 1].max()
            cur_dd = equity[i] / pk_eq - 1.0 if pk_eq > 0 else 0.0
            if cur_dd <= -dd_brake:
                braked[0] = True
            elif braked[0] and cur_dd >= -dd_brake * dd_restore:
                braked[0] = False
            if braked[0]:
                gross *= 0.5
        gross_hist.append(gross)

        row = compv[j]
        elig = np.isfinite(row) & (Cv[j] > sma200v[j]) & (dvolv[j] > V8.MIN_DOLLAR_VOL)
        elig &= np.isfinite(atrpv[j]) & (atrpv[j] > 0)
        if memv is not None:
            elig &= memv[j]
        idx = np.where(elig)[0]
        if len(idx) == 0:
            continue
        order = idx[np.argsort(-row[idx])]
        ranked = [cols[k] for k in order]

        # keep held names still inside the rank band
        keep = [t for t in pos if t in set(ranked[:rank_buffer])]
        # drop held names that fell out of the band
        for t in list(pos):
            if t not in keep:
                val = pos.pop(t)
                cash += val
                turnover += val / max(pv, 1e-9)
                entry.pop(t, None)
                peak.pop(t, None)
                n_rank += 1

        # candidates for the empty slots
        new = []
        for t in ranked[:top_n]:
            if t in pos or len(keep) + len(new) >= top_n:
                continue
            if t in cool and i < cool[t]:
                continue
            if t in armed:
                px = Cv[j, cidx[t]]
                if not (np.isfinite(px) and px <= armed[t] * (1.0 - reentry)):
                    continue          # took profit, still too high to re-buy
                armed.pop(t, None)
            new.append(t)

        picks = (keep + new)[:top_n]
        if not picks:
            continue

        pv = cash + sum(pos.values())
        target = pv * gross / len(picks)
        for t in picks:
            cur = pos.get(t, 0.0)
            if t not in pos:
                entry[t] = Cv[j, cidx[t]]
                peak[t] = Cv[j, cidx[t]]
            pos[t] = target
            turnover += abs(target - cur) / max(pv, 1e-9)
        cash = pv - sum(pos.values())

    return pd.Series(equity, index=dates), turnover, dict(
        stop=n_stop, tp=n_tp, rank=n_rank)


def metrics(eq, label):
    r = eq.pct_change().dropna()
    yrs = len(r) / 252.0
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1
    sh = r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else 0.0
    dd = (eq / eq.cummax() - 1).min()
    return {"label": label, "sharpe": float(sh), "cagr": float(cagr),
            "dd": float(dd), "vol": float(r.std() * np.sqrt(252))}


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.ROOT, "data", "tsmom", "SPY.csv"), C.index)
    rf = V8.load_series(os.path.join(V8.ROOT, "data", "tsmom", "SHY.csv"),
                        C.index).pct_change().fillna(0.0)
    member = V8.load_membership(C.index, C.columns)

    out = {"configs": {}}
    rows = []

    def go(label, **kw):
        eq, turn, cnt = run_stops(C, H, L, V, spy, rf, member, **kw)
        m = metrics(eq, label)
        m["turnover"] = float(turn)
        m.update(cnt)
        out["configs"][label] = m
        rows.append(m)
        print(f"  {label:<26} sh={m['sharpe']:+.3f} cagr={m['cagr']:+.2%} "
              f"dd={m['dd']:+.1%} turn={m['turnover']:.1f} "
              f"stop={m['stop']} tp={m['tp']} rank={m['rank']}")
        return m

    print("--- baseline (no price stops) ---")
    base = go("baseline")

    print("\n--- trailing stop from peak ---")
    for tr in (0.10, 0.15, 0.20, 0.25, 0.30):
        go(f"trail_{int(tr*100)}", trail=tr)

    print("\n--- hard stop from entry ---")
    for hs in (0.08, 0.12, 0.15, 0.20):
        go(f"hard_{int(hs*100)}", hard_stop=hs)

    print("\n--- take profit + pullback re-entry ---")
    for tp, re in ((0.20, 0.05), (0.30, 0.05), (0.30, 0.10), (0.50, 0.10)):
        go(f"tp{int(tp*100)}_re{int(re*100)}", take_profit=tp, reentry=re)

    print("\n--- combos ---")
    go("trail20_hard12", trail=0.20, hard_stop=0.12)
    go("trail25_hard15", trail=0.25, hard_stop=0.15)
    go("trail20_tp30re5", trail=0.20, take_profit=0.30, reentry=0.05)
    go("trail25_tp50re10", trail=0.25, take_profit=0.50, reentry=0.10)

    print("\n--- cooldown after a stop-out ---")
    for cd in (10, 21, 42):
        go(f"trail20_cool{cd}", trail=0.20, cooldown=cd)

    print("\n--- ATR trailing stop (vol-scaled, the fair version) ---")
    for k in (2, 3, 4, 5, 6, 8):
        go(f"atr{k}", atr_mult=float(k))

    print("\n--- portfolio drawdown brake ---")
    for th in (0.08, 0.10, 0.12, 0.15):
        go(f"ddbrake{int(th*100)}", dd_brake=th)

    print("\n--- ATR stop + dd brake ---")
    go("atr4_ddbrake10", atr_mult=4.0, dd_brake=0.10)
    go("atr5_ddbrake12", atr_mult=5.0, dd_brake=0.12)

    best = max(rows, key=lambda m: m["sharpe"])
    out["best"] = best
    print(f"\nbest: {best['label']}  sharpe={best['sharpe']:+.3f} "
          f"(baseline {base['sharpe']:+.3f}, delta {best['sharpe']-base['sharpe']:+.3f})")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w"), indent=2)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
