"""S&P 500 inclusion event study.

For every index addition since 2016, measure:
  pre   : close(start-1) -> close(start)          (announcement -> effective)
  post  : close(start)   -> close(start+20)       (after the forced buying)
  excess: the same window on SPY

The index-effect hypothesis is that index funds are forced to buy on the
effective date, so the stock rises into the effective date. If the pre-window
excess is large and stable, a strategy can enter at the announcement (roughly
start-5 trading days) and exit on the effective close.

Membership data: fja05680/sp500 (start/end intervals). Prices: Yahoo chart API.
Both free. This universe has no survivorship bias: delisted members are kept.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

MEMBERSHIP_URL = (
    "https://raw.githubusercontent.com/fja05680/sp500/master/"
    "sp500_ticker_start_end.csv"
)
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
UA = "Mozilla/5.0 (compatible; QuantTrader research)"


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", errors="replace")


def fetch_prices(symbol: str, start_ms: int, end_ms: int) -> pd.Series:
    url = (
        f"{CHART.format(sym=symbol)}?period1={start_ms}&period2={end_ms}"
        "&interval=1d&events=div%2Csplits"
    )
    try:
        payload = json.loads(fetch_text(url))
    except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError):
        return pd.Series(dtype=float)
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        return pd.Series(dtype=float)
    row = result[0]
    timestamps = row.get("timestamp") or []
    closes = ((row.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    values, dates = [], []
    for ts, close in zip(timestamps, closes):
        if isinstance(close, (int, float)):
            values.append(float(close))
            dates.append(pd.Timestamp(ts, unit="s").normalize())
    if not values:
        return pd.Series(dtype=float)
    return pd.Series(values, index=pd.DatetimeIndex(dates)).sort_index()


def stats(values):
    values = [v for v in values if v is not None and math.isfinite(v)]
    if len(values) < 3:
        return {"n": len(values), "mean": None, "median": None, "t": None, "positive": None}
    mean = sum(values) / len(values)
    ordered = sorted(values)
    median = ordered[len(ordered) // 2]
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    sem = math.sqrt(var / len(values))
    return {
        "n": len(values),
        "mean": mean,
        "median": median,
        "t": mean / sem if sem > 0 else None,
        "positive": sum(1 for v in values if v > 0) / len(values),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-year", type=int, default=2016)
    parser.add_argument("--end-year", type=int, default=2024)
    parser.add_argument("--pre-days", type=int, default=5)
    parser.add_argument("--post-days", type=int, default=20)
    parser.add_argument("--out", default="results/sp500_inclusion.json")
    args = parser.parse_args(argv)

    ram = pd.read_csv(
        io.StringIO(fetch_text(MEMBERSHIP_URL)),
    )
    ram["start_date"] = pd.to_datetime(ram["start_date"], errors="coerce")
    adds = ram[
        (ram["start_date"] >= pd.Timestamp(f"{args.start_year}-01-01"))
        & (ram["start_date"] <= pd.Timestamp(f"{args.end_year}-12-31"))
        & ram["start_date"].notna()
    ].copy()
    adds = adds.drop_duplicates(subset=["ticker", "start_date"])
    print(f"[incl] {len(adds)} additions to test", flush=True)

    start_ms = int(pd.Timestamp(f"{args.start_year - 1}-06-01").timestamp() * 1000)
    end_ms = int((pd.Timestamp.now() + pd.Timedelta(days=5)).timestamp() * 1000)
    spy = fetch_prices("SPY", start_ms, end_ms)

    pre, post, post_excess, pre_excess = [], [], [], []
    rows = []
    for i, row in adds.reset_index(drop=True).iterrows():
        ticker = str(row["ticker"]).strip().upper()
        effective = row["start_date"].normalize()
        prices = fetch_prices(ticker, start_ms, end_ms)
        if prices.empty:
            continue
        history = prices[prices.index < effective]
        if len(history) < args.pre_days + 1:
            continue
        entry = history.iloc[-args.pre_days - 1]
        last = history.iloc[-1]
        after = prices[prices.index >= effective]
        exit20 = after.iloc[args.post_days] if len(after) > args.post_days else None

        if entry <= 0:
            continue
        pre_ret = last / entry - 1.0
        post_ret = (exit20 / last - 1.0) if exit20 else None

        spy_pre = spy[spy.index <= effective]
        spy_entry = spy_pre.iloc[-args.pre_days - 1] if len(spy_pre) > args.pre_days else None
        spy_exit = spy_pre.iloc[-1]
        pre_exc = pre_ret - (spy_exit / spy_entry - 1.0) if spy_entry else None

        pre.append(pre_ret)
        if post_ret is not None:
            post.append(post_ret)
            spy_after = spy[spy.index >= effective]
            if len(spy_after) > args.post_days and post_ret is not None:
                spy_post = spy_after.iloc[args.post_days] / spy_after.iloc[0] - 1.0
                post_excess.append(post_ret - spy_post)
        if pre_exc is not None:
            pre_excess.append(pre_exc)
        rows.append(
            {
                "ticker": ticker,
                "effective": str(effective.date()),
                "pre_return": pre_ret,
                "pre_excess": pre_exc,
                "post_return": post_ret,
            }
        )
        if i % 25 == 0:
            print(f"[incl] {i}/{len(adds)}", flush=True)
        time.sleep(0.12)

    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "params": {
            "start_year": args.start_year,
            "end_year": args.end_year,
            "pre_days": args.pre_days,
            "post_days": args.post_days,
        },
        "universe": {"membership_source": MEMBERSHIP_URL, "survivorship_biased": False},
        "additions": len(rows),
        "pre": stats(pre),
        "pre_excess": stats(pre_excess),
        "post": stats(post),
        "post_excess": stats(post_excess),
        "rows": rows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    for key in ("pre", "pre_excess", "post", "post_excess"):
        s = payload[key]
        print(
            f"{key:12s} n={s['n']:>4} mean {(s['mean'] or 0)*100:6.2f}% "
            f"median {(s['median'] or 0)*100:6.2f}% t {s['t'] or 0:5.2f} "
            f"positive {s['positive'] or 0:.1%}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
