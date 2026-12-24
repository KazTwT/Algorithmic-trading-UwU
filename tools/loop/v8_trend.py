"""V8 research engine. Use ens_final.py --single for the delivered replay.

Historical V7 comparisons in main:
  1. NAME CAP.  V7 had MAX_NAME=0.05 with top_n=10, so ten names could hold at
     most 50% of the book.  The rescale on the next line was a no-op because
     min(w.sum(), MAX_LEV) == w.sum() whenever the cap binds.  V8 raises the cap
     to 1/top_n so the vol target is the only thing that limits gross.
  2. EQUAL WEIGHTS.  Inverse-ATR shrank the more volatile winners.  Equal
     weights, then the realised-vol overlay, then the cap.
  3. CASH YIELD.  Idle cash now earns the SHY total return (a real, buyable
     short-duration Treasury proxy) instead of zero.
  4. EXECUTION LAG.  V7 read close i and filled at close i.  V8 reads close
     i-lag and fills at close i, so no signal uses a price it could not see.
  5. COST.  V7 summed buys AND sells then charged 5bps, i.e. 10bps round trip.
     V8 charges 2.5bps on the same summed turnover = 5bps round trip.
  6. SURVIVORSHIP.  Optional dated S&P 500 membership screen: a name is only
     eligible during its membership interval. Pre-entry prices serve lookbacks.
     The local price panel lacks many historical constituents.
  7. FINANCING.  Cash below zero is a margin loan and pays FIN_SPREAD/252 per
     session on the borrowed balance.  The headline book (edge_hunt.engine,
     sector_headline.FIN) already charges the same 2.5%; this engine did not,
     so every run() result was overstated.  results/audit_haircut.json prices
     the honest ladder: fed-funds+1.5% averages 3.88% and costs a further
     ~2pp of CAGR over the 2.5% flat assumption.

Writes results/v8_trend.json
"""
from collections import deque
import glob
import json
import os

import numpy as np
import pandas as pd

ROOT = r"K:\Student\Documents\Algorithmic-trading-in-python"
DATA = os.path.join(ROOT, "data", "stage_a")
TSMOM = os.path.join(ROOT, "data", "tsmom")
REFS = os.path.join(ROOT, "data", "refs")
OUT = os.path.join(ROOT, "results", "v8_trend.json")

COST_BPS = 2.5          # on summed |buy|+|sell| turnover => 5bps round trip
FIN_SPREAD = 0.025      # annual margin rate on negative cash (borrowed balance)
TARGET_VOL = 0.16
MAX_LEV = 1.25          # decision-time gross limit, actual fills and holdings can drift
RANK_BUFFER = 40
REBAL = 5
MIN_DOLLAR_VOL = 5e6
WARMUP = 260
START = "2017-01-03"
END = "2025-12-30"

# Same-company ticker changes in the dated reference, never merger substitutes.
PRICE_ALIASES = {
    "ABC": "COR", "ANTM": "ELV", "BK": "BNY", "BLL": "BALL", "FLT": "CPAY",
    "JEC": "J", "MMC": "MRSH", "PKI": "RVTY", "RE": "EG", "TMK": "GL",
}

# Stale post-acquisition prints.  A delisted name sometimes carries one or two
# flat prints at the deal price after its last real session (volume 0 or a few
# hundred shares).  They are not tradable, and they make mark_positions raise
# "mid-life data gap" for any book that holds the name across the delisting.
# Masking them is return-neutral -- the price equals the last valid close, so
# the engine takes its intended delisting path (liquidate at the last valid
# price).  Verified: the four-cap headline reproduces bit-for-bit with the mask
# (max|return diff| = 0.0 over 2260 sessions).
#
# tools/loop/clean_panel.py now drops these rows from the CSVs and
# research_panel._drop_stale_tail trims them again after every refresh, so the
# list below is a no-op guard for a panel that has not been cleaned yet.
STALE_PRINTS = [("ALXN", "2021-07-27"), ("ALXN", "2021-07-28"),
                ("ABMD", "2023-01-03")]


def load_panel(end=END):
    """V8 research snapshot. Pass end=None to inspect the unbounded raw panel."""
    closes, highs, lows, vols = {}, {}, {}, {}
    fields = ["close", "high", "low", "volume"]
    for f in sorted(glob.glob(os.path.join(DATA, "*.csv"))):
        t = os.path.basename(f)[:-4]
        try:
            df = pd.read_csv(f, usecols=["date", *fields])
            d = pd.to_datetime(df.pop("date"), utc=True).dt.tz_localize(None).dt.normalize()
            if d.isna().any() or df.empty:
                raise ValueError("empty file or missing date")
            df = df.set_index(d).sort_index().loc[:end].astype(float)
        except ValueError as exc:
            raise ValueError(f"{f}: {exc}") from exc
        if df.empty:
            continue
        # Adjusted highs/lows can round a few ULPs either side of the close.
        tol = 4 * np.spacing(df.close)
        bad = (df.index.duplicated() | ~np.isfinite(df).all(axis=1) | (df.low <= 0)
               | (df.low > df.close + tol) | (df.high < df.close - tol)
               | (df.high < df.low) | (df.volume < 0))
        if bad.any():
            raise ValueError(f"{t}: duplicate or invalid bar on {df.index[bad][0].date()}")
        closes[t], highs[t], lows[t], vols[t] = (df[c] for c in fields)
    if not closes:
        raise FileNotFoundError(f"No usable price files in {DATA}")
    C = pd.DataFrame(closes).sort_index()
    H = pd.DataFrame(highs).reindex(C.index)
    L = pd.DataFrame(lows).reindex(C.index)
    V = pd.DataFrame(vols).reindex(C.index)
    return mask_stale_prints(C, H, L, V)


def mask_stale_prints(C, H, L, V):
    """Blank the stale post-acquisition prints listed in STALE_PRINTS.

    A delisted name can also end its series with a run of zero-volume prints at
    the deal price (ABMD 2022-12-22, ACAS, AMCC, APOL, ARG, ALTR, ARC, BCR).
    Those are not tradable either, so every trailing run of zero-volume bars is
    masked for every name.  Mid-life zero-volume bars are left alone.
    """
    for t, d in STALE_PRINTS:
        if t in C.columns and pd.Timestamp(d) in C.index:
            ts = pd.Timestamp(d)
            C.loc[ts, t] = np.nan
            H.loc[ts, t] = np.nan
            L.loc[ts, t] = np.nan
            V.loc[ts, t] = np.nan
    for t in C.columns:
        v = V[t].to_numpy(dtype=float)
        live = np.flatnonzero(np.isfinite(v) & (v > 0))
        if live.size == 0:
            continue
        k = int(live[-1]) + 1
        if k >= len(v):
            continue
        px = C[t].to_numpy(dtype=float)
        stale = np.zeros(len(v), dtype=bool)
        stale[k:] = np.isfinite(px[k:]) & ~(v[k:] > 0)
        if stale.any():
            for frame in (C, H, L, V):
                frame.loc[stale, t] = np.nan
    return C, H, L, V


def load_series(path, index, *, strict=False):
    if not os.path.exists(path):
        if strict:
            raise FileNotFoundError(path)
        return None
    df = pd.read_csv(path)
    raw = df["date"] if "date" in df.columns else df.iloc[:, 0]
    d = pd.to_datetime(raw, utc=True, errors="coerce")
    d = d.dt.tz_localize(None).dt.normalize()
    s = (df.assign(date=d).dropna(subset=["date"])
           .drop_duplicates("date").set_index("date")["close"].astype(float))
    if strict:
        aligned = s.reindex(index)
        if (d.isna().any() or d.duplicated().any() or
                not s.sort_index().loc[index[0]:index[-1]].index.equals(index) or
                not np.isfinite(aligned).all() or (aligned <= 0).any()):
            raise ValueError(f"{path}: missing, duplicate or invalid reference session")
        return aligned
    return s.reindex(index).ffill()


def membership_intervals(index, cols):
    """Effective [addition, deletion) sessions, including symbols lacking prices."""
    p = os.path.join(REFS, "membership.csv")
    m = pd.read_csv(p, keep_default_na=False, usecols=["ticker", "start_date", "end_date"])
    m["start_date"] = pd.to_datetime(m["start_date"], format="%Y-%m-%d")
    open_ended = m.end_date.eq("")
    m["end_date"] = pd.to_datetime(m["end_date"].where(~open_ended), format="%Y-%m-%d")
    if (m.empty or m.ticker.str.strip().eq("").any() or m.start_date.isna().any()
            or (m.end_date.isna() & ~open_ended).any() or (m.end_date <= m.start_date).any()):
        raise ValueError(f"Invalid membership interval in {p}")
    for r in m.itertuples():
        start = index.searchsorted(r.start_date)
        stop = len(index) if pd.isna(r.end_date) else index.searchsorted(r.end_date)
        if start < stop:
            symbol = r.ticker
            if symbol not in cols:
                symbol = PRICE_ALIASES.get(symbol, symbol.replace(".", "-"))
            yield r.ticker, symbol, slice(start, stop)


def load_membership(index, cols):
    """Boolean DataFrame: True where `ticker` was an S&P 500 member on `date`."""
    out = pd.DataFrame(False, index=index, columns=cols)
    for _, symbol, span in membership_intervals(index, cols):
        if symbol in out.columns:
            col = out.columns.get_loc(symbol)
            if out.iloc[span, col].any():
                raise ValueError(f"Overlapping membership for {symbol}")
            out.iloc[span, col] = True
    return out


def zscore(df):
    return df.sub(df.mean(axis=1), axis=0).div(df.std(axis=1).replace(0, np.nan), axis=0)


def build_signals(C, H, L, V, member=None):
    ret = C.pct_change(fill_method=None)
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

    raw = dict(mom_12_1=mom_12_1, mom_6_1=mom_6_1, tstat=tstat, ker=ker,
               dist_high=dist_high, volcon=volcon)
    # Retain pre-entry price history, then restrict each date's cross section.
    components = {k: zscore(v if member is None else v.where(member)) for k, v in raw.items()}
    comp = sum(components.values()) / len(components)

    sma200 = C.rolling(200).mean()
    dollar_vol = (C * V).rolling(60).median()
    atr_pct = atr14 / C
    return dict(comp=comp, components=components, sma200=sma200, dollar_vol=dollar_vol,
                atr_pct=atr_pct, ret=ret)


def mark_positions(pos, C, ret, i, cash=0.0):
    """Mark holdings to market, liquidating a delisted name at its last valid price.

    A name with no valid mark today is only tolerated when it never trades again:
    that is a delisting, a real exit, so the position is closed at the last valid
    price (the value already carried) and the proceeds become cash. A name that
    resumes trading later is a genuine mid-life data gap and still raises.
    """
    day = C.index[i]
    marked = {}
    for t, dollars in pos.items():
        price, change = C.at[day, t], ret.at[day, t]
        if np.isfinite(price) and price > 0 and np.isfinite(change) and change > -1:
            marked[t] = dollars * (1.0 + change)
            continue
        future = C[t].iloc[i + 1:]
        if (np.isfinite(future) & (future > 0)).any():
            raise ValueError(f"{t}: mid-life data gap on {day.date()}")
        cash += dollars
    return marked, cash


def charge_financing(cash, fin_spread):
    """Daily margin interest: a negative cash balance is a loan."""
    if cash < 0 and fin_spread > 0:
        return cash - (-cash * fin_spread / 252.0)
    return cash


def trade_notional(pos, target):
    """Total absolute buys plus sells, counting each traded dollar once."""
    return sum(abs(target.get(t, 0.0) - pos.get(t, 0.0)) for t in sorted(pos.keys() | target.keys()))


def size_targets(pos, pv, weights, cost_bps, *, max_lev=None):
    """Size capped weights against planned NAV net of both buys and sells."""
    limit = MAX_LEV if max_lev is None else max_lev
    if (not np.isfinite(pv) or pv <= 0 or not np.isfinite(weights).all()
            or not np.isfinite(limit) or limit <= 0
            or (weights < 0).any() or weights.sum() > limit + 1e-12):
        raise ValueError("Invalid equity or target weights")
    net = pv
    # Contraction factor <= limit * cost_bps / 1e4.
    for _ in range(12):
        target = {t: net * float(w) for t, w in weights.items() if w > 0}
        after_fee = pv - trade_notional(pos, target) * cost_bps / 1e4
        if abs(after_fee - net) <= 1e-13 * pv:
            return target
        net = after_fee
    raise ValueError("Cannot size portfolio net of trading costs")


def settle(C, V, j, i, pos, planned, pv, cost_bps):
    """Fill the units fixed at decision j. Old holdings earned the move through i.

    A name that delisted between the decision and the fill cannot be bought: the
    order does not fill and its dollars stay in cash.  A name that still prints a
    price but no volume is a data error and still raises.
    """
    day = C.index[i]
    for t in pos.keys():
        price, volume = C.at[day, t], V.at[day, t]
        if not (np.isfinite(price) and price > 0 and np.isfinite(volume) and volume > 0):
            raise ValueError(f"{t}: missing or invalid fill on {day.date()}")
    planned = {t: dollars for t, dollars in planned.items()
               if np.isfinite(C.at[day, t]) and C.at[day, t] > 0}
    for t in planned:
        volume = V.at[day, t]
        if not (np.isfinite(volume) and volume > 0):
            raise ValueError(f"{t}: missing or invalid fill on {day.date()}")
    target = {t: dollars * (C.at[day, t] / C.at[C.index[j], t])
              for t, dollars in planned.items()}
    traded = trade_notional(pos, target)
    net = pv - traded * cost_bps / 1e4
    if not np.isfinite(net) or net <= 0:
        raise ValueError(f"Nonpositive equity on {day.date()}")
    return target, net, net - sum(target.values()), traded


def select_names(C, V, member, comp, sma200, dvol, atrp, pos, j, top_n):
    """An empty valid selection targets cash. A missing session is a data error."""
    if not (C.iloc[j].gt(0) & V.iloc[j].gt(0)).any():
        raise ValueError(f"No market data on {C.index[j].date()}")
    row = comp.iloc[j]
    elig = row.notna() & (C.iloc[j] > sma200.iloc[j]) & (dvol.iloc[j] > MIN_DOLLAR_VOL)
    elig &= (atrp.iloc[j] > 0) & (V.iloc[j] > 0)
    if member is not None:
        elig &= member.iloc[j]
    ranked = row[elig].sort_values(ascending=False).index
    keep = [t for t in pos if t in ranked[:RANK_BUFFER]]
    new = [t for t in ranked[:top_n] if t not in keep]
    return (keep + new)[:top_n]


def risk_window(ret, j, picks, lookback):
    look = ret.iloc[max(0, j - lookback):j][picks]
    bad = ~np.isfinite(look.to_numpy())
    if bad.any():
        row, col = np.argwhere(bad)[0]
        raise ValueError(f"{picks[col]}: invalid risk return on {look.index[row].date()}")
    return look


def run(C, H, L, V, spy, rf, member, top_n=10, max_name=None, equal_w=True,
        use_regime=True, lag=1, cost_bps=COST_BPS, target_vol=TARGET_VOL,
        start=START, comp_override=None, fin_spread=FIN_SPREAD):
    S = build_signals(C, H, L, V, member)
    comp, sma200 = S["comp"], S["sma200"]
    if comp_override is not None:
        comp = comp_override
    dvol, atrp, ret = S["dollar_vol"], S["atr_pct"], S["ret"]
    if max_name is None:
        max_name = 1.0 / top_n

    spy_sma = spy.rolling(200).mean() if spy is not None else None
    dates = C.index
    n = len(dates)
    i0 = int(np.searchsorted(dates.values, np.datetime64(start)))

    pos, cash = {}, 1.0
    history = deque(maxlen=lag)
    equity = np.ones(n)
    turnover_total, n_rebal = 0.0, 0
    gross_hist, held_hist = [], []

    for i in range(n):
        history.append(pos)
        # cash earns the bill proxy
        if i > 0 and cash > 0 and rf is not None:
            r = rf.iat[i]
            if np.isfinite(r):
                cash *= (1.0 + r)
        if i > 0:
            pos, cash = mark_positions(pos, C, ret, i, cash)
            # Negative cash is a margin loan: charge the annual rate daily on
            # the borrowed balance (pv * lev == -cash, the edge_hunt fee).
            cash = charge_financing(cash, fin_spread)
        pv = cash + sum(pos.values())
        equity[i] = pv

        if i < max(WARMUP, i0 + 1) or (i - i0 - 1) % REBAL != 0:
            continue
        j = i - lag
        if j < WARMUP:
            continue

        gross = 1.0
        if use_regime and spy_sma is not None:
            s_now, s_ma = spy.iat[j], spy_sma.iat[j]
            if not (np.isfinite(s_now) and np.isfinite(s_ma)) or s_now < s_ma:
                gross = 0.5

        picks = select_names(C, V, member, comp, sma200, dvol, atrp, pos, j, top_n)

        if equal_w or not picks:
            w = pd.Series(1.0 / max(1, len(picks)), index=picks)
        else:
            inv = 1.0 / atrp.iloc[j][picks]
            w = inv / inv.sum()

        look = risk_window(ret, j, picks, 60)
        if len(look) > 20:
            port_r = (look * w).sum(axis=1)
            rv = port_r.std() * np.sqrt(252)
            if np.isfinite(rv) and rv > 1e-6:
                gross *= float(np.clip(target_vol / rv, 0.2, MAX_LEV))
        gross = min(gross, MAX_LEV)

        w = (w * gross).clip(upper=max_name)
        decision_pos = history[0] if lag else pos
        planned = size_targets(decision_pos, equity[j], w, cost_bps)
        pos, equity[i], cash, traded_notional = settle(C, V, j, i, pos, planned, pv, cost_bps)
        turnover_total += traded_notional / max(pv, 1e-9)
        n_rebal += 1
        gross_hist.append(float(w.sum()))
        held_hist.append(len(picks))

    eq = pd.Series(equity, index=dates)
    return eq, dict(turnover_per_rebal=turnover_total / max(n_rebal, 1),
                    avg_positions=float(np.mean(held_hist)) if held_hist else 0.0,
                    avg_gross=float(np.mean(gross_hist)) if gross_hist else 0.0,
                    rebalances=n_rebal)


def sample_returns(eq, start=START):
    """Use the first in-window close as the base for every performance consumer."""
    window = eq.loc[pd.Timestamp(start):]
    if not np.isfinite(window).all() or (window <= 0).any():
        raise ValueError("Invalid equity in sample")
    return window.pct_change(fill_method=None).iloc[1:]


def metrics(eq, label, start=START):
    eq = eq[eq.index >= pd.Timestamp(start)]
    r = sample_returns(eq, start)
    if len(r) < 50:
        return {"label": label, "error": "too short"}
    years = len(r) / 252.0
    cagr = float((eq.iloc[-1] / eq.iloc[0]) ** (1.0 / years) - 1.0)
    vol = float(r.std() * np.sqrt(252))
    sharpe = float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else 0.0
    dd = float((eq / eq.cummax() - 1.0).min())
    return {"label": label, "cagr": cagr, "vol": vol, "sharpe": sharpe,
            "max_dd": dd, "years": years, "final": float(eq.iloc[-1])}


def main():
    C, H, L, V = load_panel()
    spy = load_series(os.path.join(DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = load_series(os.path.join(TSMOM, "SPY.csv"), C.index)
    shy = load_series(os.path.join(TSMOM, "SHY.csv"), C.index)
    rf = shy.pct_change() if shy is not None else None
    member = load_membership(C.index, C.columns)

    print(f"panel {C.shape[0]}x{C.shape[1]}  member={'yes' if member is not None else 'no'}")

    cfgs = [
        # label, kwargs
        ("v7_repro_top10_nochand", dict(top_n=10, max_name=0.05, equal_w=False,
                                        lag=0, cost_bps=5.0)),
        ("v8_top10_equal_cap10", dict(top_n=10, max_name=0.10, equal_w=True)),
        ("v8_top10_equal_cap10_noregime", dict(top_n=10, max_name=0.10, equal_w=True,
                                               use_regime=False)),
        ("v8_top10_invatr_cap10", dict(top_n=10, max_name=0.10, equal_w=False)),
        ("v8_top20_equal_cap05", dict(top_n=20, max_name=0.05, equal_w=True)),
        ("v8_top20_equal_cap10", dict(top_n=20, max_name=0.10, equal_w=True)),
        ("v8_top15_equal_cap10", dict(top_n=15, max_name=0.10, equal_w=True)),
        ("v8_top10_equal_cap10_lag2", dict(top_n=10, max_name=0.10, equal_w=True, lag=2)),
    ]

    out = {"panel": list(C.shape), "start": START, "cost_bps": COST_BPS,
           "membership": member is not None, "runs": []}

    for universe, mem in (("fixed", None), ("screened", member)):
        for label, kw in cfgs:
            eq, info = run(C, H, L, V, spy, rf, mem, **kw)
            m = metrics(eq, f"{label}|{universe}")
            m.update(info)
            m["universe"] = universe
            out["runs"].append(m)
            print(f"{universe:9s} {label:32s} cagr={m.get('cagr',0)*100:6.2f}% "
                  f"sh={m.get('sharpe',0):5.2f} dd={m.get('max_dd',0)*100:6.1f}% "
                  f"gross={m.get('avg_gross',0)*100:5.1f}%")

    if spy is not None:
        out["spy"] = metrics(spy, "SPY")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
