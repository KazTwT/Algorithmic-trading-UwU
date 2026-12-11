"""V19 SHRINK — share-supply contraction / buyback order-flow (builder invention).

Observed market behaviour (the data-generating process this engine starts from):
a company that retires its own shares with cash is a persistent, mechanical BUYER
of its own float.  Corporate buyback programs execute over quarters, so the float
shrinks slowly and predictably; the market prices the EPS effect but historically
under-reacts to the cumulative *quantity* of shares retired.  The return engine is
therefore the share-supply contraction itself (buyback cash intensity), not price
trend, not volatility, and not a cross-sectional return rank.

Why it should persist after costs: the bid is not informational -- it is a
corporate-finance cash commitment that continues after the announcement, and the
shrinkage raises per-share earnings arithmetic independent of the business cycle.
The edge is the durable order flow, so it survives the spread a momentum or
volatility tilt would not.

Closest banned families (declared): cross-sectional momentum (buyback winners are
often past winners) and low-volatility (large stable repurchasers).  It is
genuinely different because the conditioning variable is the cash amount of
shares retired (`PaymentsForRepurchaseOfCommonStock` / CFO), a balance-sheet
supply channel -- not a past-return or volatility rank.

Data note: the committed 69-stock CSVs label columns
``...,close,adjclose,volume`` but actually store ``...,close,volume,adjclose``
(verified 69/69; AAPL 2010-01-04 col5=493,729,600 is volume, col7=6.396 is the
adjusted close).  `_load_px` reads the LAST column as the adjusted price.

NON-PROMOTABLE: the 69-name snapshot is survivorship-biased and the price files
have no point-in-time membership.  All numbers are diagnostic Stage-A only.

Reproduce::

    python tools/v19_shrink.py --start 2011-07-01 --end 2024-12-31 \
        --cost-bps 10 --cost-multiplier 2.0 --arm session --ablation --json
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STOCKS = Path("/tmp/v19_stocks")
DEFAULT_PANEL = ROOT / "data" / "sec_fundamentals" / "panel.csv.gz"
DEFAULT_TICKERS = ROOT / "data" / "sec_fundamentals" / "company_tickers.json"

TAGS = {
    "NetCashProvidedByUsedInOperatingActivities": "cfo",
    "PaymentsForRepurchaseOfCommonStock": "bb",
    "PaymentsToAcquirePropertyPlantAndEquipment": "capex",
    "DepreciationDepletionAndAmortization": "da",
}


@dataclass
class Result:
    name: str
    equity: pd.Series
    stats: dict = field(default_factory=dict)
    overnight: pd.Series | None = None
    intraday: pd.Series | None = None


def _load_px(stocks_dir: Path, ticker: str) -> pd.DataFrame:
    df = pd.read_csv(stocks_dir / f"{ticker}.csv")
    idx = pd.to_datetime(df["date"])
    # committed snapshot is mislabeled: the LAST column is the adjusted close
    adj = pd.to_numeric(df.iloc[:, -1], errors="coerce")
    opn = pd.to_numeric(df["open"], errors="coerce")
    raw = pd.to_numeric(df["close"], errors="coerce")
    out = pd.DataFrame({"open": opn.to_numpy(), "adj": adj.to_numpy(),
                        "raw": raw.to_numpy()}, index=idx)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out.dropna()


def load_prices(stocks_dir: Path) -> dict[str, pd.DataFrame]:
    return {p.stem: _load_px(stocks_dir, p.stem)
            for p in sorted(Path(stocks_dir).glob("*.csv"))}


def load_fundamentals(panel: Path, stocks_dir: Path) -> pd.DataFrame:
    tickers = [p.stem for p in sorted(Path(stocks_dir).glob("*.csv"))]
    raw = json.loads(DEFAULT_TICKERS.read_text())
    t2c = {str(v["ticker"]).upper(): str(v["cik_str"]) for v in raw.values()}
    c2t = {t2c[t.upper()]: t for t in tickers if t.upper() in t2c}

    keep = []
    for ch in pd.read_csv(panel, chunksize=1_000_000, dtype=str,
                          keep_default_na=False):
        ch = ch[ch["tag"].isin(TAGS)]
        if len(ch):
            keep.append(ch)
    df = pd.concat(keep, ignore_index=True)
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df["qtrs"] = pd.to_numeric(df["qtrs"], errors="coerce")
    df["accepted"] = pd.to_datetime(df["accepted"], errors="coerce")
    df["ddate"] = pd.to_datetime(df["ddate"], format="%Y%m%d", errors="coerce")
    df["cik"] = df["cik"].astype(str)
    df = df[df["cik"].isin(c2t) & (df["qtrs"] == 4)]
    df = df[df["value"].notna() & df["accepted"].notna()]
    df["tick"] = df["cik"].map(c2t)
    df["tag"] = df["tag"].map(TAGS)
    # keep every accepted version; the strategy joins accepted <= T (no lookahead)
    return df[["tick", "tag", "accepted", "value"]].sort_values("accepted")


def facts_asof(fund: pd.DataFrame, ticker: str, T: pd.Timestamp) -> dict:
    g = fund[(fund["tick"] == ticker) & (fund["accepted"] <= T)]
    out = {}
    for tag, sub in g.groupby("tag"):
        out[tag] = float(sub.iloc[-1]["value"])
    return out


def classify(f: dict, durability: bool) -> str:
    need = ("cfo", "bb", "capex", "da")
    if not all(k in f for k in need) or f["bb"] <= 0 or f["cfo"] <= 0:
        return "ineligible"
    if f["bb"] > f["cfo"]:
        return "faux"  # debt/asset-funded shrink, not operating cash
    sustainable = (f["cfo"] >= f["bb"] + f["capex"]
                   and f["capex"] >= f["da"])
    if durability:
        return "sustain" if sustainable else "ineligible"
    return "sustain" if sustainable else "buyback"


def _rebalance_days(index: pd.DatetimeIndex, start: str, end: str) -> list:
    days = []
    for y in range(pd.Timestamp(start).year, pd.Timestamp(end).year + 1):
        nxt = [x for x in index if x >= pd.Timestamp(f"{y}-07-01")]
        if nxt:
            days.append(nxt[0])
    return days


def run_once(stocks_dir: Path, panel: Path, start: str, end: str,
             K: int = 5, cost_bps: float = 10.0, cost_multiplier: float = 1.0,
             arm: str = "session", overnight_extra_bps: float = 15.0,
             durability: bool = False, rank: str = "bb_cfo",
             leg: str = "long") -> Result:
    px = load_prices(stocks_dir)
    fund = load_fundamentals(panel, stocks_dir)
    tickers = list(px)
    alld = sorted(set().union(*[set(p.index) for p in px.values()]))
    alld = [x for x in alld if pd.Timestamp(start) <= x <= pd.Timestamp(end)]
    rebal = set(_rebalance_days(pd.DatetimeIndex(alld), start, end))

    holdings: dict[str, float] = {}
    eq = [1.0]
    tl = []
    on_leg = [0.0]
    in_leg = [0.0]
    cost = cost_bps / 1e4 * cost_multiplier
    extra_on = overnight_extra_bps / 1e4

    for i, day in enumerate(alld):
        turn = 0.0
        if day in rebal:
            scored = []
            for t in tickers:
                f = facts_asof(fund, t, day)
                c = classify(f, durability)
                if leg == "long" and c not in ("sustain", "buyback"):
                    continue
                if leg == "faux" and c != "faux":
                    continue
                denom = f.get("cfo", 0.0) if rank == "bb_cfo" else max(f.get("bb", 0.0), 1.0)
                key = f["bb"] / denom if denom > 0 else 0.0
                scored.append((key, t))
            scored.sort(reverse=True)
            newh = {t: 1.0 / K for _, t in scored[:K]} if scored else {}
            turn = sum(abs(newh.get(t, 0.0) - holdings.get(t, 0.0))
                       for t in set(newh) | set(holdings))
            holdings = newh

        if i > 0:
            if holdings:
                prev = alld[i - 1]
                r = 0.0
                on_r = 0.0
                in_r = 0.0
                for t, w in holdings.items():
                    p = px.get(t)
                    if p is None or day not in p.index or prev not in p.index:
                        continue
                    tot = p.loc[day, "adj"] / p.loc[prev, "adj"] - 1.0
                    on = p.loc[day, "open"] / p.loc[prev, "raw"] - 1.0
                    intr = p.loc[day, "raw"] / p.loc[day, "open"] - 1.0
                    r += w * tot
                    on_r += w * on
                    in_r += w * intr
                if arm == "overnight":
                    r = on_r
                    r -= turn * extra_on
                elif arm == "intraday":
                    r = in_r
                    r -= turn * 2.0 * (cost + extra_on)
                else:
                    # session-spanning: holds overnight; charge extra overnight spread
                    r -= turn * extra_on
                if arm not in ("overnight", "intraday"):
                    r -= turn * cost
                eq.append(eq[-1] * (1.0 + r))
                on_leg.append(on_r)
                in_leg.append(in_r)
            else:
                eq.append(eq[-1])
                on_leg.append(0.0)
                in_leg.append(0.0)
        tl.append(day)

    equity = pd.Series(eq, index=tl)
    return Result(name=f"{arm}:{leg}", equity=equity,
                  stats=summarize(equity),
                  overnight=pd.Series(on_leg, index=tl),
                  intraday=pd.Series(in_leg, index=tl))


def summarize(eq: pd.Series) -> dict:
    eq = eq.dropna()
    if len(eq) < 20:
        return {k: float("nan") for k in
                ("cagr", "max_drawdown", "worst_day", "worst_month",
                 "recovery_months")} | {"n_days": len(eq)}
    yrs = (eq.index[-1] - eq.index[0]).days / 365.25
    cagr = eq.iloc[-1] ** (1.0 / yrs) - 1.0 if eq.iloc[-1] > 0 else -1.0
    dd = eq / eq.cummax() - 1.0
    mdd = float(dd.min())
    trough = dd.idxmin()
    after = eq.loc[trough:]
    rec = after[after >= eq.loc[:trough].max()]
    rec_m = ((rec.index[0] - trough).days / 30.44) if len(rec) else float("nan")
    r = eq.pct_change().dropna()
    worst_day = float(r.min()) if len(r) else float("nan")
    m = (1.0 + r).resample("ME").prod() - 1.0
    worst_month = float(m.min()) if len(m) else float("nan")
    return {"cagr": float(cagr), "max_drawdown": mdd,
            "worst_day": worst_day, "worst_month": worst_month,
            "recovery_months": float(rec_m), "n_days": len(eq)}


def equal_weight_control(stocks_dir: Path, start: str, end: str,
                         cost_bps: float = 10.0,
                         cost_multiplier: float = 1.0) -> Result:
    px = load_prices(stocks_dir)
    alld = sorted(set().union(*[set(p.index) for p in px.values()]))
    alld = [x for x in alld if pd.Timestamp(start) <= x <= pd.Timestamp(end)]
    frames = pd.DataFrame({t: p["adj"] for t, p in px.items()}).reindex(alld).ffill()
    r = frames.pct_change().mean(axis=1).fillna(0.0)
    cost = cost_bps / 1e4 * cost_multiplier
    r.iloc[0] -= cost
    eq = (1.0 + r).cumprod()
    return Result(name="EW69", equity=eq, stats=summarize(eq))
