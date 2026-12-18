"""Stage A: does overnight order-flow pressure exist, and is it capacity-conditioned?

Cheap proxy test using only free daily OHLCV. We cannot see odd-lot flow without
Alpaca keys, so we proxy "buying pressure during the session" with two standard
observables that are known to correlate with signed order flow:

    r_intra = close/open - 1        (where the session closed relative to its open)
    clv     = (close - low)/(high - low)   (close location value, 0..1)

and we proxy the spec's capacity ratio V/A with

    vr = dollar_volume_t / median(dollar_volume, 20)

The mechanism claim under test is:

    H1  high buying pressure at the close predicts a positive close-to-open return
    H2  the effect is stronger when demand is large relative to normal capacity
        (i.e. it is conditioned by vr, not uniform)

If H1 fails, the whole design is dead and we stop. If H1 holds but H2 fails, the
proprietary term in the spec is doing no work and we are left with the published
effect, which is not enough to clear 24-26bps.

Outputs results/stage_a_overnight.json
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "stage_a"
OUT = ROOT / "results" / "stage_a_overnight.json"

START = "2016-01-01"
END = "2025-12-31"
UA = {"User-Agent": "Mozilla/5.0"}


# ---------------------------------------------------------------- universe

def sp500_tickers() -> list[tuple[str, str]]:
    """Current S&P 500 constituents from Wikipedia, with listing venue.

    Survivorship-biased (today's members only) - noted in the output. The venue
    matters because the spec's cost model charges Nasdaq's opening auction 114
    vs NYSE's 17, so we want to be able to split on it.
    """
    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        html = r.read().decode("utf-8", "replace")
    block = html.split('id="constituents"', 1)
    if len(block) < 2:
        raise RuntimeError("constituents table not found")
    body = block[1][:600_000]
    found = re.findall(r"quote/(XNYS|XNAS):([A-Z][A-Z.\-]{0,6})\"", body)
    seen, out = set(), []
    for venue, t in found:
        t = t.replace(".", "-")
        if t not in seen:
            seen.add(t)
            out.append((t, "NYSE" if venue == "XNYS" else "NASDAQ"))
    return out


# ---------------------------------------------------------------- prices

def fetch(ticker: str) -> pd.DataFrame | None:
    path = CACHE / f"{ticker}.csv"
    if path.exists():
        try:
            df = pd.read_csv(path, index_col=0, parse_dates=True)
            return df if len(df) > 200 else None
        except Exception:
            return None

    p1 = int(pd.Timestamp(START).timestamp())
    p2 = int(pd.Timestamp(END).timestamp())
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{ticker}?period1={p1}&period2={p2}&interval=1d&events=div,split"
    )
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read().decode())["chart"]["result"][0]
    except Exception:
        return None

    ts = res.get("timestamp")
    q = res["indicators"]["quote"][0]
    adj = res["indicators"].get("adjclose", [{}])[0].get("adjclose")
    if not ts or adj is None:
        return None

    df = pd.DataFrame(
        {
            "open": q["open"],
            "high": q["high"],
            "low": q["low"],
            "close": q["close"],
            "volume": q["volume"],
            "adjclose": adj,
        },
        index=pd.to_datetime(ts, unit="s", utc=True).tz_convert("America/New_York").normalize(),
    )
    df = df.dropna()
    if len(df) < 200:
        return None

    # put open/high/low on the same total-return scale as adjclose so that
    # overnight and intraday returns are internally consistent
    factor = df["adjclose"] / df["close"]
    for c in ("open", "high", "low"):
        df[c] = df[c] * factor
    df["close"] = df["adjclose"]
    df = df[["open", "high", "low", "close", "volume"]]
    df.index.name = "date"

    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_csv(path)
    return df


def build_panel(tickers: list[tuple[str, str]]) -> pd.DataFrame:
    rows = []
    for i, (t, venue) in enumerate(tickers, 1):
        df = fetch(t)
        if df is None:
            continue
        d = df.copy()
        d["ticker"] = t
        d["venue"] = venue
        # overnight return realised at the NEXT open
        d["on_next"] = d["open"].shift(-1) / d["close"] - 1.0
        d["r_intra"] = d["close"] / d["open"] - 1.0
        rng = (d["high"] - d["low"]).replace(0, np.nan)
        d["clv"] = (d["close"] - d["low"]) / rng
        d["dvol"] = d["close"] * d["volume"]
        d["dvol_med"] = d["dvol"].rolling(20).median()
        d["vr"] = d["dvol"] / d["dvol_med"]
        d["price"] = d["close"]
        rows.append(d.reset_index())
        if i % 50 == 0:
            print(f"  fetched {i}/{len(tickers)}", flush=True)
        time.sleep(0.12)
    if not rows:
        raise RuntimeError("no data")
    panel = pd.concat(rows, ignore_index=True)
    return panel


# ---------------------------------------------------------------- tests

def decile_table(panel: pd.DataFrame, signal: str, label: str) -> dict:
    """Cross-sectional decile sort on `signal`, mean next-overnight return."""
    d = panel.dropna(subset=[signal, "on_next"]).copy()
    d = d[d["price"].between(10, 200)]
    d = d[d["dvol_med"] >= 25e6]
    if d.empty:
        return {"label": label, "n": 0}

    d["dec"] = d.groupby("date")[signal].transform(
        lambda s: pd.qcut(s.rank(method="first"), 10, labels=False, duplicates="drop")
        if s.notna().sum() >= 30 else np.nan
    )
    d = d.dropna(subset=["dec"])
    g = d.groupby("dec")["on_next"].agg(["mean", "count"])
    bps = (g["mean"] * 1e4).round(2)

    top = d[d["dec"] == d["dec"].max()]["on_next"]
    bot = d[d["dec"] == d["dec"].min()]["on_next"]
    spread_bps = round((top.mean() - bot.mean()) * 1e4, 2)
    t_stat = np.nan
    if len(top) > 30 and len(bot) > 30:
        se = np.sqrt(top.var(ddof=1) / len(top) + bot.var(ddof=1) / len(bot))
        t_stat = round(float((top.mean() - bot.mean()) / se), 2) if se > 0 else np.nan

    return {
        "label": label,
        "n": int(len(d)),
        "decile_bps": {int(k): float(v) for k, v in bps.items()},
        "top_minus_bottom_bps": spread_bps,
        "t_stat": t_stat,
        "top_mean_bps": round(float(top.mean()) * 1e4, 2),
    }


def conditioned(panel: pd.DataFrame, signal: str, cond: str, label: str) -> dict:
    """Top-decile overnight return, split into terciles of `cond`."""
    d = panel.dropna(subset=[signal, "on_next", cond]).copy()
    d = d[d["price"].between(10, 200)]
    d = d[d["dvol_med"] >= 25e6]
    if d.empty:
        return {"label": label, "n": 0}

    d["dec"] = d.groupby("date")[signal].transform(
        lambda s: pd.qcut(s.rank(method="first"), 10, labels=False, duplicates="drop")
        if s.notna().sum() >= 30 else np.nan
    )
    d = d.dropna(subset=["dec"])
    top = d[d["dec"] == d["dec"].max()].copy()
    top["terc"] = top.groupby("date")[cond].transform(
        lambda s: pd.qcut(s.rank(method="first"), 3, labels=False, duplicates="drop")
        if s.notna().sum() >= 15 else np.nan
    )
    top = top.dropna(subset=["terc"])
    g = top.groupby("terc")["on_next"].agg(["mean", "count"])
    return {
        "label": label,
        "n": int(len(top)),
        "tercile_bps": {int(k): round(float(v) * 1e4, 2) for k, v in g["mean"].items()},
        "tercile_n": {int(k): int(v) for k, v in g["count"].items()},
    }


def main() -> None:
    print("universe...", flush=True)
    tickers = sp500_tickers()
    print(f"  {len(tickers)} tickers", flush=True)
    if not tickers:
        raise RuntimeError("universe empty")

    print("prices...", flush=True)
    panel = build_panel(tickers)
    print(f"  panel {panel.shape}, {panel['ticker'].nunique()} names, "
          f"{panel['date'].min().date()}..{panel['date'].max().date()}", flush=True)

    res = {
        "panel_rows": int(len(panel)),
        "names": int(panel["ticker"].nunique()),
        "start": str(panel["date"].min().date()),
        "end": str(panel["date"].max().date()),
        "note": "S&P500 current constituents: survivorship-biased. Daily OHLCV proxy, "
                "no odd-lot flow. Mechanism check only.",
        "tests": [],
    }

    res["tests"].append(decile_table(panel, "r_intra", "intraday return -> next overnight"))
    res["tests"].append(decile_table(panel, "clv", "close location value -> next overnight"))
    res["tests"].append(decile_table(panel, "vr", "volume ratio -> next overnight"))

    res["conditioning"] = [
        conditioned(panel, "r_intra", "vr", "r_intra top decile, by volume ratio"),
        conditioned(panel, "clv", "vr", "clv top decile, by volume ratio"),
        conditioned(panel, "r_intra", "dvol_med", "r_intra top decile, by liquidity"),
    ]

    # baseline: unconditional mean overnight return, for reference
    d = panel.dropna(subset=["on_next"])
    d = d[d["price"].between(10, 200)]
    d = d[d["dvol_med"] >= 25e6]
    res["baseline_overnight_bps"] = round(float(d["on_next"].mean()) * 1e4, 2)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=2))

    print("\n=== baseline overnight bps:", res["baseline_overnight_bps"])
    for t in res["tests"]:
        print(f"\n{t['label']}  n={t['n']}")
        print("  deciles bps:", t["decile_bps"])
        print(f"  top-bottom {t['top_minus_bottom_bps']} bps  t={t['t_stat']}")
    for c in res["conditioning"]:
        print(f"\n{c['label']}  n={c['n']}")
        print("  terciles bps:", c["tercile_bps"])
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
