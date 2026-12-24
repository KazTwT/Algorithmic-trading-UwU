"""The extended sample for the pre-registered V8 forward test.

``docs/v8_forward_test.md`` extends the sweep's 2,260-session sample with the
forward window and re-runs the sweep's paired stationary block bootstrap on it.
The live DB panel cannot serve that read: it starts 2024-01-02 (749 sessions),
so its caps and its bootstrap would be estimated on a different sample than the
sweep's.  This module builds the extended sample instead:

* the research CSV panel -- ``stage_a`` + ``tsmom`` + ``refs/membership.csv``
  under ``DATA_DIR`` -- which reproduces the published headline exactly
  (53.80% / 1.486 / -25.85% on 2,260 sessions, 2017-01-04..2025-12-30);
* spliced with the live DB bars after the CSV panel's last session, rescaled
  per ticker so the join is continuous.  The DB's ``adjusted_close`` is fixed
  at ingest, so a name that paid a dividend since differs from the CSV by up
  to ~1%; the tail is multiplied by the ratio of the two panels on their last
  shared session (volume divided by the same factor, so dollar volume is
  unchanged).
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Tuple

import numpy as np
import pandas as pd
from django.conf import settings as django_settings

from trading.management.commands.backtest_v8 import (
    load_membership,
    load_panel,
    load_reference,
)
from trading.services.engine_v8 import CAP_TICKERS, V8Engine
from trading.services.strategy_v8 import V8Panel


def research_root() -> str:
    """The directory holding ``stage_a/``, ``tsmom/`` and ``refs/``."""

    return str(django_settings.DATA_DIR)


def load_research(
    root: Optional[str] = None,
) -> Tuple[V8Panel, Dict[str, pd.Series]]:
    """The CSV research panel and its four reference series."""

    root = root or research_root()
    panel = load_panel(panel_root=root)
    references = {
        ticker: load_reference("", ticker, panel.dates, panel_root=root)
        for ticker in CAP_TICKERS
    }
    return panel, references


def splice_tail(
    panel: V8Panel,
    references: Mapping[str, pd.Series],
    tail_panel: V8Panel,
    tail_references: Mapping[str, pd.Series],
) -> Tuple[V8Panel, Dict[str, pd.Series], Dict[str, Any]]:
    """Append the live tail to the research panel on the research scale."""

    last = panel.dates[-1]
    tail_dates = tail_panel.dates[tail_panel.dates > last]
    info: Dict[str, Any] = {
        "csv_last": str(last.date()),
        "tail_sessions": int(len(tail_dates)),
    }
    if len(tail_dates) == 0:
        return panel, dict(references), info

    shared = panel.dates.intersection(tail_panel.dates)
    if len(shared) == 0:
        raise ValueError(
            "the live panel does not overlap the research panel, so the tail "
            "cannot be put on the research scale"
        )
    boundary = shared[-1]
    cols = panel.close.columns
    scale = panel.close.loc[boundary] / tail_panel.close.loc[boundary].reindex(cols)
    info["boundary"] = str(boundary.date())
    info["rescaled"] = int(np.isfinite(scale).sum())

    def _scaled(frame: pd.DataFrame) -> pd.DataFrame:
        return frame.loc[tail_dates].reindex(columns=cols) * scale

    close = pd.concat([panel.close, _scaled(tail_panel.close)])
    high = pd.concat([panel.high, _scaled(tail_panel.high)])
    low = pd.concat([panel.low, _scaled(tail_panel.low)])
    volume = pd.concat(
        [
            panel.volume,
            tail_panel.volume.loc[tail_dates].reindex(columns=cols) / scale,
        ]
    )
    extended = V8Panel(close=close, high=high, low=low, volume=volume)

    out_refs: Dict[str, pd.Series] = {}
    for ticker, series in references.items():
        tail = tail_references[ticker].reindex(tail_dates)
        factor = series.loc[boundary] / tail_references[ticker].loc[boundary]
        out_refs[ticker] = pd.concat([series, tail * factor])
    return extended, out_refs, info


def load_extended(
    engine: Optional[V8Engine] = None, root: Optional[str] = None
) -> Tuple[V8Panel, Dict[str, pd.Series], Dict[str, Any]]:
    """The extended sample: the research CSV panel plus the live DB tail."""

    root = root or research_root()
    panel, references = load_research(root)
    engine = engine if engine is not None else V8Engine()
    tail_panel = engine.load_panel()
    if tail_panel.close.empty:
        raise ValueError("no live price panel to extend the research sample with")
    tail_references = engine.load_references(tail_panel.dates)
    panel, references, info = splice_tail(
        panel, references, tail_panel, tail_references
    )
    member = load_membership("", panel.dates, panel.close.columns, panel_root=root)
    if member is None:
        raise ValueError(f"no membership mask at {root}/refs/membership.csv")
    panel.member = member
    info["sessions"] = int(len(panel.dates))
    info["first"] = str(panel.dates[0].date())
    info["last"] = str(panel.dates[-1].date())
    return panel, references, info


__all__ = [
    "load_extended",
    "load_research",
    "research_root",
    "splice_tail",
]
