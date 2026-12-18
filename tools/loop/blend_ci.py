"""Paired circular stationary intervals for the ETF/V8 experiments."""

from functools import lru_cache

import numpy as np
import pandas as pd

import honest_ladder as HL


@lru_cache(maxsize=2)
def draws(n, block=HL.MEAN_BLOCK, *, tuition=False):
    length = round(252 * HL.GROWTH_YRS) + 126 * HL.N_PAY if tuition else n
    rng = np.random.default_rng(HL.SEED if tuition else HL.SEED + 1)
    return np.array(
        [HL.stationary_idx(n, rng, block, length=length) for _ in range(HL.N_BOOT)], dtype=np.int32
    )


def measures(x, control=None):
    """One curve per row. Include the opening NAV as a drawdown peak."""
    vol = x.std(axis=1, ddof=1)
    log = np.log1p(x).cumsum(axis=1)
    peak = np.maximum(0, np.maximum.accumulate(log, axis=1))
    out = {
        "cagr": np.expm1(log[:, -1] * (252 / x.shape[1])),
        "sharpe": x.mean(axis=1) / vol * np.sqrt(252),
        "max_dd": np.expm1((log - peak).min(axis=1)),
        "vol": vol * np.sqrt(252),
    }
    if control is not None:
        a, b = x - x.mean(axis=1, keepdims=True), control - control.mean(axis=1, keepdims=True)
        out["correlation"] = (a * b).sum(axis=1) / np.sqrt(
            (a * a).sum(axis=1) * (b * b).sum(axis=1)
        )
    return out


@lru_cache(maxsize=1)
def payment_blocks(n, block):
    """Split HL paths at restarts and payment dates. Each interval is a prefix difference."""
    days = round(HL.GROWTH_YRS * 252) + 126 * np.arange(HL.N_PAY)
    paths = draws(n, block, tuition=True)[:, : days[-1]]
    stream = paths.ravel()
    due = (np.arange(len(paths))[:, None] * days[-1] + days).ravel()
    breaks = np.unique(np.r_[0, np.flatnonzero(np.diff(stream) != 1) + 1, due])
    return stream[breaks[:-1]], stream[breaks[1:] - 1] + 1, breaks.searchsorted(np.r_[0, due[:-1]])


@lru_cache(maxsize=64)
def survival_samples(raw, block=HL.MEAN_BLOCK):
    """Resample histories outside the same paired 3,000-path tuition experiment.

    Success iff capital covers the sum of all payments discounted at the realized
    gross returns to each due date. This identity requires strictly positive NAV.
    """
    r = np.frombuffer(raw, dtype=np.float64)
    idx = np.vstack([np.arange(len(r), dtype=np.int32), draws(len(r), block)])
    start, stop, periods = payment_blocks(len(r), block)
    log = np.log1p(r)
    results = np.empty(len(idx))
    prefix = np.empty(len(r) + 1)
    prefix[0] = 0.0
    for b, history in enumerate(idx):
        np.cumsum(log[history], out=prefix[1:])
        steps = np.add.reduceat(prefix[stop] - prefix[start], periods)
        discount = np.exp(-steps.reshape(-1, HL.N_PAY).cumsum(axis=1))
        results[b] = (HL.PAYMENT * discount.sum(axis=1) <= HL.CAPITAL).mean()
    return results


def intervals(frame, base, *, block=HL.MEAN_BLOCK, tuition=False):
    """One common index per replicate. Draw 0 is always the observed path."""
    a = frame.to_numpy()
    if (
        not frame.index.is_unique
        or not frame.index.is_monotonic_increasing
        or not np.isfinite(a).all()
        or (a <= -1).any()
    ):
        raise ValueError("Expected aligned, finite, strictly solvent returns")
    idx = np.vstack([np.arange(len(frame), dtype=np.int32), draws(len(frame), block)])
    rows = []
    control = None if base is None else frame[base].to_numpy()[idx]
    ref = measures(control) if control is not None else {}
    if tuition and base is not None:
        ref["survival"] = survival_samples(frame[base].to_numpy(dtype=float).tobytes(), block)
    for name in frame:
        m = ref if name == base else measures(frame[name].to_numpy()[idx], control)
        if tuition and name != base:
            m["survival"] = survival_samples(frame[name].to_numpy(dtype=float).tobytes(), block)
        for key, values in m.items():

            def add(metric, v):
                if not np.isfinite(v).all():
                    raise ValueError(f"Undefined {name} {metric}")
                lo, hi = np.quantile(v[1:], [0.05, 0.95])
                rows.append((name, base, metric, v[0], lo, hi))

            add(key, values)
            if name != base and key in ref:
                add("delta_" + key, values - ref[key])
    return pd.DataFrame(rows, columns=["strategy", "control", "metric", "estimate", "low", "high"])
