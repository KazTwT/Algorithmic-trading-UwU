"""V19 macro lane: NFCI financial-conditions shock-absorber.

The engine is a long-only, concentrated, explicitly leveraged book.  It is
designed around a slow-moving macro state (the Chicago Fed National Financial
Conditions Index) and a point-in-time stock-level sensitivity to that state.

State machine
-------------
weekly NFCI, observed with a five-business-day publication lag:
    tight_t   = (nfci_t > 0) or (nfci_t > 52-week median)
    armed_t   = any tight in the last 26 weeks
    easing_t  = 4-week change < 0 and 13-week change < 0.15
    long_t    = armed_t and easing_t

When long, the book holds the five stocks with the most negative trailing
104-week NFCI beta, equal weighted, at a 2.5x gross exposure.  When flat, the
book is in T-bills.  The basket is re-selected monthly; state changes and
month-end rebalances execute at the next open.

The novel interaction is macro-conditioned leverage on a financial-conditions
sensitive stock book, not price trend, cross-sectional momentum, low-vol
screening, VIX timing, carry, reversal, seasonality, risk parity, or a
leveraged ETF wrapper.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

DEFAULT_STOCKS = Path("/tmp/v19_stocks")
DEFAULT_MACRO = Path("/tmp/v19_macro")
DEFAULT_ETF17 = Path("data/yahoo")

BETA_WINDOW_WEEKS = 104
MIN_BETA_OBS = 80
MIN_CROSS_SECTION = 20
TOP_N = 5
GROSS_LEVERAGE = 2.5
FINANCING_SPREAD = 0.005
COST_BPS_ONE_WAY = 15.0
SIGNAL_LAG_BUSINESS_DAYS = 5
STATE_MEMORY_WEEKS = 26
STATE_D4_LIMIT = 0.15
REBALANCE = "monthly"
ARMED_LEVERAGE = 0.5


def _read_yahoo(path: Path) -> pd.DataFrame:
    """Read a Yahoo CSV whose header labels the last two columns backwards.

    The committed files have ``date,open,high,low,close,adjclose,volume`` as a
    header but store ``...,close,volume,adjclose`` in the rows.  Reading by
    position is the only safe way to recover split/dividend-adjusted prices.
    """
    frame = pd.read_csv(
        path,
        header=0,
        names=["date", "open", "high", "low", "close", "volume", "adjclose"],
    )
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.set_index("date").sort_index()
    for column in ("open", "high", "low", "close", "volume", "adjclose"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame[~frame.index.duplicated(keep="last")]
    return frame


def load_prices(directory: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return adjusted-total-return, open, and close panels for a directory."""
    total: dict[str, pd.Series] = {}
    opens: dict[str, pd.Series] = {}
    closes: dict[str, pd.Series] = {}
    for path in sorted(Path(directory).glob("*.csv")):
        name = path.stem
        if name.startswith("^") or name in {"sectors"}:
            continue
        try:
            frame = _read_yahoo(path)
        except Exception:
            continue
        if frame.empty:
            continue
        total[name] = frame["adjclose"]
        opens[name] = frame["open"]
        closes[name] = frame["close"]
    if not total:
        raise FileNotFoundError(f"no usable CSVs in {directory}")
    total_panel = pd.DataFrame(total).sort_index()
    open_panel = pd.DataFrame(opens).sort_index().reindex(total_panel.index)
    close_panel = pd.DataFrame(closes).sort_index().reindex(total_panel.index)
    return total_panel, open_panel, close_panel


def load_fred_series(directory: Path, name: str) -> pd.Series:
    """Load one FRED CSV with an ``observation_date`` and one value column."""
    path = Path(directory) / f"{name}.csv"
    frame = pd.read_csv(path, parse_dates=["observation_date"])
    frame = frame.set_index("observation_date").sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    return pd.to_numeric(frame.iloc[:, 0], errors="coerce").dropna()


def _weekly_returns(total_panel: pd.DataFrame) -> pd.DataFrame:
    weekly = total_panel.resample("W-FRI").last()
    return weekly.pct_change()


def _state_frame(
    nfci: pd.Series, memory_weeks: int | None = None
) -> pd.DataFrame:
    frame = pd.DataFrame({"nfci": nfci}).sort_index()
    frame["d4"] = frame["nfci"].diff(4)
    frame["d13"] = frame["nfci"].diff(13)
    frame["median52"] = frame["nfci"].rolling(52).median()
    tight = (frame["nfci"] > 0.0) | (frame["nfci"] > frame["median52"])
    weeks = STATE_MEMORY_WEEKS if memory_weeks is None else memory_weeks
    frame["armed"] = tight.rolling(weeks, min_periods=1).max()
    frame["long"] = (
        (frame["armed"] > 0)
        & (frame["d4"] < 0)
        & (frame["d13"] < STATE_D4_LIMIT)
    ).astype(int)
    return frame


def _rate_veto(index: pd.DatetimeIndex, dgs10: pd.Series, t10y2y: pd.Series) -> pd.Series:
    """True when a fast 10y backup coincides with an inverted curve.

    Hypothesis (2022 configuration): deploying the armed half-position into a
    rising-rate, inverted-curve regime is not a recovery trade.  Compare the 10y
    yield level with 63 business sessions ago; veto when it is > 50 bp higher
    and the 10y-2y curve is inverted.  One-session publication delay.
    """
    business = pd.bdate_range(index.min(), index.max())
    rate = dgs10.reindex(business).ffill()
    curve = t10y2y.reindex(business).ffill()
    backup = (rate - rate.shift(63)) > 0.50
    veto = (backup & (curve < 0.0)).shift(1).fillna(False)
    return veto.reindex(index).fillna(False)


def _daily_state(frame: pd.DataFrame, index: pd.DatetimeIndex, column: str = "long") -> pd.Series:
    business = pd.bdate_range(frame.index.min(), index.max())
    mapped = frame.reindex(business).ffill()
    lagged = mapped[column].shift(SIGNAL_LAG_BUSINESS_DAYS)
    return lagged.reindex(index).ffill().fillna(0)


def _beta_selection(
    weekly_returns: pd.DataFrame,
    weekly_nfci_change: pd.Series,
    month_ends: pd.DatetimeIndex,
) -> dict[pd.Timestamp, list[str]]:
    selection: dict[pd.Timestamp, list[str]] = {}
    for month_end in month_ends:
        window = weekly_returns.loc[:month_end].iloc[-(BETA_WINDOW_WEEKS + 1) :]
        change = weekly_nfci_change.loc[:month_end].iloc[-(BETA_WINDOW_WEEKS + 1) :]
        usable = window.columns[window.notna().sum() >= MIN_BETA_OBS]
        joined = pd.concat(
            [window[usable], change.rename("nfci")], axis=1
        ).dropna()
        if len(joined) < MIN_BETA_OBS or "nfci" not in joined:
            continue
        factor = joined["nfci"]
        if factor.std() == 0:
            continue
        betas = {
            column: float(np.cov(joined[column], factor)[0, 1] / factor.var())
            for column in usable
            if column in joined and joined[column].notna().sum() >= MIN_BETA_OBS
        }
        if len(betas) < MIN_CROSS_SECTION:
            continue
        ranked = pd.Series(betas).sort_values()
        selection[month_end] = ranked.head(TOP_N).index.tolist()
    return selection


def _month_ends(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    values = pd.Series(index).groupby([index.year, index.month]).max().values
    return pd.DatetimeIndex(values)


def _target_weights(
    selection: dict[pd.Timestamp, list[str]],
    index: pd.DatetimeIndex,
    columns: Iterable[str],
) -> pd.DataFrame:
    columns = list(columns)
    weights = pd.DataFrame(0.0, index=index, columns=columns)
    for month_end, names in selection.items():
        position = int(index.searchsorted(month_end))
        if position + 1 >= len(index):
            continue
        execute = index[position + 1]
        names = [name for name in names if name in columns]
        if not names:
            continue
        weights.loc[execute:, :] = 0.0
        weights.loc[execute:, names] = 1.0 / len(names)
    return weights


@dataclass
class Result:
    equity: pd.Series
    daily_return: pd.Series
    overnight: pd.Series
    intraday: pd.Series
    exposure: pd.Series
    leverage: pd.Series
    stats: dict[str, float] = field(default_factory=dict)
    ablation: dict[str, dict[str, float]] = field(default_factory=dict)
    selection: dict[pd.Timestamp, list[str]] = field(default_factory=dict)


def _stats(equity: pd.Series, daily_return: pd.Series) -> dict[str, float]:
    equity = equity.dropna()
    daily_return = daily_return.reindex(equity.index).dropna()
    if equity.empty:
        return {}
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    cagr = float(equity.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 else float("nan")
    drawdown = equity / equity.cummax() - 1.0
    max_dd = float(drawdown.min())
    trough = drawdown.idxmin()
    peak = equity.loc[:trough].idxmax()
    recovery = equity.loc[trough:]
    recovered = recovery[recovery >= equity.loc[peak]]
    recovery_months = (
        (recovered.index[0] - trough).days / 30.44 if len(recovered) else float("inf")
    )
    months = daily_return.groupby([daily_return.index.year, daily_return.index.month])
    worst_month = float((1.0 + months.apply(lambda series: (1.0 + series).prod() - 1.0)).min() - 1.0)
    stress = {}
    for year in (2020, 2022):
        segment = equity.loc[str(year)]
        if len(segment) > 1:
            stress[f"{year}_return"] = float(segment.iloc[-1] / segment.iloc[0] - 1.0)
            stress[f"{year}_max_dd"] = float((segment / segment.cummax() - 1.0).min())
    return {
        "cagr": cagr,
        "max_drawdown": max_dd,
        "worst_month": worst_month,
        "worst_day": float(daily_return.min()),
        "recovery_months": float(recovery_months),
        "start": str(equity.index[0].date()),
        "end": str(equity.index[-1].date()),
        **stress,
    }


def _simulate(
    total: pd.DataFrame,
    opens: pd.DataFrame,
    closes: pd.DataFrame,
    selection: dict[pd.Timestamp, list[str]],
    state: pd.Series,
    leverage: float,
    cost_bps: float,
    dff: pd.Series,
    long_only_state: pd.Series | None = None,
    armed_state: pd.Series | None = None,
    armed_leverage: float = 0.0,
    vol_target: float = 0.0,
    crash_brake: float = 0.0,
    brake_cooldown: int = 10,
    rate_veto: pd.Series | None = None,
) -> Result:
    index = total.index
    weights = _target_weights(selection, index, total.columns)
    daily_state = state.reindex(index).ffill().fillna(0)
    if long_only_state is not None:
        daily_state = long_only_state.reindex(index).ffill().fillna(0)
    scale = daily_state.shift(1).fillna(0)
    lev = pd.Series(1.0, index=index)
    lev[scale > 0] = leverage
    if armed_state is not None and armed_leverage > 0:
        armed_daily = armed_state.reindex(index).ffill().fillna(0).shift(1).fillna(0)
        partial = (armed_daily > 0) & (scale <= 0)
        if rate_veto is not None:
            veto = rate_veto.reindex(index).ffill().fillna(False).astype(bool)
            partial = partial & (~veto)
        scale = scale.where(~partial, 1.0)
        lev[partial] = armed_leverage

    returns = total.pct_change().reindex(index)
    unit = (weights.shift(1).fillna(0.0) * returns).sum(axis=1)

    if vol_target > 0.0:
        sigma = unit.rolling(20, min_periods=10).std() * np.sqrt(252.0)
        sigma = sigma.shift(1)
        vol_scale = (vol_target / (sigma * leverage)).clip(upper=1.0).fillna(1.0)
        vol_scale = vol_scale.where(sigma > 0, 1.0).clip(lower=0.0)
        lev = lev * vol_scale

    if crash_brake > 0.0:
        mom5 = unit.rolling(5, min_periods=5).sum().shift(1)
        brake = np.zeros(len(index), dtype=bool)
        cooldown = 0
        for i in range(len(index)):
            m = mom5.iloc[i]
            if np.isfinite(m) and m <= crash_brake:
                cooldown = brake_cooldown
            if cooldown > 0:
                brake[i] = True
                cooldown -= 1
            elif np.isfinite(m) and m > 0.0:
                cooldown = 0
        brake_series = pd.Series(brake, index=index)
        scale = scale.where(~brake_series, 0.0)

    effective = weights.mul(scale, axis=0).mul(lev, axis=0)
    held = effective.shift(1).fillna(0)
    overnight_returns = (opens / closes.shift(1) - 1.0).reindex(index)
    intraday_returns = (closes / opens - 1.0).reindex(index)

    portfolio_return = (held * returns).sum(axis=1)
    overnight = (held * overnight_returns).sum(axis=1)
    intraday = (held * intraday_returns).sum(axis=1)

    financing_rate = (dff.reindex(index).ffill().fillna(0.0) / 100.0 + FINANCING_SPREAD) / 252.0
    gross = held.sum(axis=1)
    financing = np.maximum(gross - 1.0, 0.0) * financing_rate
    cash = 1.0 - gross
    cash_return = np.maximum(cash, 0.0) * (dff.reindex(index).ffill().fillna(0.0) / 100.0) / 252.0
    turnover = (effective - held).abs().sum(axis=1)
    cost = turnover * cost_bps / 10000.0
    net = portfolio_return - financing + cash_return - cost
    equity = (1.0 + net).cumprod()
    return Result(
        equity=equity,
        daily_return=net,
        overnight=overnight,
        intraday=intraday,
        exposure=scale,
        leverage=lev,
        stats=_stats(equity, net),
        selection=selection,
    )


def run(
    stocks_dir: Path | str = DEFAULT_STOCKS,
    macro_dir: Path | str = DEFAULT_MACRO,
    universe: str = "stocks",
    leverage: float = GROSS_LEVERAGE,
    top_n: int = TOP_N,
    cost_bps: float = COST_BPS_ONE_WAY,
    start: str | None = "2012-01-01",
    end: str | None = None,
    mode: str = "session",
    armed_leverage: float = 0.5,
    vol_target: float = 0.0,
    crash_brake: float = 0.0,
    brake_cooldown: int = 10,
    rate_veto_on: bool = False,
    state_memory_weeks: int = STATE_MEMORY_WEEKS,
) -> Result:
    """Run the NFCI shock-absorber on a stock or 17-ETF universe."""
    if universe == "etf17":
        stocks_dir = DEFAULT_ETF17
    total, opens, closes = load_prices(Path(stocks_dir))
    if start:
        mask = total.index >= pd.Timestamp(start)
        total, opens, closes = total.loc[mask], opens.loc[mask], closes.loc[mask]
    if end:
        mask = total.index <= pd.Timestamp(end)
        total, opens, closes = total.loc[mask], opens.loc[mask], closes.loc[mask]

    nfci = load_fred_series(Path(macro_dir), "NFCI")
    dff = load_fred_series(Path(macro_dir), "DFF")
    state_frame = _state_frame(nfci, state_memory_weeks)
    index = total.index
    state = _daily_state(state_frame, index)
    armed_state = _daily_state(state_frame, index, "armed")
    rate_veto = None
    if rate_veto_on:
        rate_veto = _rate_veto(
            index,
            load_fred_series(Path(macro_dir), "DGS10"),
            load_fred_series(Path(macro_dir), "T10Y2Y"),
        )

    weekly = _weekly_returns(total)
    weekly_change = state_frame["nfci"].diff()

    global TOP_N
    previous_top = TOP_N
    TOP_N = top_n
    try:
        selection = _beta_selection(weekly, weekly_change, _month_ends(index))
        result = _simulate(
            total, opens, closes, selection, state, leverage, cost_bps, dff,
            armed_state=armed_state, armed_leverage=armed_leverage,
            vol_target=vol_target, crash_brake=crash_brake,
            brake_cooldown=brake_cooldown, rate_veto=rate_veto,
        )
    finally:
        TOP_N = previous_top

    if mode == "overnight":
        gross = result.exposure.shift(1).fillna(0) * result.leverage
        held = _target_weights(selection, index, total.columns).mul(
            result.exposure, axis=0
        ).mul(result.leverage, axis=0).shift(1).fillna(0)
        daily = result.overnight - (2.0 * held.sum(axis=1)) * cost_bps / 10000.0
        equity = (1.0 + daily).cumprod()
        result.equity = equity
        result.daily_return = daily
        result.stats = _stats(equity, daily)
    elif mode == "intraday":
        held = _target_weights(selection, index, total.columns).mul(
            result.exposure, axis=0
        ).mul(result.leverage, axis=0).shift(1).fillna(0)
        daily = result.intraday - (2.0 * held.sum(axis=1)) * cost_bps / 10000.0
        equity = (1.0 + daily).cumprod()
        result.equity = equity
        result.daily_return = daily
        result.stats = _stats(equity, daily)

    result.ablation = _ablation(
        total, opens, closes, selection, state, dff, cost_bps, leverage,
        armed_state=armed_state, armed_leverage=armed_leverage,
        vol_target=vol_target, crash_brake=crash_brake,
        brake_cooldown=brake_cooldown, rate_veto=rate_veto,
    )
    return result


def _ablation(
    total: pd.DataFrame,
    opens: pd.DataFrame,
    closes: pd.DataFrame,
    selection: dict[pd.Timestamp, list[str]],
    state: pd.Series,
    dff: pd.Series,
    cost_bps: float,
    leverage: float,
    armed_state: pd.Series | None = None,
    armed_leverage: float = 0.0,
    vol_target: float = 0.0,
    crash_brake: float = 0.0,
    brake_cooldown: int = 10,
    rate_veto: pd.Series | None = None,
) -> dict[str, dict[str, float]]:
    index = total.index
    out: dict[str, dict[str, float]] = {}

    full = _simulate(
        total, opens, closes, selection, state, leverage, cost_bps, dff,
        armed_state=armed_state, armed_leverage=armed_leverage,
        vol_target=vol_target, crash_brake=crash_brake,
        brake_cooldown=brake_cooldown, rate_veto=rate_veto,
    )
    out["full"] = full.stats

    out["full_no_vol_target"] = _simulate(
        total, opens, closes, selection, state, leverage, cost_bps, dff,
        armed_state=armed_state, armed_leverage=armed_leverage,
    ).stats

    no_timing = pd.Series(1.0, index=index)
    out["always_long_same_basket_1x"] = _simulate(
        total, opens, closes, selection, no_timing, 1.0, cost_bps, dff
    ).stats
    out["always_long_same_basket_full_leverage"] = _simulate(
        total, opens, closes, selection, no_timing, leverage, cost_bps, dff
    ).stats

    no_beta = {month: list(total.columns) for month in selection}
    out["all_stocks_timing_full_leverage"] = _simulate(
        total, opens, closes, no_beta, state, leverage, cost_bps, dff
    ).stats

    inverse = {}
    for month, names in selection.items():
        inverse[month] = [column for column in total.columns if column not in names][: len(names)]
    out["low_beta_timing_full_leverage"] = _simulate(
        total, opens, closes, inverse, state, leverage, cost_bps, dff
    ).stats

    out["full_1x"] = _simulate(
        total, opens, closes, selection, state, 1.0, cost_bps, dff
    ).stats
    out["full_2x_costs"] = _simulate(
        total, opens, closes, selection, state, leverage, cost_bps * 2.0, dff,
        armed_state=armed_state, armed_leverage=armed_leverage,
        vol_target=vol_target, crash_brake=crash_brake,
        brake_cooldown=brake_cooldown, rate_veto=rate_veto,
    ).stats
    out["full_no_brake"] = _simulate(
        total, opens, closes, selection, state, leverage, cost_bps, dff,
        armed_state=armed_state, armed_leverage=armed_leverage,
        vol_target=vol_target,
    ).stats
    return out


def summarize(result: Result) -> dict:
    last = result.equity.index[-1]
    count = {}
    for month, names in result.selection.items():
        if month >= pd.Timestamp("2012-01-01"):
            for name in names:
                count[name] = count.get(name, 0) + 1
    return {
        "stats": result.stats,
        "ablation": result.ablation,
        "time_in_market": float((result.exposure > 0).mean()),
        "average_long_leverage": float(
            result.leverage[result.exposure > 0].mean()
        )
        if (result.exposure > 0).any()
        else 0.0,
        "cumulative_overnight": float((1.0 + result.overnight).prod() - 1.0),
        "cumulative_intraday": float((1.0 + result.intraday).prod() - 1.0),
        "selected_names": sorted(count.items(), key=lambda item: -item[1])[:12],
        "last_date": str(last.date()),
        "survivorship_biased": True,
        "promotable": False,
    }
