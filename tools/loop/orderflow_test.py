"""Does odd-lot order flow carry the overnight drift? The decisive test.

Stage A showed daily OHLCV cannot get near the 24-26 bps/position hurdle. The one
untested mechanism was real odd-lot flow: retail-ish prints that are too small to
be arbitraged, positioned at the close and unwound into the next morning.

Three questions, in order of how much they matter:
  1. persistence  - does close-window imbalance predict next-morning imbalance?
  2. prediction   - does close-window imbalance predict the overnight return?
  3. money        - what is the after-tax CAGR of trading the top decile?
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
FLOW = ROOT / "data" / "orderflow" / "flow.jsonl"
CACHE = ROOT / "data" / "stage_a"
OUT = ROOT / "results" / "orderflow_test.json"


def load_flow() -> pd.DataFrame:
    recs = []
    for line in FLOW.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if "error" in r or "close" not in r or "pre" not in r:
            continue
        recs.append({
            "symbol": r["symbol"],
            "day": r["day"],
            "close_imb": r["close"].get("imb"),
            "pre_imb": r["pre"].get("imb"),
            "close_signed": r["close"].get("signed_share"),
            "pre_signed": r["pre"].get("signed_share"),
            "close_odd_sh": r["close"].get("odd_shares"),
            "pre_odd_sh": r["pre"].get("odd_shares"),
        })
    df = pd.DataFrame(recs)
    df["day"] = pd.to_datetime(df["day"])
    return df


def load_panel(symbols: list[str]) -> pd.DataFrame:
    frames = []
    for s in symbols:
        p = CACHE / f"{s}.csv"
        if not p.exists():
            continue
        d = pd.read_csv(p)
        d["date"] = pd.to_datetime(d["date"], errors="coerce", utc=True)
        d["date"] = d["date"].dt.tz_localize(None).dt.normalize()
        d = d.dropna(subset=["date"]).sort_values("date")
        d["symbol"] = s
        # overnight return: today's close -> tomorrow's open
        d["on_ret"] = d["open"].shift(-1) / d["close"] - 1.0
        d["next_date"] = d["date"].shift(-1)
        frames.append(d[["symbol", "date", "next_date", "close", "open",
                         "on_ret", "volume"]])
    return pd.concat(frames, ignore_index=True)


def tstat(x: pd.Series) -> float:
    x = x.dropna()
    if len(x) < 3:
        return float("nan")
    return float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x))))


def decile_spread(df: pd.DataFrame, sig: str, ret: str) -> dict:
    d = df.dropna(subset=[sig, ret]).copy()
    if len(d) < 200:
        return {"n": len(d), "note": "too few"}
    d["dec"] = d.groupby("day")[sig].transform(
        lambda s: pd.qcut(s.rank(method="first"), 10, labels=False)
        if s.notna().sum() >= 20 else np.nan
    )
    g = d.dropna(subset=["dec"]).groupby("dec")[ret].agg(["mean", "count"])
    top = g.loc[9, "mean"] if 9 in g.index else np.nan
    bot = g.loc[0, "mean"] if 0 in g.index else np.nan
    spread = top - bot
    # per-day spread series for a proper t-stat
    per_day = (d.dropna(subset=["dec"])
               .groupby(["day", "dec"])[ret].mean().unstack())
    if 9 in per_day.columns and 0 in per_day.columns:
        series = per_day[9] - per_day[0]
        t = tstat(series)
    else:
        series, t = pd.Series(dtype=float), float("nan")
    return {
        "n": int(len(d)),
        "top_bps": round(float(top) * 1e4, 2),
        "bottom_bps": round(float(bot) * 1e4, 2),
        "spread_bps": round(float(spread) * 1e4, 2),
        "t": round(t, 2),
        "monotonic": bool(g["mean"].is_monotonic_increasing),
    }


def main() -> None:
    flow = load_flow()
    print(f"flow records: {len(flow)}  names {flow['symbol'].nunique()}  "
          f"days {flow['day'].nunique()}")
    print(f"mean signed share: close {flow['close_signed'].mean():.3f}  "
          f"pre {flow['pre_signed'].mean():.3f}")

    panel = load_panel(sorted(flow["symbol"].unique()))
    m = flow.merge(panel, left_on=["symbol", "day"],
                   right_on=["symbol", "date"], how="inner")
    print(f"joined: {len(m)} stock-days")

    # next-morning imbalance needs a shift within symbol
    m = m.sort_values(["symbol", "day"])
    m["pre_imb_next"] = m.groupby("symbol")["pre_imb"].shift(-1)

    res: dict = {"n_joined": int(len(m))}

    # 1. persistence
    sub = m.dropna(subset=["close_imb", "pre_imb_next"])
    res["persistence"] = {
        "n": int(len(sub)),
        "pearson": round(float(sub["close_imb"].corr(sub["pre_imb_next"])), 4),
        "spearman": round(float(sub["close_imb"].rank().corr(
            sub["pre_imb_next"].rank())), 4),
    }
    print(f"\n1. persistence close_imb -> next pre_imb: "
          f"r={res['persistence']['pearson']} "
          f"rho={res['persistence']['spearman']} (n={len(sub)})")

    # 2. prediction of the overnight return
    res["close_imb_to_on"] = decile_spread(m, "close_imb", "on_ret")
    res["pre_imb_to_on"] = decile_spread(m, "pre_imb", "on_ret")
    for k in ("close_imb_to_on", "pre_imb_to_on"):
        r = res[k]
        print(f"\n2. {k}: top {r.get('top_bps')} bps vs bottom "
              f"{r.get('bottom_bps')} bps, spread {r.get('spread_bps')} bps "
              f"t={r.get('t')} n={r.get('n')}")

    # 3. money: top decile by close_imb, equal weight, buy close sell next open
    d = m.dropna(subset=["close_imb", "on_ret"]).copy()
    d["dec"] = d.groupby("day")["close_imb"].transform(
        lambda s: pd.qcut(s.rank(method="first"), 10, labels=False)
        if s.notna().sum() >= 20 else np.nan
    )
    top = d[d["dec"] == 9]
    daily = top.groupby("day")["on_ret"].mean().dropna()
    gross_bps = float(daily.mean()) * 1e4
    res["top_decile"] = {
        "sessions": int(len(daily)),
        "gross_bps": round(gross_bps, 2),
        "t": round(tstat(daily), 2),
        "hit_rate": round(float((daily > 0).mean()), 3),
    }
    print(f"\n3. top decile by close_imb: {gross_bps:.2f} bps/session gross, "
          f"t={res['top_decile']['t']}, hit {res['top_decile']['hit_rate']:.1%}, "
          f"{len(daily)} sessions")

    # after-tax CAGR at a few cost assumptions
    def cagr(net_bps: float, sessions: int) -> float:
        return ((1 + net_bps / 1e4) ** (252 / sessions * sessions) - 1) * 100

    scen = {}
    for label, cost in (("zero", 0.0), ("retail 1.5bps", 1.5),
                        ("spec NYSE 5.18", 5.18), ("spec Nasdaq 14.31", 14.31)):
        net = gross_bps - cost
        pretax = ((1 + net / 1e4) ** 252 - 1) * 100
        scen[label] = {
            "net_bps": round(net, 2),
            "pretax_cagr": round(pretax, 2),
            "after_tax_cagr": round(pretax * 0.72, 2),
        }
    res["scenarios"] = scen
    print("\n   cost scenario -> net bps, pretax CAGR, after-tax CAGR")
    for k, v in scen.items():
        print(f"   {k:20s} {v['net_bps']:7.2f}  {v['pretax_cagr']:7.2f}%  "
              f"{v['after_tax_cagr']:7.2f}%")

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
