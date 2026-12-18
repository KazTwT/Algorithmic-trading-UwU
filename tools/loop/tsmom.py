"""Time-series momentum (trend following) with volatility targeting and leverage.

Tests whether a diversified, vol-targeted trend sleeve can reach the high-teens /
low-twenties after tax, and how much leverage it takes to approach 30%+.

Data: Yahoo chart API (daily adjusted close), cached under data/tsmom.
"""
from __future__ import annotations

import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

CACHE = "data/tsmom"
UNIVERSE = [
    "SPY", "QQQ", "IWM", "MDY", "EFA", "EEM", "EWJ",
    "TLT", "IEF", "SHY", "LQD", "HYG",
    "GLD", "SLV", "DBC", "VNQ", "UUP",
]
START = "2004-01-01"
END = "2025-12-31"


def _fetch(ticker: str) -> pd.Series | None:
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{ticker}.csv")
    if os.path.exists(path):
        try:
            s = pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0]
            if len(s) > 500:
                return s.astype(float)
        except Exception:
            pass
    p1 = int(pd.Timestamp(START).timestamp())
    p2 = int(pd.Timestamp(END).timestamp())
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
        f"?period1={p1}&period2={p2}&interval=1d&events=div%2Csplit"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                payload = json.loads(r.read().decode())
            res = payload["chart"]["result"][0]
            ts = res["timestamp"]
            adj = res["indicators"]["adjclose"][0]["adjclose"]
            idx = pd.to_datetime(ts, unit="s").normalize()
            s = pd.Series(adj, index=idx).dropna()
            s = s[~s.index.duplicated(keep="last")]
            s.to_csv(path, header=["close"])
            return s.astype(float)
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None


def load_panel() -> pd.DataFrame:
    cols = {}
    for t in UNIVERSE:
        s = _fetch(t)
        if s is not None and len(s) > 500:
            cols[t] = s
    return pd.DataFrame(cols).sort_index()


def backtest(
    px: pd.DataFrame,
    lookback: int = 252,
    vol_lookback: int = 63,
    target_vol: float = 0.10,
    max_leverage: float = 3.0,
    cost_bps: float = 5.0,
    long_short: bool = False,
) -> dict:
    rets = px.pct_change()
    # month-end rebalance dates
    me = px.resample("ME").last().index
    me = [d for d in me if d in px.index or True]
    rebal = px.groupby(pd.Grouper(freq="ME")).apply(lambda d: d.index[-1])

    sig = px / px.shift(lookback) - 1.0
    vol = rets.rolling(vol_lookback).std() * math.sqrt(252)

    weights = pd.DataFrame(0.0, index=px.index, columns=px.columns)
    n = len(px.columns)
    for d in rebal:
        if d not in px.index:
            continue
        s = sig.loc[d]
        v = vol.loc[d]
        if s.isna().all() or v.isna().all():
            continue
        raw = pd.Series(0.0, index=px.columns)
        for c in px.columns:
            if pd.isna(s[c]) or pd.isna(v[c]) or v[c] <= 0:
                continue
            direction = 1.0 if s[c] > 0 else (-1.0 if long_short else 0.0)
            if direction == 0.0:
                continue
            raw[c] = direction * (1.0 / v[c]) / n
        if raw.abs().sum() == 0:
            continue
        # ex-ante portfolio vol from trailing covariance, then scale to target
        hist = rets.loc[:d].tail(vol_lookback)
        hist = hist[raw.index]
        cov = hist.cov().values * 252.0
        wv = raw.values
        ex_ante = float(np.sqrt(max(wv @ cov @ wv, 1e-12)))
        scale = target_vol / ex_ante
        raw = raw * scale
        gross = raw.abs().sum()
        if gross > max_leverage and gross > 0:
            raw = raw * (max_leverage / gross)
        weights.loc[d] = raw
    weights = weights.replace(0.0, np.nan).ffill().fillna(0.0)

    # shift so we trade on the close of the rebalance day, earn next day
    w = weights.shift(1).fillna(0.0)
    gross_ret = (w * rets).sum(axis=1)
    turnover = (w - w.shift(1)).abs().sum(axis=1)
    costs = turnover * (cost_bps / 10000.0)
    net = gross_ret - costs
    net = net.dropna()
    return {"net": net, "weights": w, "turnover": turnover}


def stats(net: pd.Series, label: str) -> dict:
    eq = (1 + net).cumprod()
    yrs = (net.index[-1] - net.index[0]).days / 365.25
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    dd = (eq / eq.cummax() - 1).min()
    vol = net.std() * math.sqrt(252)
    sharpe = net.mean() / net.std() * math.sqrt(252) if net.std() > 0 else 0.0
    return {
        "label": label,
        "start": str(net.index[0].date()),
        "end": str(net.index[-1].date()),
        "years": round(yrs, 2),
        "cagr": round(cagr, 4),
        "max_dd": round(dd, 4),
        "vol": round(vol, 4),
        "sharpe": round(sharpe, 2),
        "terminal_x": round(float(eq.iloc[-1]), 2),
    }


def main() -> None:
    px = load_panel()
    print(f"panel: {px.shape[0]} rows x {px.shape[1]} cols  {px.index[0].date()}..{px.index[-1].date()}")
    print("tickers:", ",".join(px.columns))
    out = {"panel": {"rows": int(px.shape[0]), "cols": int(px.shape[1]),
                     "start": str(px.index[0].date()), "end": str(px.index[-1].date())},
           "runs": []}
    for lev in (1.0, 2.0, 3.0, 4.0):
        for tv in (0.10, 0.15, 0.20):
            r = backtest(px, target_vol=tv, max_leverage=lev)
            net = r["net"]
            full = stats(net, f"lev{lev}_tv{tv}_full")
            dev = stats(net[net.index < "2018-01-01"], f"lev{lev}_tv{tv}_dev")
            hold = stats(net[net.index >= "2018-01-01"], f"lev{lev}_tv{tv}_holdout")
            out["runs"].append({"full": full, "dev": dev, "holdout": hold})
            print(f"lev={lev} tv={tv}  full CAGR {full['cagr']:+.2%} DD {full['max_dd']:+.2%} "
                  f"Sharpe {full['sharpe']}  | dev {dev['cagr']:+.2%}  holdout {hold['cagr']:+.2%}")
    os.makedirs("results", exist_ok=True)
    with open("results/tsmom.json", "w") as f:
        json.dump(out, f, indent=1)
    print("wrote results/tsmom.json")


if __name__ == "__main__":
    main()
