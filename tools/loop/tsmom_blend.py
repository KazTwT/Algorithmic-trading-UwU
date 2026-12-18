"""Offline long-only TSMOM and V8 research. No brokerage or live-service imports."""

from pathlib import Path

import numpy as np
import pandas as pd

import edge_hunt as EH
import ens_final as EF
import honest_ladder as HL
import v8_trend as V8
from blend_ci import intervals
from sector_lev import LEVS

OUT = Path(V8.ROOT) / "results" / "tsmom_blend"
GROUPS = (
    ("SPY", "QQQ", "IWM", "MDY", "EFA", "EEM", "EWJ", "VNQ"),
    ("TLT", "IEF", "SHY"),
    ("LQD", "HYG"),
    ("GLD", "SLV", "DBC"),
    ("UUP",),
)
FAMILY_SIZE = pd.Series({t: len(g) for g in GROUPS for t in g})
WINDOW = 60
ETF_TARGET = 0.10


def etf_data():
    """Keep pre-listing NaNs, reject gaps thereafter. No inferred ETF volumes."""
    directory = Path(V8.TSMOM)
    vol = pd.read_csv(Path(V8.REFS) / "tsmom_volume.csv.gz", index_col=0, parse_dates=True)
    if (
        not vol.index.is_monotonic_increasing
        or not vol.index.is_unique
        or set(vol) != set(FAMILY_SIZE.index)
        or vol.index[-1] != pd.Timestamp(V8.END)
    ):
        raise ValueError("Invalid ETF volume panel")
    px = {}
    for t in FAMILY_SIZE.index:
        dates = vol[t].dropna().index
        if not len(dates) or not dates.equals(vol.loc[dates[0] :].index):
            raise ValueError(f"{t}: missing ETF volume")
        px[t] = V8.load_series(directory / f"{t}.csv", dates, strict=True)
    prices = pd.DataFrame(px, index=vol.index)
    return prices, vol[prices.columns]


def trend_plans(px, start, *, equity=True):
    """Positive own 12-month total return. Use only data known at decision close."""
    r = px.pct_change(fill_method=None)
    risk = r.rolling(WINDOW).std().shift(1) * np.sqrt(252)
    raw = (px > px.shift(252)).div(FAMILY_SIZE).div(risk.clip(lower=0.05))
    if not equity:
        raw = raw.drop(columns=list(GROUPS[0]))
    plans = {}
    for j in range(px.index.get_loc(start), len(px) - 1, V8.REBAL):
        w = raw.iloc[j]
        w = w[w > 0]
        if not w.empty:
            hist = V8.risk_window(r, j, w.index, WINDOW)
            sigma = (hist @ w).std() * np.sqrt(252)
            if not np.isfinite(sigma) or sigma <= 0:
                raise ValueError(f"Invalid ETF risk on {px.index[j]}")
            w = w * min(ETF_TARGET / sigma, V8.MAX_LEV / w.sum())
            w = w.clip(upper=V8.MAX_LEV / EF.TOP_N)
        plans[px.index[j]] = w
    return plans


def stock_book(args, regime, target=0.50):
    C, H, L, V, spy, rf, member, comp, sma200, dvol, atrp, ret = args
    if member is None:
        raise ValueError("Dated membership is mandatory")
    plans: dict[pd.Timestamp, pd.Series] = {}
    eq, info = EH.engine(
        C,
        H,
        L,
        V,
        spy,
        rf,
        member,
        comp,
        sma200,
        dvol,
        atrp,
        ret,
        top_n=EF.TOP_N,
        max_name=V8.MAX_LEV / EF.TOP_N,
        target_vol=target,
        regime_series=regime,
        plans=plans,
    )
    if len(plans) != info["rebalances"]:
        raise ValueError("Missing stock plans")
    for date, w in plans.items():
        if not member.loc[date, w.index].all():
            raise ValueError(f"Non-member stock at {date}")
    return V8.sample_returns(eq), plans


def replay(px, vol, plans, label, *, limit=V8.MAX_LEV):
    """One cash account. Mark incumbents first, fill prior-close units and pay both sides."""
    if (
        not px.index.equals(vol.index)
        or not px.columns.equals(vol.columns)
        or not px.columns.is_unique
        or not px.index.is_unique
    ):
        raise ValueError("Prices and volume must share unique axes")
    if not plans:
        raise ValueError("No portfolio decisions")
    start = px.index.get_loc(next(iter(plans)))
    if not px.index[start : -1 : V8.REBAL].equals(pd.DatetimeIndex(plans)):
        raise ValueError("Plans do not cover the V8 schedule")
    ret = px.pct_change(fill_method=None)
    eq = np.ones(len(px))
    pos: dict[str, float] = {}
    cash, fills = 1.0, []
    for i in range(start + 1, len(px)):
        j = i - 1
        date = px.index[j]
        old = pos
        pos, cash = V8.mark_positions(pos, px, ret, i, cash)
        if old.keys() != pos.keys():
            raise ValueError(f"Unverified terminal proceeds on {px.index[i]}")
        eq[i] = cash + sum(pos.values())
        if date not in plans:
            continue
        w = plans[date]
        if not w.index.is_unique or (w > limit / EF.TOP_N + 1e-12).any():
            raise ValueError(f"Name limit or duplicate on {date}")
        target = V8.size_targets(old, eq[j], w, V8.COST_BPS, max_lev=limit)
        marked = pos
        pos, eq[i], cash, traded = V8.settle(px, vol, j, i, marked, target, eq[i], V8.COST_BPS)
        for t in sorted(marked.keys() | target.keys()):
            fills.append(
                (
                    date,
                    px.index[i],
                    t,
                    w.get(t, 0),
                    eq[j],
                    target.get(t, 0),
                    marked.get(t, 0),
                    pos.get(t, 0),
                    eq[i],
                    cash,
                )
            )
    pd.DataFrame(
        fills,
        columns=[
            "decision",
            "fill",
            "symbol",
            "weight",
            "prior_nav",
            "planned",
            "before",
            "after",
            "net_nav",
            "cash",
        ],
    ).to_csv(OUT / f"{label}_fills.csv.gz", index=False)
    return V8.sample_returns(pd.Series(eq, index=px.index), px.index[start])


def point_report(label, frame, base, **kwargs):
    frame.to_csv(OUT / f"{label}_returns.csv", index_label="date")
    stats = intervals(frame, base, **kwargs)
    stats.to_csv(OUT / f"{label}.csv", index=False)
    print(
        label,
        stats.loc[
            stats.metric.isin(["sharpe", "correlation", "survival"]),
            ["strategy", "metric", "estimate", "low", "high"],
        ]
        .round(5)
        .to_string(index=False),
        sep="\n",
        flush=True,
    )
    return stats


def parity(stock, trend, net, ret):
    """Inverse trailing sleeve volatility gives equal ex ante variance contributions."""
    if (
        stock.keys() != trend.keys()
        or net.shape[1] != 2
        or net.empty
        or not net.index.equals(ret.loc[net.index[0] :].index)
        or not np.isfinite(net).all().all()
    ):
        raise ValueError("Mismatched sleeve decisions or returns")
    mixed, risk = {}, []
    for date, s in stock.items():
        t = trend[date]
        end = net.index.searchsorted(date)
        if end < WINDOW:
            j = ret.index.get_loc(date)
            hist = np.column_stack([V8.risk_window(ret, j, w.index, WINDOW) @ w for w in (s, t)])
        else:
            hist = net.iloc[end - WINDOW : end].to_numpy()
        sigma = hist.std(axis=0, ddof=1) * np.sqrt(252)
        if not np.isfinite(sigma).all():
            raise ValueError(f"Invalid sleeve risk on {date}")
        # For two sleeves both variance contributions share the covariance term.
        # If one is dormant leave its half in cash until risk can be estimated.
        fraction = sigma[1] / sigma.sum() if sigma.min() > 0 else 0.5
        w = pd.concat([s * fraction, t * (1 - fraction)])
        forecast = (hist @ [fraction, 1 - fraction]).std(ddof=1) * np.sqrt(252)
        mixed[date] = w
        risk.append((date, *sigma, fraction, forecast, w.sum(), w.max()))
    return mixed, pd.DataFrame(
        risk, columns=["date", "v8_vol", "etf_vol", "v8_fraction", "forecast", "gross", "largest"]
    ).set_index("date")


def target_plans(mix, risk, target, limit):
    """Keep the parity mix intact. Both caps apply to the combined account."""
    if target <= 0 or limit <= 0 or not np.isfinite([target, limit]).all():
        raise ValueError("Require finite positive limits")
    need = target / risk.forecast
    scale = pd.concat([need, limit / risk.gross, limit / (EF.TOP_N * risk.largest)], axis=1).min(
        axis=1
    )
    scale = scale.where(risk.gross > 0, 0.0)
    if not np.isfinite(scale).all():
        raise ValueError("Cannot scale an empty or invalid portfolio")
    return {date: w * scale.at[date] for date, w in mix.items()}


def ladder(args, votes, stocks, mixes, px, vol):
    controls = {}
    for tv in (0.32, 0.40, 0.50):
        label = f"vol{round(100 * tv)}"
        control = stocks if tv == 0.50 else stock_book(args, 0.5 + 0.5 * votes, tv)[0]
        curves = {"V8": control}
        for name, (mix, risk) in mixes.items():
            plans = target_plans(mix, risk, tv, V8.MAX_LEV)
            curves[name] = replay(px, vol, plans, label + "_" + name)
        frame = pd.DataFrame(curves)
        controls[tv] = frame
        report = point_report(label, frame, "V8", tuition=True)
        for name, values in frame.items():
            exact = HL.survival(values)[0]
            fast = report.loc[(report.strategy == name) & (report.metric == "survival"), "estimate"]
            if exact != fast.item():
                raise AssertionError(f"{label} {name} differs from honest_ladder.survival")
    return controls


def frontier(mixes, px, vol):
    # Match sector_lev's ceiling grid and 99% stress target, never its stock clusters.
    for name, (mix, risk) in mixes.items():
        curves = {}
        for cap in LEVS:
            label = f"{cap:.2f}x"
            plans = target_plans(mix, risk, 0.99, cap)
            curves[label] = replay(px, vol, plans, f"frontier_{name}_{label}", limit=cap)
        point_report("frontier_" + name, pd.DataFrame(curves), "1.25x", tuition=True)


def confirmed_regime(args, etfs, votes):
    """Reduce only when dated breadth and traded credit agree with the SPY haircut."""
    close, volume, member, sma = args[0], args[3], args[6], args[8]
    valid = member & close.notna() & volume.gt(0) & sma.notna()
    breadth = ((close > sma) & valid).sum(axis=1) / valid.sum(axis=1)
    credit = etfs.HYG / etfs.LQD
    signals = pd.DataFrame(
        {
            "votes": votes,
            "breadth": breadth,
            "credit": credit,
            "credit_ma": credit.rolling(200).mean(),
        },
        index=close.index,
    )
    if not np.isfinite(signals.loc[V8.START :]).all().all():
        raise ValueError("Missing regime inputs")
    weak = (breadth < 0.5) & (signals.credit < signals.credit_ma)
    signals["confirmed"] = (0.5 + 0.5 * votes).where(weak, 1.0)
    signals.loc[V8.START :].to_csv(OUT / "regime_signals.csv", index_label="date")
    return signals.confirmed


def regimes(args, votes, etfs, common, sleeves, px, vol, controls):
    full = pd.Series(1.0, index=args[0].index)
    rules = {"off": full, "confirmed": confirmed_regime(args, etfs, votes), "single200": None}
    ret = px.pct_change(fill_method=None)
    comparisons = {
        (tv, name): {"votes": frame[name]} for tv, frame in controls.items() for name in frame
    }
    for rule, regime in rules.items():
        for tv in controls:
            net, plans = stock_book(args, regime, tv)
            comparisons[tv, "V8"][rule] = net
            if tv == 0.50:
                for name, sleeve in sleeves.items():
                    streams = pd.DataFrame({"V8": net, name: common[name]})
                    mix, risk = parity(plans, sleeve, streams, ret)
                    for goal in controls:
                        scaled = target_plans(mix, risk, goal, V8.MAX_LEV)
                        label = f"regime_{name}_{round(goal * 100)}_{rule}"
                        comparisons[goal, name][rule] = replay(px, vol, scaled, label)
    for (target, name), curves in comparisons.items():
        label = f"regime_{name}_{round(100 * target)}"
        point_report(label, pd.DataFrame(curves), "votes", tuition=True)


def run(args, votes):
    OUT.mkdir(exist_ok=True)
    prices, volumes = etf_data()
    stocks, plans = stock_book(args, 0.5 + 0.5 * votes)
    check = replay(args[0], args[3], plans, "V8")
    pd.testing.assert_series_equal(stocks, check, check_exact=True)
    if not prices.loc[V8.START :].index.equals(args[0].loc[V8.START :].index):
        raise ValueError("Mismatched ETF and V8 sessions")
    trend = trend_plans(prices, V8.START)
    etf = replay(prices, volumes, trend, "ETF")
    common = pd.DataFrame({"V8": stocks, "ETF": etf})
    sleeves = {"ETF": trend}
    report = point_report("sleeve", common, "V8")
    point = report[report.strategy == "ETF"].set_index("metric").estimate
    if point.sharpe < 0.6 or point.correlation >= 0.3:
        ex = trend_plans(prices, V8.START, equity=False)
        sleeves["ex_equity"] = ex
        common["ex_equity"] = replay(prices, volumes, ex, "ex_equity")
        point_report("attribution", common, "V8")
    early = prices.loc[:"2016-12-31"]
    early_results = {}
    for name in sleeves:
        pre = trend_plans(early, early.index[V8.WARMUP], equity=name == "ETF")
        early_results[name] = replay(early, volumes.loc[early.index], pre, "early_" + name)
    point_report("early", pd.DataFrame(early_results), None)

    px = args[0].join(prices, how="left")
    vol = args[3].join(volumes, how="left")
    ret = px.pct_change(fill_method=None)
    blend = {"V8": stocks}
    mixes = {}
    for name, holdings in sleeves.items():
        mix, risk = parity(plans, holdings, common[["V8", name]], ret)
        mixes[name] = mix, risk
        risk.to_csv(OUT / f"risk_{name}.csv")
        blend[name] = replay(px, vol, mix, "blend_" + name)
    point_report("blend", pd.DataFrame(blend), "V8")
    controls = ladder(args, votes, stocks, mixes, px, vol)
    frontier(mixes, px, vol)
    regimes(args, votes, prices, common, sleeves, px, vol, controls)


if __name__ == "__main__":
    run(*EF.load_inputs())
