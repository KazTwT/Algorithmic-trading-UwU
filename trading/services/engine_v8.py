"""Live dispatch host for Strategy V8 — the cross-sectional momentum book.

V8 is the research book the audit published: TOP_N=4, a 60-session t-stat
signal, an 11-window SPY regime vote, a 0.99 vol target, four beta caps and a
3.50x gross ceiling.  ``trading/services/strategy_v8.py`` owns every number;
this module is only the bridge between that arithmetic and the database:

* **Price data** comes from ``trading_pricedata`` (``PriceData``).  This module
  only ever *reads* that table.
* **State** is not persisted.  The book is replayed over the stored panel on
  every cycle, so the outcome is a pure function of the bars: no stale counter
  can survive a restart.  The replay is cached by a data fingerprint because it
  only changes when a bar is added.
* **Sizing** converts target weights into whole-share allocations against the
  portfolio's own equity.  V8 is a *leveraged* book (gross up to 3.50x), so
  unlike the retired V10.1 book the notional can exceed equity; the cash
  cushion only reserves room for the open gap on the long side.
* **Execution** is left to ``AutoTraderService.rebalance()``; ``plan()`` is
  side-effect free so the same numbers can be inspected before anything trades.

The engine fails closed.  A universe too small to form a cross-section, a
session that cannot prove an RTH close, a missing adjusted close, a stale
decision session, a book above the audit's capacity ceiling or a target that
cannot buy one share all produce ``ready=False`` with a message, never a
partial book.
"""

from __future__ import annotations

import hashlib
import logging
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd
from django.core.cache import cache
from django.db.models import Count, Max, Min, Q, Sum

from trading.models import IndexMembership, PriceData, Stock
from trading.services.market_calendar import expected_decision_session, is_trading_day
from trading.services.bar_provenance import rth_close_problem
from trading.services.strategy_v8 import (
    DEFAULT_V8_CONFIG,
    PRICE_ALIASES,
    REBAL_ANCHOR,
    REFERENCE_TICKERS,
    V8Config,
    V8Panel,
    V8Replay,
    V8Selection,
    replay,
    select,
    build_signals,
    sma_votes,
)
from trading.services.v8_friction import CAPACITY_CEILING, friction_at

logger = logging.getLogger(__name__)

STRATEGY_KEY = "v8"
STRATEGY_LABEL = "Strategy V8 (Cross-Sectional Momentum)"
#: The regime vote and the first beta cap are measured against SPY.
REGIME_TICKER = "SPY"
#: Every reference the caps need, plus the regime ticker.
CAP_TICKERS: Tuple[str, ...] = REFERENCE_TICKERS
#: Fraction of equity that may be committed before leverage is applied.
CASH_CUSHION = Decimal("0.997")
FALLBACK_CAPITAL = Decimal("250000.00")
#: The live engine replays the *whole* stored panel, not a window.  The four
#: beta caps are a rolling 85-session beta of the book's own return series, and
#: that series only exists after a pass over the panel: a 420-session window
#: starts the book from cash and lands on a different cap path (measured: 26/40
#: decision dates matched the backtest, max |diff| 0.36).  The replay is cached
#: by data fingerprint, so the cost is paid once per new bar, not per cycle.
#: Below this many eligible names the cross-section is not a cross-section.
MIN_UNIVERSE = 40
#: Sizing only needs the newest usable RTH close.
LATEST_QUOTE_LOOKBACK_BARS = 10
#: How long a replay stays cached.  It is keyed by the data fingerprint, so a
#: new bar invalidates it immediately; the TTL only bounds memory.
REPLAY_CACHE_SECONDS = 60 * 60 * 12
#: The in-process cache dies with the process, so every restart (deploy, OOM
#: kill) paid the full panel rebuild on the first page load -- ~80s on the
#: 448k-row universe, and a ~100 MB transient peak on top of a container that
#: already sits at ~370 MB of its 512 MiB.  The panel is a pure function of the
#: stored bars, so it is written to the persistent disk under the same
#: fingerprint and reloaded in about a second after a restart.
#:
#: The panel is deliberately NOT kept in LocMemCache.  Pickled it is 73 MB per
#: entry, and the key carries the data fingerprint, so every new bar added a
#: second entry while the old one lived out its 12 h TTL: the 512 MiB container
#: went 430 MB -> 502 MB -> OOM-killed on 2026-12-24.  The disk npz reloads in
#: ~0.06 s locally (~1 s on the 0.1-CPU container) and the arrays are freed
#: when the cycle drops the panel, so the disk copy is the only cache.
PANEL_DISK_CACHE_VERSION = 1
#: One file per data fingerprint; a new bar writes a new one, so keep only the
#: newest few (each is ~15 MB) instead of filling the 10 GB disk.
PANEL_DISK_CACHE_KEEP = 3


def _pulse(stage: str) -> None:
    """Tell the watchdog the V8 plan is still making progress.

    A cold panel load plus replay on the 0.1-CPU Render container runs past
    the 90s hang threshold, so the watchdog logged a false "thread frozen"
    alert on every rebalance.  ``pulse_if_active`` is a no-op outside the
    daemon (a backtest never pulses), so this cannot invent a heartbeat.
    """

    try:
        from trading.services.watchdog import pulse_if_active

        pulse_if_active(stage)
    except Exception:  # pragma: no cover - liveness must never break a plan
        logger.debug("[V8Engine] progress pulse failed", exc_info=True)


def _dec(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


class V8Engine:
    """Compute, size and describe one V8 target allocation."""

    #: Strategy key stamped on plans and refusals.
    STRATEGY_KEY = STRATEGY_KEY
    #: Human name used in the plan message.
    STRATEGY_NAME = "V8"
    #: ``SystemSettings`` field recording the last executed decision session.
    LAST_REBALANCE_FIELD = "v8_last_rebalance_session"

    def __init__(
        self,
        portfolio: Any = None,
        settings: Any = None,
        config: Optional[Mapping[str, Any]] = None,
        decision_date: Optional[date] = None,
    ):
        self.portfolio = portfolio
        self.settings = settings
        merged = DEFAULT_V8_CONFIG.as_dict()
        if config:
            merged.update(dict(config))
        self.config: V8Config = V8Config(
            top_n=int(merged["top_n"]),
            rank_buffer=int(merged["rank_buffer"]),
            rebal=int(merged["rebal"]),
            vol_look=int(merged["vol_look"]),
            target_vol=float(merged["target_vol"]),
            look=int(merged["look"]),
            min_dollar_vol=float(merged["min_dollar_vol"]),
            windows=tuple(merged["windows"]),
            gross_ceiling=float(merged["gross_ceiling"]),
            cap_reference_ceiling=float(merged["cap_reference_ceiling"]),
            signal_window=int(merged["signal_window"]),
            warmup=int(merged["warmup"]),
            cost_bps=float(merged["cost_bps"]),
            financing=float(merged["financing"]),
            caps=tuple(tuple(c) for c in merged["caps"]),
        )
        self.decision_date = decision_date
        self.last_error: Optional[str] = None
        self.last_selection: Optional[V8Selection] = None
        self.last_replay: Optional[V8Replay] = None
        self.universe_size = 0

    # -- clock -------------------------------------------------------------

    def _decision_cutoff(self) -> date:
        """Newest session whose close is final and usable by V8."""

        return self.decision_date or expected_decision_session()

    # -- panel -------------------------------------------------------------

    def load_panel(self) -> V8Panel:
        """Read the stored universe as one adjusted OHLCV panel.

        Every price field is put on the adjusted scale (``open``/``high``/``low``
        multiplied by ``adjusted_close / close``, volume divided by the same
        factor) so a window that straddles a split is not marked at two
        different scales.  A row that cannot prove an RTH close, or that has no
        positive adjusted close, is dropped -- never substituted.

        The whole stored history is read, not a window: the beta caps are built
        from the book's own return series, which only exists after a pass over
        the panel.  The result is written to the persistent disk under the data
        fingerprint and reloaded from there, so the rebuild is paid once per new
        bar; it is not kept in the in-process cache (see
        ``PANEL_DISK_CACHE_VERSION``).

        The four reference tickers are excluded: they live in the same table
        but the backtest's panel (``data/stage_a``) does not contain them, and
        leaving them in changes the cross-section -- measured on the CSV panel,
        333 of 452 plans differ and QQQ is picked.
        """

        cutoff = self._decision_cutoff()
        _pulse("v8_data_key")
        key = self._cache_key("v8_panel", self._data_key())
        disk_path = self._panel_disk_path(key)
        if disk_path is not None:
            disk_panel = self._load_panel_from_disk(disk_path)
            if disk_panel is not None:
                return disk_panel
        rows = PriceData.objects.filter(date__lte=cutoff).exclude(
            stock__ticker__in=CAP_TICKERS
        )

        # The panel is filled straight into four float arrays.  The previous
        # shape -- four nested ``{ticker: {date: value}}`` dicts -- peaked at
        # ~645 MB on the 188k-row panel, more than the 512Mi container the
        # daemon runs in, so the first cycle after every boot was OOM-killed.
        # The same panel costs ~15 MB of arrays.
        days = list(rows.order_by("date").values_list("date", flat=True).distinct())
        if not days:
            return V8Panel(
                close=pd.DataFrame(),
                high=pd.DataFrame(),
                low=pd.DataFrame(),
                volume=pd.DataFrame(),
            )
        day_index = {day: i for i, day in enumerate(days)}
        width = rows.values("stock__ticker").distinct().count()
        close = np.full((len(days), width), np.nan)
        high = np.full((len(days), width), np.nan)
        low = np.full((len(days), width), np.nan)
        volume = np.full((len(days), width), np.nan)
        columns: List[str] = []
        column_index: Dict[str, int] = {}
        seen = 0

        stream = (
            rows.order_by("date")
            .values_list(
                "stock__ticker",
                "date",
                "high",
                "low",
                "close",
                "adjusted_close",
                "volume",
                "session_kind",
                "close_minute_et",
            )
            .iterator(chunk_size=20000)
        )
        for ticker, day, hi, lo, cl, adjusted, vol, kind, minute in stream:
            if seen % 20000 == 0:
                _pulse("v8_panel_load")
            seen += 1
            if cl is None or float(cl) <= 0:
                continue
            if adjusted is None or float(adjusted) <= 0:
                continue
            if rth_close_problem(day, kind, minute):
                continue
            col = column_index.get(ticker)
            if col is None:
                col = len(columns)
                column_index[ticker] = col
                columns.append(ticker)
            row = day_index[day]
            raw = float(cl)
            adj = float(adjusted)
            factor = adj / raw
            share_volume = float(vol or 0)
            if factor > 0 and share_volume:
                share_volume = share_volume / factor
            close[row, col] = adj
            high[row, col] = float(hi or cl) * factor
            low[row, col] = float(lo or cl) * factor
            volume[row, col] = share_volume

        if not columns:
            return V8Panel(
                close=pd.DataFrame(),
                high=pd.DataFrame(),
                low=pd.DataFrame(),
                volume=pd.DataFrame(),
            )

        used = len(columns)
        if used != width:
            # Only copy when a column was dropped: the full-width slice is a
            # 72 MB copy on the 4267x532 panel and the rebuild is the peak.
            close = close[:, :used]
            high = high[:, :used]
            low = low[:, :used]
            volume = volume[:, :used]

        # A session with no usable bar for any name is not a panel row: the
        # dict build only ever saw dates that carried a value.
        keep = ~np.isnan(close).all(axis=1)
        if not keep.all():
            close = close[keep]
            high = high[keep]
            low = low[keep]
            volume = volume[keep]
            days = [day for day, ok in zip(days, keep) if ok]

        # ``days`` is a list of ``datetime.date``; everything downstream
        # (``load_references`` reindexing, ``_rebalance_start``'s searchsorted,
        # ``replay``'s ``np.datetime64`` lookup) assumes a DatetimeIndex.
        index = pd.DatetimeIndex(pd.to_datetime(days))
        panel = V8Panel(
            close=pd.DataFrame(close, index=index, columns=columns),
            high=pd.DataFrame(high, index=index, columns=columns),
            low=pd.DataFrame(low, index=index, columns=columns),
            volume=pd.DataFrame(volume, index=index, columns=columns),
        )
        panel.member = self.load_membership(index, panel.close.columns)
        self.universe_size = int(panel.close.shape[1])
        if disk_path is not None:
            self._save_panel_to_disk(disk_path, panel)
        return panel

    # -- panel disk cache --------------------------------------------------

    def _panel_disk_path(self, key: str) -> Optional[Path]:
        """Where the panel for ``key`` lives on the persistent disk, if any."""

        from django.conf import settings as django_settings

        data_dir = getattr(django_settings, "DATA_DIR", None)
        if not data_dir:
            return None
        folder = Path(data_dir) / "cache"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        return folder / f"{key.replace(':', '_')}_v{PANEL_DISK_CACHE_VERSION}.npz"

    def _load_panel_from_disk(self, path: Path) -> Optional[V8Panel]:
        """Rebuild a ``V8Panel`` from its ``.npz`` copy, or ``None``."""

        if not path.exists():
            return None
        try:
            with np.load(path, allow_pickle=False) as data:
                index = pd.DatetimeIndex(data["dates"])
                columns = [str(name) for name in data["columns"]]
                close = pd.DataFrame(data["close"], index=index, columns=columns)
                high = pd.DataFrame(data["high"], index=index, columns=columns)
                low = pd.DataFrame(data["low"], index=index, columns=columns)
                volume = pd.DataFrame(data["volume"], index=index, columns=columns)
                member = None
                if "member" in data.files:
                    member = pd.DataFrame(
                        data["member"], index=index, columns=columns
                    )
        except Exception as exc:
            logger.warning("[V8Engine] panel disk cache unreadable (%s): %s", path, exc)
            return None
        panel = V8Panel(
            close=close, high=high, low=low, volume=volume, member=member
        )
        self.universe_size = int(close.shape[1])
        return panel

    def _save_panel_to_disk(self, path: Path, panel: V8Panel) -> None:
        """Write the panel beside the audit log so a restart skips the rebuild."""

        payload = {
            "dates": panel.close.index.to_numpy(),
            "columns": np.array([str(name) for name in panel.close.columns]),
            "close": panel.close.to_numpy(dtype=float),
            "high": panel.high.to_numpy(dtype=float),
            "low": panel.low.to_numpy(dtype=float),
            "volume": panel.volume.to_numpy(dtype=float),
        }
        if panel.member is not None:
            payload["member"] = panel.member.to_numpy(dtype=bool)
        tmp = path.with_name(path.name + ".tmp")
        try:
            with open(tmp, "wb") as handle:
                np.savez(handle, **payload)
            os.replace(tmp, path)
        except Exception as exc:
            logger.warning("[V8Engine] panel disk cache write failed (%s): %s", path, exc)
            try:
                tmp.unlink()
            except OSError:
                pass
            return
        self._prune_panel_disk_cache(path)

    def _prune_panel_disk_cache(self, keep_path: Path) -> None:
        """Keep only the newest ``PANEL_DISK_CACHE_KEEP`` panel files."""

        try:
            siblings = sorted(
                keep_path.parent.glob("v8_panel_*.npz"),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        for stale in siblings[PANEL_DISK_CACHE_KEEP:]:
            try:
                stale.unlink()
            except OSError:
                pass

    def load_membership(
        self, index: pd.Index, columns: pd.Index
    ) -> Optional[pd.DataFrame]:
        """The survivorship mask, or ``None`` when the table is empty.

        Mirrors ``backtest_v8.load_membership`` exactly: a name is a member from
        its ``start_date`` up to (not including) its ``end_date``, and an index
        ticker that was renamed is translated to the panel's column name.
        """

        rows = list(
            IndexMembership.objects.values_list("ticker", "start_date", "end_date")
        )
        if not rows:
            return None
        out = pd.DataFrame(False, index=index, columns=columns)
        for ticker, start, end in rows:
            a = index.searchsorted(pd.Timestamp(start))
            b = len(index) if end is None else index.searchsorted(pd.Timestamp(end))
            if a >= b:
                continue
            symbol = ticker
            if symbol not in columns:
                symbol = PRICE_ALIASES.get(symbol, symbol.replace(".", "-"))
            if symbol in out.columns:
                col = out.columns.get_loc(symbol)
                out.iloc[a:b, col] = True
        return out

    def load_references(self, index: pd.Index) -> Dict[str, pd.Series]:
        """The four cap/regime reference series, aligned to ``index``."""

        out: Dict[str, pd.Series] = {}
        for ticker in CAP_TICKERS:
            _pulse("v8_references")
            series = (
                PriceData.objects.filter(
                    stock__ticker=ticker,
                    date__lte=self._decision_cutoff(),
                )
                .exclude(adjusted_close__isnull=True)
                .order_by("date")
                .values_list("date", "adjusted_close")
            )
            values = {
                day: float(adj)
                for day, adj in series
                if adj is not None and float(adj) > 0
            }
            out[ticker] = pd.Series(values).reindex(index)
        return out

    def _spy_calendar(self) -> pd.DatetimeIndex:
        """Every SPY session up to the cutoff -- the backtest's session calendar.

        ``load_references`` reindexes SPY to the panel's dates, which drops the
        sessions before the panel starts.  The rebalance grid is anchored at
        ``REBAL_ANCHOR`` on the full calendar, so the phase has to be measured
        against the SPY series' own dates.
        """

        days = (
            PriceData.objects.filter(
                stock__ticker="SPY",
                date__lte=self._decision_cutoff(),
                adjusted_close__gt=0,
            )
            .order_by("date")
            .values_list("date", flat=True)
        )
        return pd.DatetimeIndex(pd.to_datetime(list(days)))

    # -- replay ------------------------------------------------------------

    def _cache_key(self, prefix: str, *parts: str) -> str:
        """A short, memcached-safe cache key for a long fingerprint.

        The data fingerprint carries the whole config dict and the aggregate
        sums, so the raw string runs past memcached's 250-byte key limit and
        contains spaces.  Hashing keeps the key fixed-length and safe on any
        backend; the fingerprint itself is unchanged.
        """

        digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()
        return f"{prefix}:{digest}"

    def _data_key(self) -> str:
        """Cheap fingerprint of the stored panel, without loading it.

        The full universe is ~1.7M rows, so the panel is cached by this key:
        the aggregate query is a few hundred milliseconds, the load is tens of
        seconds.  Any insert or edit changes a count or a sum.
        """

        cutoff = self._decision_cutoff()
        stats = PriceData.objects.filter(date__lte=cutoff).aggregate(
            rows=Count("id"),
            max_id=Max("id"),
            last=Max("date"),
            first=Min("date"),
            close_sum=Sum("close"),
            adjusted_sum=Sum("adjusted_close"),
            volume_sum=Sum("volume"),
            # Provenance is part of the fingerprint too: a bar corrected from
            # ``overnight`` to ``rth`` changes no price, so without these two
            # the cached panel would keep the dropped row for up to 12 hours.
            rth_rows=Count("id", filter=Q(session_kind="rth")),
            # A legacy ``unknown`` row corrected to ``overnight`` leaves
            # ``rth_rows`` at zero but drops the bar from the panel, so count
            # the refused kinds as well.
            refused_rows=Count(
                "id", filter=~Q(session_kind__in=["", "unknown", "rth"])
            ),
            minute_sum=Sum("close_minute_et"),
        )
        return "|".join(
            [
                str(cutoff),
                str(stats["rows"]),
                str(stats["max_id"]),
                str(stats["last"]),
                str(stats["first"]),
                str(stats["close_sum"]),
                str(stats["adjusted_sum"]),
                str(stats["volume_sum"]),
                str(stats["rth_rows"]),
                str(stats["refused_rows"]),
                str(stats["minute_sum"]),
                str(self._membership_key()),
                str(self.config.as_dict()),
            ]
        )

    @staticmethod
    def _membership_key() -> str:
        """Fingerprint of the survivorship mask, so a mask edit busts the cache."""

        agg = IndexMembership.objects.aggregate(
            rows=Count("id"), max_id=Max("id"), last=Max("end_date")
        )
        return f"{agg['rows']}/{agg['max_id']}/{agg['last']}"

    def _rebalance_start(
        self, panel: V8Panel, calendar: pd.DatetimeIndex
    ) -> Optional[str]:
        """The ``start`` date that puts the replay on the backtest's grid.

        The backtest anchors its rebalance grid at ``REBAL_ANCHOR`` (2017-01-03):
        ``(i - i0 - 1) % rebal == 0``.  A panel that covers the anchor uses it
        directly.  A shorter panel starts after the anchor, so the phase is
        recovered from the SPY calendar -- the full session calendar, not the
        panel's own dates -- and the replay is handed the date that lands on
        the same sessions.
        """

        anchor = pd.Timestamp(REBAL_ANCHOR)
        if panel.dates[0] <= anchor:
            return REBAL_ANCHOR
        if len(calendar) == 0 or calendar[0] > anchor:
            # The calendar does not reach the anchor, so the phase is
            # unknowable: anchor the grid at the panel start.
            return str(panel.dates[0].date())
        i0 = int(np.searchsorted(calendar.values, np.datetime64(anchor)))
        pos = int(calendar.get_indexer([panel.dates[0]])[0])
        if pos < 0:
            return None
        off = (i0 - pos) % self.config.rebal
        return str(panel.dates[off].date())

    def rebalance_grid_offset(self, panel: V8Panel) -> Optional[int]:
        """Sessions since the last rebalance-grid decision date.

        The backtest rebalances every ``rebal`` sessions on a grid anchored at
        ``REBAL_ANCHOR``: the decision dates are ``dates[i0], dates[i0 +
        rebal], ...`` where ``i0`` is the index of ``start``.  ``0`` means the
        panel's last session is a decision date; ``None`` means the grid cannot
        be placed (``replay`` refuses in that case anyway).
        """

        start = self._rebalance_start(panel, self._spy_calendar())
        if start is None:
            return None
        i0 = int(
            np.searchsorted(panel.dates.values, np.datetime64(pd.Timestamp(start)))
        )
        return (len(panel.dates) - 1 - i0) % self.config.rebal

    def rebalance_due(self, panel: V8Panel, expected: date) -> Tuple[bool, str]:
        """Whether the live book may trade this decision session.

        The host runs every ``execution_interval_minutes`` (15 by default) but
        the backtest rebalances once every ``rebal`` sessions.  Without this
        gate the live book would rebalance ~26 times a session instead of once
        every five, multiplying the cost drag the backtest assumes
        (``cost_bps`` per rebalance) by two orders of magnitude.  A grid
        session is traded once: ``SystemSettings.v8_last_rebalance_session``
        records the decision session that was executed.
        """

        offset = self.rebalance_grid_offset(panel)
        if offset is None:
            # ``replay`` refuses when the grid cannot be placed, so this is
            # only reachable on a panel the replay would reject anyway.
            return True, "rebalance grid unknown"
        if offset:
            return False, (
                f"decision session {expected} is {offset} session(s) past the "
                f"last {self.config.rebal}-session rebalance date"
            )
        last = getattr(self.settings, self.LAST_REBALANCE_FIELD, None)
        if last == expected:
            return False, f"decision session {expected} was already rebalanced"
        return True, (
            f"decision session {expected} is on the {self.config.rebal}-session "
            "rebalance grid"
        )

    def replay(self, panel: Optional[V8Panel] = None) -> Optional[V8Replay]:
        """Replay the book over the stored panel, cached by data fingerprint.

        The replay exists for one reason: the four beta caps are measured
        against the *book's own* return series, which only exists after a pass
        over the panel.  Caching it by fingerprint means the daemon pays for it
        once per new bar, not once per cycle.
        """

        panel = panel if panel is not None else self.load_panel()
        if panel.close.empty:
            self.last_error = "no stored price panel for the V8 universe"
            return None
        references = self.load_references(panel.dates)
        missing = [t for t, s in references.items() if not np.isfinite(s).all()]
        if missing:
            self.last_error = (
                "reference series incomplete for "
                + ", ".join(sorted(missing))
                + "; cannot compute the V8 regime vote or beta caps"
            )
            return None

        start = self._rebalance_start(panel, self._spy_calendar())
        if start is None:
            self.last_error = (
                "cannot place the V8 rebalance grid: the panel starts "
                f"{panel.dates[0].date()}, which is not on the SPY calendar"
            )
            return None

        _pulse("v8_replay_key")
        key = self._cache_key(
            "v8_replay",
            self._data_key(),
            str(panel.close.shape),
            start,
        )
        cached = cache.get(key)
        if cached is not None:
            self.last_replay = cached
            return cached
        try:
            _pulse("v8_replay")
            result = replay(panel, references, self.config, start=start, strict=False)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("[V8Engine] replay failed: %s", exc)
            self.last_error = f"V8 replay failed: {exc}"
            return None
        cache.set(key, result, REPLAY_CACHE_SECONDS)
        self.last_replay = result
        return result

    # -- decision ----------------------------------------------------------

    def selection(self, panel: Optional[V8Panel] = None) -> Optional[V8Selection]:
        """Today's target book, or ``None`` with ``last_error`` set."""

        panel = panel if panel is not None else self.load_panel()
        if panel.close.empty:
            self.last_error = "no stored price panel for the V8 universe"
            return None
        if panel.close.shape[1] < MIN_UNIVERSE:
            self.last_error = (
                f"V8 needs at least {MIN_UNIVERSE} names to form a cross-section; "
                f"the stored panel has {panel.close.shape[1]}"
            )
            return None
        if len(panel.dates) < self.config.warmup + 2:
            self.last_error = (
                f"V8 needs {self.config.warmup + 2} sessions of history; the "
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

        result = self.replay(panel)
        if result is None:
            return None

        signals = build_signals(panel, self.config)
        regime = sma_votes(references["SPY"], self.config.windows).fillna(0.0).clip(0.0, 1.0)
        j = len(panel.dates) - 1

        # The cap multiplier for the decision bar is the one the replay itself
        # used.  It is derived from the *pass-1* replay (uncapped, at
        # ``cap_reference_ceiling``), not from the capped book: recomputing it
        # from ``result.sample_returns(start)`` gives a different beta path
        # (measured on a 322x40 panel: 0.940 vs 1.000 at the decision bar, max
        # |diff| 0.18 over the panel).
        if result.cap_scale is None:
            self.last_error = "V8 replay did not record a cap path"
            return None
        cap_scale = float(result.cap_scale.iloc[j])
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
        selection = select(
            panel,
            signals,
            regime,
            j,
            held=held,
            config=self.config,
            cap_scale=cap_scale,
        )
        self.last_selection = selection
        if not selection.picks:
            self.last_error = (
                "no eligible name passed the V8 filter on "
                f"{panel.dates[j].date()}; refusing to rebalance"
            )
            return None
        return selection

    # -- sizing ------------------------------------------------------------

    def equity(self) -> Decimal:
        if self.portfolio is None:
            return Decimal("0.00")
        try:
            value = self.portfolio.calculate_total_value()
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("[V8Engine] calculate_total_value failed: %s", exc)
            value = getattr(self.portfolio, "total_value", None)
        equity = _dec(value) or Decimal("0.00")
        if equity <= 0:
            equity = _dec(getattr(self.portfolio, "current_cash", None)) or Decimal("0.00")
        return equity

    def latest_quotes(self) -> Dict[str, Tuple[date, Decimal]]:
        """Most recent raw close per ticker, with the date it was struck."""

        quotes: Dict[str, Tuple[date, Decimal]] = {}
        cutoff = self._decision_cutoff()
        for ticker in self.tickers():
            rows = (
                PriceData.objects.filter(stock__ticker=ticker, date__lte=cutoff)
                .exclude(close__isnull=True)
                .order_by("-date")
                .values_list("date", "close", "session_kind", "close_minute_et")[
                    :LATEST_QUOTE_LOOKBACK_BARS
                ]
            )
            for day, close, kind, minute in rows:
                if close is None or float(close) <= 0:
                    continue
                if rth_close_problem(day, kind, minute):
                    continue
                quotes[ticker] = (day, Decimal(str(close)))
                break
        return quotes

    def tickers(self) -> Tuple[str, ...]:
        """Every ticker the plan may need a price for."""

        selection = self.last_selection
        picks = tuple(selection.picks) if selection else ()
        return tuple(dict.fromkeys(CAP_TICKERS + picks))

    def ensure_universe(self, tickers: Optional[Tuple[str, ...]] = None) -> Dict[str, Stock]:
        stocks: Dict[str, Stock] = {}
        for ticker in tickers or self.tickers():
            stock, _ = Stock.objects.get_or_create(
                ticker=ticker,
                defaults={"name": ticker, "sector": "Equity"},
            )
            stocks[ticker] = stock
        return stocks

    # -- plan --------------------------------------------------------------

    def _refuse(self, message: str, **extra: Any) -> Dict[str, Any]:
        payload = {
            "ready": False,
            "data_ready": False,
            "decision_ready": False,
            "message": message,
            "strategy": self.STRATEGY_KEY,
            "regime": "RISK_OFF",
            "holdings": "",
            "targets": [],
            "allocations": {},
            "equity": self.equity(),
            "as_of": None,
            "expected_session": (self.decision_date or expected_decision_session()).isoformat(),
            "notes": (),
        }
        payload.update(extra)
        return payload

    def _plan_extras(self, selection: V8Selection) -> Dict[str, Any]:
        """Strategy-specific telemetry carried on the plan payload."""

        return {
            "vol_scale": round(selection.vol_scale, 4),
            "cap_scale": round(selection.cap_scale, 4),
            "realised_vol": (
                round(selection.realised_vol, 4) if selection.realised_vol else None
            ),
        }

    def plan(self) -> Dict[str, Any]:
        """Target allocation for the next open, with no side effects."""

        expected = self.decision_date or expected_decision_session()

        # The decision session's reference bars must prove an RTH close.  A
        # 23/5 feed can overwrite the date with an aggregate that closes at
        # 20:00; refusing here is the difference between "no close yet" and
        # "a close we are not allowed to use".
        unverified = []
        for ticker, kind, minute in PriceData.objects.filter(
            stock__ticker__in=CAP_TICKERS, date=expected
        ).values_list("stock__ticker", "session_kind", "close_minute_et"):
            problem = rth_close_problem(expected, kind, minute)
            if problem:
                unverified.append(f"{ticker}: {problem}")
        if unverified:
            return self._refuse(
                "unverified daily close for "
                + ", ".join(sorted(unverified))
                + "; refusing to rebalance (fail closed)",
                bar_provenance="unverified",
            )

        panel = self.load_panel()
        if panel.close.empty:
            return self._refuse(
                f"no stored price panel for the {self.STRATEGY_NAME} universe; "
                "refusing to rebalance"
            )
        _pulse("v8_selection")

        # Freshness is part of "ready".  V8 reads session-N close and trades
        # session-N+1, so the only valid decision during a session is the
        # previous completed session's close.
        latest = panel.dates[-1].date() if len(panel.dates) else None
        if latest != expected:
            return self._refuse(
                f"stale data: latest stored session is {latest}; expected the "
                f"completed {expected} session; refusing to rebalance"
            )

        selection = self.selection(panel)
        if selection is None:
            return self._refuse(
                self.last_error or f"{self.STRATEGY_NAME} produced no target book"
            )

        equity = self.equity()
        # The audit's cost curve breaks above the capacity ceiling: at $100M the
        # drag is 13.97%/yr against the 0.86% the backtest assumed.  Fail closed
        # rather than trade a book the audit says no longer works.
        if equity > CAPACITY_CEILING:
            return self._refuse(
                f"book equity ${equity:,.0f} is above the {self.STRATEGY_NAME} "
                f"capacity ceiling "
                f"${CAPACITY_CEILING:,.0f}; the audit's cost curve breaks above "
                "it; refusing to rebalance (fail closed)",
                decision_ready=True,
                friction=friction_at(float(equity)),
            )
        quotes = self.latest_quotes()
        stocks = self.ensure_universe(tuple(selection.picks))
        existing_by_ticker = {}
        if self.portfolio is not None:
            for position in self.portfolio.positions.exclude(quantity=0).select_related("stock"):
                existing_by_ticker.setdefault(position.stock.ticker.upper(), position.stock)

        # V8 is a leveraged book: the target weights sum to the gross the
        # regime vote, the vol target and the beta caps allow (up to 3.50x).
        # The budget is therefore equity * cushion * gross, not equity alone --
        # a 1x budget would silently truncate every leveraged target to cash.
        gross = Decimal(str(selection.gross_weight))
        budget = equity * CASH_CUSHION * gross
        allocations: Dict[Stock, int] = {}
        sized: List[Dict[str, Any]] = []
        missing: List[str] = []
        stale: List[str] = []
        unaffordable: List[str] = []

        for ticker in sorted(selection.weights, key=lambda t: selection.weights[t], reverse=True):
            weight = selection.weights[ticker]
            if weight <= 0:
                continue
            stock = stocks.get(ticker) or existing_by_ticker.get(ticker.upper())
            quote = quotes.get(ticker)
            if stock is None or quote is None or quote[1] <= 0:
                missing.append(ticker)
                continue
            price_day, price = quote
            if price_day != expected:
                stale.append(f"{ticker} ({price_day:%Y-%m-%d})")
                continue
            notional = min(budget, equity * CASH_CUSHION * Decimal(str(weight)))
            quantity = int(notional / price)
            if quantity <= 0:
                unaffordable.append(ticker)
                continue
            allocations[stock] = quantity
            budget -= Decimal(quantity) * price
            sized.append(
                {
                    "ticker": ticker,
                    "weight": round(weight, 4),
                    "quantity": quantity,
                    "price": float(price),
                }
            )

        if missing or stale or unaffordable:
            if missing:
                reason = (
                    "no usable price for target "
                    f"{', '.join(sorted(set(missing)))}; refusing to rebalance"
                )
            elif stale:
                reason = (
                    "stale price for target "
                    f"{', '.join(sorted(set(stale)))}; decision is {expected}; "
                    "refusing to rebalance"
                )
            else:
                reason = (
                    "cannot afford one share of target "
                    f"{', '.join(sorted(set(unaffordable)))}; refusing to rebalance"
                )
            return self._refuse(reason, decision_ready=True)

        # Anything the book no longer names is a sell to zero.
        wanted = {stock.ticker.upper() for stock in allocations}
        if self.portfolio is not None:
            for position in self.portfolio.positions.exclude(quantity=0).select_related("stock"):
                if position.stock.ticker.upper() not in wanted:
                    allocations[position.stock] = 0

        holdings = ", ".join(
            f"{ticker} {selection.weights[ticker]:.0%}" for ticker in selection.picks
        )
        due, due_note = self.rebalance_due(panel, expected)
        return {
            "ready": True,
            "data_ready": True,
            "decision_ready": True,
            "rebalance_due": due,
            "rebalance_note": due_note,
            "message": (
                f"{self.STRATEGY_NAME} regime {selection.regime:.0%}: target {holdings} "
                f"at {selection.gross_weight:.2f}x gross"
            ),
            "strategy": self.STRATEGY_KEY,
            "regime": "RISK_ON" if selection.regime >= 0.5 else "RISK_OFF",
            "holdings": holdings,
            "targets": sized,
            "allocations": allocations,
            "equity": equity,
            "friction": friction_at(float(equity)),
            "as_of": expected,
            "expected_session": expected.isoformat(),
            "notes": (),
            "weight_gross": round(selection.gross_weight, 4),
            "regime_vote": round(selection.regime, 4),
            **self._plan_extras(selection),
            "universe": self.universe_size,
            "ranked": selection.ranked[:10],
            "bar_provenance": "rth",
        }


def get_v8_engine(portfolio: Any = None, settings: Any = None) -> V8Engine:
    return V8Engine(portfolio=portfolio, settings=settings)


__all__ = [
    "CAP_TICKERS",
    "CASH_CUSHION",
    "FALLBACK_CAPITAL",
    "MIN_UNIVERSE",
    "REGIME_TICKER",
    "STRATEGY_KEY",
    "STRATEGY_LABEL",
    "V8Engine",
    "get_v8_engine",
]
