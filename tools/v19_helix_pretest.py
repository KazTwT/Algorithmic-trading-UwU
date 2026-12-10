"""V19 HELIX pre-test.

Decisive experiment named by the council: does as-filed net share-retirement
velocity carry residual forward-return alpha after controlling for 12-1
momentum, size, profitability and a book/asset value proxy?

Data
----
- SEC FSDS panel: $SEC_FUNDAMENTALS_DIR/panel.csv.gz (as-filed, `accepted`).
- Prices: /tmp/v19_stocks/<TICKER>.csv (Yahoo snapshot, survivorship-biased).

Point-in-time
-------------
Every fundamental fact is used only on the first session strictly after its
`accepted` timestamp. Restatements are excluded (`prevrpt=0`). First filing per
(cik, period, adsh) wins.

Signal
------
velocity = (shares_prev - shares_now) / shares_prev over a ~365-day gap using
`CommonStockSharesOutstanding` (qtrs=0). Positive = net retirement. No current
ADV or current-price denominator, so the short-term-reversal leak is removed.

Kill rule (fixed by council)
----------------------------
KILL if the velocity coefficient on forward 12m return is < +3pp/yr equivalent
OR |t| < 2 OR velocity alpha is negative. Survivorship-biased; non-promotable.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import re
import sys

import numpy as np
import pandas as pd

TAGS = {
    "CommonStockSharesOutstanding",
    "StockholdersEquity",
    "Assets",
    "NetCashProvidedByUsedInOperatingActivities",
}
STOP = {
    "inc", "corp", "corporation", "co", "company", "holdings", "holding",
    "group", "the", "plc", "ltd", "limited", "class",
}
ALIAS = {"XOM": 34088}


def _tokens(s: str) -> set[str]:
    s = s.lower().replace(".", " ").replace(",", " ")
    return {t for t in re.split(r"[^a-z0-9]+", s) if t and t not in STOP and not t.isdigit()}


def _load_facts(panel_path: str, cik_set: set[int]) -> pd.DataFrame:
    rows = []
    with gzip.open(panel_path, "rt", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["tag"] not in TAGS:
                continue
            try:
                cik = int(float(row["cik"]))
            except ValueError:
                continue
            if cik not in cik_set:
                continue
            rows.append(row)
    cols = ["cik", "name", "tag", "period", "qtrs", "accepted", "value",
            "adsh", "prevrpt"]
    df = pd.DataFrame(rows)[cols]
    df["cik"] = df["cik"].astype(int)
    df["acc"] = pd.to_datetime(df["accepted"], errors="coerce")
    df["period"] = pd.to_datetime(df["period"], format="%Y%m%d", errors="coerce")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df["qtrs"] = pd.to_numeric(df["qtrs"], errors="coerce")
    df["prevrpt"] = pd.to_numeric(df["prevrpt"], errors="coerce")
    return df


def _cik_map(panel: pd.DataFrame, stocks_dir: str) -> dict[str, int]:
    tickers = [f[:-4] for f in os.listdir(stocks_dir)
               if f.endswith(".csv") and f != "SPY.csv"]
    tick_json = os.path.join(os.path.dirname(stocks_dir), "v19_company_tickers.json")
    # fall back to the FSDS copy that ships with the panel bundle
    if not os.path.exists(tick_json):
        tick_json = os.path.join(os.environ["SEC_FUNDAMENTALS_DIR"], "company_tickers.json")
    with open(tick_json) as fh:
        meta = json.load(fh)
    title = {v["ticker"]: v["title"] for v in meta.values()}
    names = panel.groupby(["cik", "name"]).size().reset_index(name="n")
    out = {}
    for t in tickers:
        if t in ALIAS:
            out[t] = ALIAS[t]
            continue
        tt = _tokens(title.get(t, t))
        if not tt:
            continue
        names["_jac"] = names["name"].map(lambda n: len(tt & _tokens(n)) / max(1, len(tt | _tokens(n))))
        names["_score"] = names["_jac"] + names["n"].clip(upper=5000) / 5000 * 0.15
        best = names.sort_values("_score", ascending=False).iloc[0]
        if best["_jac"] > 0:
            out[t] = int(best["cik"])
    return out


def _dedup(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    return (df.sort_values(["cik", "period", "acc"])
              .drop_duplicates(cols, keep="first"))


def _velocity(shares: pd.DataFrame, cik_to_ticker: dict[int, str]) -> pd.DataFrame:
    out = []
    for cik, g in shares.groupby("cik"):
        g = g.sort_values("period").reset_index(drop=True)
        dates = g["period"].values.astype("datetime64[D]")
        for i in range(len(g)):
            now = g["value"].iloc[i]
            if not np.isfinite(now) or now < 1e5:
                continue
            gap = (dates[i] - dates[:i]).astype("timedelta64[D]").astype(int)
            mask = (gap >= 300) & (gap <= 430)
            if not mask.any():
                continue
            j = int(np.where(mask)[0][-1])
            prev = g["value"].iloc[j]
            if not np.isfinite(prev) or prev < 1e5:
                continue
            vel = (prev - now) / prev
            if not (-0.5 <= vel <= 1.0):
                continue
            out.append((cik, cik_to_ticker[cik], g["period"].iloc[i],
                        g["acc"].iloc[i], vel))
    return pd.DataFrame(out, columns=["cik", "ticker", "period", "acc", "velocity"])


def _asof(base: pd.DataFrame, extra: pd.DataFrame, col: str) -> pd.DataFrame:
    pieces = []
    for cik, g in base.groupby("cik"):
        right = extra[extra["cik"] == cik].sort_values("period")
        pieces.append(pd.merge_asof(g.sort_values("period"), right[["period", col]],
                                    on="period", direction="backward",
                                    tolerance=pd.Timedelta(days=120)))
    return pd.concat(pieces)


def _price_series(path: str) -> pd.DataFrame:
    d = pd.read_csv(path, header=None, skiprows=1,
                    names=["date", "open", "high", "low", "close", "volume", "adjclose"])
    d["date"] = pd.to_datetime(d["date"], errors="coerce")
    return d.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)


def _forward(px: dict[str, pd.DataFrame], ticker: str, dt, hold: int) -> float:
    d = px.get(ticker)
    if d is None:
        return np.nan
    i = int(d["date"].searchsorted(dt, side="left"))
    if i + hold >= len(d) or i < 0 or d["adjclose"].iloc[i] <= 0:
        return np.nan
    return float(d["adjclose"].iloc[i + hold] / d["adjclose"].iloc[i] - 1)


def _mom(px: dict[str, pd.DataFrame], ticker: str, dt) -> float:
    d = px.get(ticker)
    if d is None:
        return np.nan
    i = int(d["date"].searchsorted(dt, side="left"))
    if i - 252 < 0:
        return np.nan
    return float(d["adjclose"].iloc[i - 21] / d["adjclose"].iloc[i - 252] - 1)


def _ols_cluster(y: np.ndarray, x: np.ndarray, group: np.ndarray):
    X = np.column_stack([np.ones(len(y)), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    xtx_inv = np.linalg.inv(X.T @ X)
    meat = np.zeros((X.shape[1], X.shape[1]))
    for g in np.unique(group):
        u = X[group == g].T @ resid[group == g]
        meat += np.outer(u, u)
    n, k = X.shape
    G = len(np.unique(group))
    cov = xtx_inv @ meat @ xtx_inv * (G / (G - 1) * (n - 1) / (n - k))
    return beta, np.sqrt(np.diag(cov))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default=os.path.join(
        os.environ.get("SEC_FUNDAMENTALS_DIR", "data/sec_fundamentals"), "panel.csv.gz"))
    ap.add_argument("--stocks", default="/tmp/v19_stocks")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(args.panel):
        print(json.dumps({"error": "missing panel", "path": args.panel}))
        return 2

    return _run(args, None)


def _run(args, _unused):
    # two-pass: discover tickers, then filter facts to mapped ciks
    tickers = [f[:-4] for f in os.listdir(args.stocks)
               if f.endswith(".csv") and f != "SPY.csv"]
    tick_json = os.path.join(os.environ.get("SEC_FUNDAMENTALS_DIR", "data/sec_fundamentals"),
                             "company_tickers.json")
    with open(tick_json) as fh:
        meta = json.load(fh)
    title = {v["ticker"]: v["title"] for v in meta.values()}

    # scan names + ciks once
    names = []
    with gzip.open(args.panel, "rt", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["tag"] != "Assets":
                continue
            try:
                names.append((int(float(row["cik"])), row["name"]))
            except ValueError:
                continue
    name_df = pd.DataFrame(names, columns=["cik", "name"]).drop_duplicates()

    cik_map = {}
    for t in tickers:
        if t in ALIAS:
            cik_map[t] = ALIAS[t]
            continue
        tt = _tokens(title.get(t, t))
        if not tt:
            continue
        best, best_score = None, 0.0
        for cik, nm in name_df.itertuples(index=False):
            nt = _tokens(nm)
            if not nt:
                continue
            jac = len(tt & nt) / max(1, len(tt | nt))
            if jac > best_score:
                best, best_score = int(cik), jac
        if best is not None:
            cik_map[t] = best
    cik_to_ticker = {v: k for k, v in cik_map.items()}

    facts = _load_facts(args.panel, cik_set=set(cik_map.values()))
    facts = facts[(facts["prevrpt"] == 0) & facts["period"].notna() & facts["acc"].notna()]

    shares = _dedup(facts[(facts["tag"] == "CommonStockSharesOutstanding") &
                          (facts["qtrs"] == 0)][["cik", "period", "acc", "value"]].dropna(),
                    ["cik", "period"])
    equity = _dedup(facts[(facts["tag"] == "StockholdersEquity") & (facts["qtrs"] == 0)]
                    [["cik", "period", "acc", "value"]].dropna(), ["cik", "period"]) \
        .rename(columns={"value": "equity"})
    assets = _dedup(facts[(facts["tag"] == "Assets") & (facts["qtrs"] == 0)]
                    [["cik", "period", "acc", "value"]].dropna(), ["cik", "period"]) \
        .rename(columns={"value": "assets"})
    cfo = _dedup(facts[(facts["tag"] == "NetCashProvidedByUsedInOperatingActivities") &
                       (facts["qtrs"] == 4)][["cik", "period", "acc", "value"]].dropna(),
                 ["cik", "period"]).rename(columns={"value": "cfo"})

    print("DBG", len(cik_map), len(facts), len(shares), file=sys.stderr)
    vel = _velocity(shares, cik_to_ticker)
    print("DBG vel", len(vel), file=sys.stderr)
    vel = _asof(vel, equity, "equity")
    vel = _asof(vel, assets, "assets")
    vel = _asof(vel, cfo, "cfo")

    px = {}
    for t in vel["ticker"].unique():
        p = os.path.join(args.stocks, t + ".csv")
        if os.path.exists(p):
            px[t] = _price_series(p)

    vel["trade_dt"] = vel["acc"] + pd.Timedelta(days=1)
    vel["fwd6"] = [_forward(px, t, d, 126) for t, d in zip(vel["ticker"], vel["trade_dt"])]
    vel["fwd12"] = [_forward(px, t, d, 252) for t, d in zip(vel["ticker"], vel["trade_dt"])]
    vel["mom12_1"] = [_mom(px, t, d) for t, d in zip(vel["ticker"], vel["trade_dt"])]
    vel["logassets"] = np.log(vel["assets"].clip(lower=1))
    vel["cfo_a"] = vel["cfo"] / vel["assets"]
    vel["book_assets"] = vel["equity"] / vel["assets"]
    vel = vel.replace([np.inf, -np.inf], np.nan).dropna(
        subset=["fwd6", "fwd12", "velocity", "mom12_1", "logassets", "cfo_a", "book_assets"])
    for c in ["velocity", "cfo_a", "book_assets", "mom12_1"]:
        lo, hi = vel[c].quantile([0.01, 0.99])
        vel[c] = vel[c].clip(lo, hi)
    vel["yq"] = vel["period"].dt.year * 4 + ((vel["period"].dt.month - 1) // 3 + 1)

    result = {"n_obs": int(len(vel)), "n_names": int(vel["ticker"].nunique()),
              "map_coverage": f"{len(cik_map)}/{len(tickers)}", "models": {}}
    for target in ["fwd6", "fwd12"]:
        y = vel[target].values
        x = vel[["velocity", "mom12_1", "logassets", "cfo_a", "book_assets"]].values
        x = np.column_stack([x, (vel["period"].dt.year == 2020).astype(float),
                             (vel["period"].dt.year == 2022).astype(float)])
        beta, se = _ols_cluster(y, x, vel["yq"].values)
        labels = ["const", "velocity", "mom12_1", "logassets", "cfo_a",
                  "book_assets", "d2020", "d2022"]
        b2, se2 = _ols_cluster(y, vel["velocity"].values[:, None], vel["yq"].values)
        result["models"][target] = {
            "clusters": int(vel["yq"].nunique()),
            "coef": {l: round(float(b), 5) for l, b in zip(labels, beta)},
            "t": {l: round(float(b / s), 3) for l, b, s in zip(labels, beta, se)},
            "raw_velocity_beta": round(float(b2[1]), 5),
            "raw_velocity_t": round(float(b2[1] / se2[1]), 3),
            "velocity_quintile_mean": [round(float(v), 4) for v in
                                       vel.groupby(pd.qcut(vel["velocity"], 5,
                                                           labels=False, duplicates="drop"))[target].mean()],
        }

    m = result["models"]["fwd12"]
    vbeta, vt = m["raw_velocity_beta"], m["raw_velocity_t"]
    result["verdict"] = ("KILL" if (vbeta < 0.03 or abs(vt) < 2) else "CONTINUE")
    result["note"] = ("survivorship-biased snapshot; non-promotable. "
                      "Signal sign is opposite to HELIX thesis." if vbeta < 0 else "")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
