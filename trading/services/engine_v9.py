"""Live dispatch host for Strategy V9 — the V8 book with the drawdown-gated
correlation up-scale (H33, the paper candidate).

V9 is V8's selection (picks, regime vote, four beta caps) with **one** change:
the vol target is replaced by a correlation-conditioned gross multiplier that
is switched off while the base book is in a deep drawdown
(``trading/services/strategy_v9.py`` owns every number).  This module is the
bridge between that arithmetic and the database, exactly as ``engine_v8`` is
for V8:

* **Panel, references, membership, grid, quotes, sizing** are inherited from
  :class:`trading.services.engine_v8.V8Engine` unchanged — V9 reads the same
  bars and trades the same 5-session grid.
* **Replay** is ``strategy_v9.replay_v9`` (V8's picks, V9's gross), cached by
  the data fingerprint *and* the V9 knobs so a knob edit busts the cache.
* **Selection** is V8's ``select`` (same picks, same rank-buffer keep rule)
  with the gross swapped for ``gross_at(regime, m_eff, expo)``.
* **Plan** is the inherited ``V8Engine.plan`` with ``strategy="v9"`` and the
  V9 telemetry (``m_eff`` / ``rho`` / ``dd_base``) instead of ``vol_scale``.

V9 is a **paper candidate**: it is never promoted without an explicit user
decision, and the live book stays on V8 until then.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Dict, Mapping, Optional

import numpy as np
import pandas as pd

from django.core.cache import cache

from trading.services.engine_v8 import (
    MIN_UNIVERSE,
    REPLAY_CACHE_SECONDS,
    V8Engine,
    _pulse,
)
from trading.services.strategy_v8 import (
    DEFAULT_V8_CONFIG,
    V8Config,
    V8Panel,
    V8Selection,
    build_signals,
    select,
    sma_votes,
)
from trading.services.strategy_v9 import (
    DEFAULT_V9_CONFIG,
    V9Config,
    V9Replay,
    correlation_at,
    gross_at,
    multiplier,
    replay_v9,
)

logger = logging.getLogger(__name__)

STRATEGY_KEY = "v9"
STRATEGY_LABEL = "Strategy V9 (Candidate — Paper)"

#: The V9 knobs a ``config`` mapping may override.  Everything else in the
#: mapping is a V8 knob and lands on the base config.
V9_KNOBS = ("c_ref", "lo", "hi", "thr", "corr_look", "lev", "vol_look")


class V9Engine(V8Engine):
    """Compute, size and describe one V9 target allocation."""

    STRATEGY_KEY = STRATEGY_KEY
    STRATEGY_NAME = "V9"
    LAST_REBALANCE_FIELD = "v9_last_rebalance_session"

    def __init__(
        self,
        portfolio: Any = None,
        settings: Any = None,
        config: Optional[Mapping[str, Any]] = None,
        decision_date: Any = None,
    ):
        merged = dict(config or {})
        v9_overrides = {k: merged.pop(k) for k in list(merged) if k in V9_KNOBS}
        nested = merged.pop("base", None)
        if isinstance(nested, Mapping):
            merged = {**dict(nested), **merged}
        base: V8Config = DEFAULT_V8_CONFIG
        if merged:
            base = replace(DEFAULT_V8_CONFIG, **merged)
        v9config: V9Config = replace(DEFAULT_V9_CONFIG, base=base, **v9_overrides)
        super().__init__(
            portfolio=portfolio,
            settings=settings,
            config=base.as_dict(),
            decision_date=decision_date,
        )
        # ``self.config`` stays the base V8Config so every inherited method
        # (grid, warmup, top_n, data key) keeps working; the V9 knobs live on
        # ``self.v9config``.
        self.v9config: V9Config = v9config
        self.last_v9_replay: Optional[V9Replay] = None
        self.last_diagnostics: Dict[str, Any] = {}
        self._replay_start: Optional[str] = None

    # -- replay ------------------------------------------------------------

    def replay_v9(self, panel: Optional[V8Panel] = None) -> Optional[V9Replay]:
        """Replay V9 over the stored panel, cached by data fingerprint + knobs."""

        panel = panel if panel is not None else self.load_panel()
        if panel.close.empty:
            self.last_error = "no stored price panel for the V9 universe"
            return None
        references = self.load_references(panel.dates)
        missing = [t for t, s in references.items() if not np.isfinite(s).all()]
        if missing:
            self.last_error = (
                "reference series incomplete for "
                + ", ".join(sorted(missing))
                + "; cannot compute the V9 regime vote or beta caps"
            )
            return None

        start = self._rebalance_start(panel, self._spy_calendar())
        if start is None:
            self.last_error = (
                "cannot place the V9 rebalance grid: the panel starts "
                f"{panel.dates[0].date()}, which is not on the SPY calendar"
            )
            return None
        self._replay_start = start

        _pulse("v9_replay_key")
        # ``_data_key`` embeds the base V8 config only; the V9 knobs change the
        # replay too, so they are appended to the key.
        key = self._cache_key(
            "v9_replay",
            self._data_key(),
            str(panel.close.shape),
            start,
            str(self.v9config.as_dict()),
        )
        cached = cache.get(key)
        if cached is not None:
            self.last_v9_replay = cached
            self.last_replay = cached
            return cached
        try:
            _pulse("v9_replay")
            result = replay_v9(panel, references, self.v9config, start=start, strict=False)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("[V9Engine] replay failed: %s", exc)
            self.last_error = f"V9 replay failed: {exc}"
            return None
        cache.set(key, result, REPLAY_CACHE_SECONDS)
        self.last_v9_replay = result
        self.last_replay = result
        return result

    def replay(self, panel: Optional[V8Panel] = None) -> Optional[V9Replay]:
        """The V9 replay (alias of :meth:`replay_v9`)."""

        return self.replay_v9(panel)

    # -- decision ----------------------------------------------------------

    def _dd_base_series(
        self, result: V9Replay, panel: V8Panel, start: Optional[str]
    ) -> pd.Series:
        """The base book's drawdown at every panel date.

        Mirrors ``strategy_v9.replay_v9`` exactly: the drawdown is measured on
        the sample return series (``(1 + base).cumprod()``) so the running max
        starts at the first sample session, not at the panel's warmup.  The
        replay only stores it on grid dates; the live decision row is off-grid
        most sessions, so the series is rebuilt here for every date.
        """

        base_ret = result.base.sample_returns(start)
        eqb = (1.0 + base_ret).cumprod()
        ddb = eqb / eqb.cummax() - 1.0
        return ddb.reindex(panel.dates).fillna(0.0)

    def selection(self, panel: Optional[V8Panel] = None) -> Optional[V8Selection]:
        """Today's V9 target book, or ``None`` with ``last_error`` set."""

        panel = panel if panel is not None else self.load_panel()
        if panel.close.empty:
            self.last_error = "no stored price panel for the V9 universe"
            return None
        if panel.close.shape[1] < MIN_UNIVERSE:
            self.last_error = (
                f"V9 needs at least {MIN_UNIVERSE} names to form a cross-section; "
                f"the stored panel has {panel.close.shape[1]}"
            )
            return None
        if len(panel.dates) < self.config.warmup + 2:
            self.last_error = (
                f"V9 needs {self.config.warmup + 2} sessions of history; the "
                f"stored panel has {len(panel.dates)}"
            )
            return None

        references = self.load_references(panel.dates)
        missing = [t for t, s in references.items() if not np.isfinite(s).all()]
        if missing:
            self.last_error = (
                "reference series incomplete for " + ", ".join(sorted(missing))
            )
            return None

        result = self.replay_v9(panel)
        if result is None:
            return None
        base = result.base
        if base.cap_scale is None:
            self.last_error = "V9 replay did not record a cap path"
            return None

        signals = build_signals(panel, self.config)
        regime = sma_votes(references["SPY"], self.config.windows).fillna(0.0).clip(0.0, 1.0)
        j = len(panel.dates) - 1

        # The cap multiplier for the decision bar is the one the base replay
        # itself used (the pass-1 path), exactly as V8Engine.selection reads it.
        cap_scale = float(base.cap_scale.iloc[j])
        if not np.isfinite(cap_scale):
            cap_scale = 1.0

        held = []
        if self.portfolio is not None:
            held = [
                position.stock.ticker.upper()
                for position in self.portfolio.positions.exclude(quantity=0).select_related(
                    "stock"
                )
            ]
        v8sel = select(
            panel,
            signals,
            regime,
            j,
            held=held,
            config=self.config,
            cap_scale=cap_scale,
        )
        if not v8sel.picks:
            self.last_error = (
                "no eligible name passed the V9 filter on "
                f"{panel.dates[j].date()}; refusing to rebalance"
            )
            return None

        # The gross swap: V8's vol target is replaced by the drawdown-gated
        # correlation multiplier.  ``rho`` is measured on the *live* picks (the
        # rank-buffer keep rule can hold a name the pure backtest would have
        # sold); the replay's own ``rho`` series uses the backtest picks.
        rho_j = correlation_at(signals["ret"], v8sel.picks, j, self.v9config.corr_look)
        expo_j = float(v8sel.cap_scale)
        dd_series = self._dd_base_series(result, panel, self._replay_start)
        dd_j = float(dd_series.iloc[j])
        m_eff = multiplier(rho_j, expo_j, dd_j, self.v9config)
        gross = gross_at(v8sel.regime, m_eff, expo_j, self.v9config)

        equal = 1.0 / len(v8sel.picks)
        max_name = self.v9config.lev / self.config.top_n
        weights = {t: float(min(equal * gross, max_name)) for t in v8sel.picks}
        selection = V8Selection(
            picks=list(v8sel.picks),
            weights=weights,
            gross=float(sum(weights.values())),
            regime=v8sel.regime,
            vol_scale=m_eff,
            cap_scale=expo_j,
            realised_vol=None,
            ranked=v8sel.ranked,
        )
        self.last_selection = selection
        self.last_diagnostics = {
            "rho": rho_j,
            "dd_base": dd_j,
            "m_eff": m_eff,
            "expo": expo_j,
            "gross": float(sum(weights.values())),
        }
        return selection

    # -- plan --------------------------------------------------------------

    def _plan_extras(self, selection: V8Selection) -> Dict[str, Any]:
        """V9 telemetry: the multiplier, the correlation and the drawdown gate."""

        diag = self.last_diagnostics or {}
        rho = diag.get("rho")
        return {
            "m_eff": round(float(diag.get("m_eff", selection.vol_scale)), 4),
            "rho": round(float(rho), 4) if rho is not None else None,
            "dd_base": round(float(diag.get("dd_base", 0.0)), 4),
            "expo": round(float(diag.get("expo", selection.cap_scale)), 4),
            "cap_scale": round(selection.cap_scale, 4),
        }


def get_v9_engine(portfolio: Any = None, settings: Any = None) -> V9Engine:
    return V9Engine(portfolio=portfolio, settings=settings)


__all__ = [
    "STRATEGY_KEY",
    "STRATEGY_LABEL",
    "V9_KNOBS",
    "V9Engine",
    "get_v9_engine",
]
