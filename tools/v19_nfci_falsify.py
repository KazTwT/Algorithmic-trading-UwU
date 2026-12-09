"""Decisive beta-parity falsification for the V19 NFCI_SHOCK macro lineage.

This is the council-named closing test. It deliberately fixes the three defects
the Red Team / Gatekeeper / Strategist identified:

  1. selection regression lookahead  -> pass a 1-week-lagged dNFCI (5bd) to the
     beta regression, not ``.loc[:month_end]`` on unlagged weekly change;
  2. the fake "inverse beta" control -> true top-5 *highest* NFCI-beta basket;
  3. no beta / financing report      -> regress strategy and all-69 control on
     SPY, then scale the strategy return to the all-69 control's SPY beta.

It also carves a frozen 12-month holdout (never used to pick the rule) and
shows dev vs holdout. Survivorship-biased 69-name snapshot; NON-PROMOTABLE.

Run:
    python tools/v19_nfci_falsify.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.strategy_v19_nfci_shock import (  # noqa: E402
    DEFAULT_MACRO,
    DEFAULT_STOCKS,
    _beta_selection,
    _daily_state,
    _month_ends,
    _simulate,
    _state_frame,
    _weekly_returns,
    _read_yahoo,
    load_fred_series,
    load_prices,
)

START, END = "2010-01-04", "2026-12-08"
HOLDOUT_START = "2025-12-01"  # frozen 12-month holdout


def _cagr(equity: pd.Series) -> float:
    e = equity.dropna()
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    return float(e.iloc[-1] ** (1 / yrs) - 1) if yrs > 0 and e.iloc[-1] > 0 else float("nan")


def _mdd(equity: pd.Series) -> float:
    return float((equity / equity.cummax() - 1).min())


def _beta_alpha(r: pd.Series, spy: pd.Series) -> tuple[float, float]:
    df = pd.concat([r.rename("r"), spy.rename("m")], axis=1).dropna()
    if len(df) < 30:
        return float("nan"), float("nan")
    cov = np.cov(df["r"], df["m"])
    beta = cov[0, 1] / cov[1, 1]
    alpha_daily = df["r"].mean() - beta * df["m"].mean()
    return float(beta), float(alpha_daily * 252)


def main() -> None:
    total, opens, closes = load_prices(Path(DEFAULT_STOCKS))
    mask = (total.index >= pd.Timestamp(START)) & (total.index <= pd.Timestamp(END))
    total, opens, closes = total.loc[mask], opens.loc[mask], closes.loc[mask]
    index = total.index

    nfci = load_fred_series(Path(DEFAULT_MACRO), "NFCI")
    dff = load_fred_series(Path(DEFAULT_MACRO), "DFF")
    sf = _state_frame(nfci, 26)
    state = _daily_state(sf, index)
    armed = _daily_state(sf, index, "armed")

    weekly = _weekly_returns(total)
    weekly_change = sf["nfci"].diff()

    # ---- defect 1 fixed: lag the selection regression 5bd (~1 week) ----
    weekly_change_pit = weekly_change.shift(1)
    month_ends = _month_ends(index)
    sel_lookahead = _beta_selection(weekly, weekly_change, month_ends)
    sel_pit = _beta_selection(weekly, weekly_change_pit, month_ends)

    def run_sel(sel):
        return _simulate(total, opens, closes, sel, state, 2.5, 15.0, dff,
                         armed_state=armed, armed_leverage=0.5)

    base_la = run_sel(sel_lookahead)
    base_pit = run_sel(sel_pit)

    # ---- defect 2 fixed: true top-5 HIGHEST NFCI-beta basket ----
    high_beta = {}
    for me in month_ends:
        w = weekly.loc[:me].iloc[-105:]
        c = weekly_change_pit.loc[:me].iloc[-105:]
        usable = w.columns[w.notna().sum() >= 80]
        j = pd.concat([w[usable], c.rename("nfci")], axis=1).dropna()
        if len(j) < 80:
            continue
        f = j["nfci"]
        betas = {k: float(np.cov(j[k], f)[0, 1] / f.var())
                 for k in usable if j[k].notna().sum() >= 80}
        if len(betas) < 20:
            continue
        high_beta[me] = pd.Series(betas).sort_values().tail(5).index.tolist()
    ctrl_high = run_sel(high_beta)

    # ---- SPY benchmark + all-69 equal-weight control ----
    spy = _read_yahoo("/tmp/v19_extra/SPY.csv")["adjclose"].reindex(index).ffill()
    spy_ret = spy.pct_change()
    ew_ret = total.pct_change().mean(axis=1)
    ew_beta, ew_alpha = _beta_alpha(ew_ret, spy_ret)

    # ---- defect 3 fixed: beta report + beta-parity scaling ----
    rows = []
    for tag, res in (("lookahead_sel", base_la), ("pit_sel", base_pit),
                     ("true_high_beta_ctrl", ctrl_high)):
        r = res.daily_return.reindex(index).fillna(0)
        b, a = _beta_alpha(r, spy_ret)
        rows.append((tag, _cagr(res.equity), _mdd(res.equity), b, a))

    print(f"window {START}..{END}  holdout >= {HOLDOUT_START}")
    print(f"all-69 EW control: CAGR {_cagr((1+ew_ret.fillna(0)).cumprod()):.2%} "
          f"DD {_mdd((1+ew_ret.fillna(0)).cumprod()):.2%} "
          f"beta_SPY {ew_beta:.3f} alpha_ann {ew_alpha:.2%}")
    print(f"{'config':22s} {'CAGR':>8s} {'maxDD':>8s} {'beta_SPY':>9s} {'alpha_ann':>10s}")
    for tag, c, dd, b, a in rows:
        print(f"{tag:22s} {c*100:7.2f}% {dd*100:7.2f}% {b:9.3f} {a*100:9.2f}%")

    # beta-parity: scale pit_sel daily return to EW beta
    r = base_pit.daily_return.reindex(index).fillna(0)
    b_strat, _ = _beta_alpha(r, spy_ret)
    k = ew_beta / b_strat if b_strat and np.isfinite(b_strat) else float("nan")
    par = (1 + k * r).cumprod()
    print(f"\nBETA-PARITY (pit selection): scale {k:.3f}x to match EW beta "
          f"-> CAGR {_cagr(par):.2%}  DD {_mdd(par):.2%}")
    print(f"  beta-matched excess over all-69 EW: "
          f"{(_cagr(par) - _cagr((1+ew_ret.fillna(0)).cumprod()))*100:+.2f} pp")

    # ---- frozen 12-month holdout, dev vs holdout (rule never tuned on holdout) ----
    for tag, res in (("lookahead_sel", base_la), ("pit_sel", base_pit)):
        eq = res.equity
        dev = eq.loc[eq.index < HOLDOUT_START]
        hold = eq.loc[eq.index >= HOLDOUT_START]
        print(f"  {tag:16s} dev CAGR {_cagr(dev):.2%}  "
              f"holdout CAGR {_cagr(hold):.2%}  holdout DD {_mdd(hold):.2%}")


if __name__ == "__main__":
    main()
