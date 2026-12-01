"""Read-only data-integrity checks for V10.1 prices and broker fills.

Three independent guards live here:

* **Corporate-action continuity.**  A raw close that jumps by a split-sized
  amount must be paired with a *continuous* adjusted close.  A 2-for-1 split
  therefore shows a ~50% drop in the raw series and a normal return in the
  adjusted series.  If the adjusted series jumps too, the adjustment is
  inconsistent: the history is suspect and V10.1 must not trade it.
* **Discontinuity guard.**  A single adjusted (and/or raw) bar far outside the
  recent return distribution is an unexplained gap.  It is marked suspect
  rather than averaged into SMA200 / vol20.
* **Fill reconciliation.**  Broker fills are matched to local ``Trade`` /
  ``TradeFill`` rows and the cash ledger.  Missing fills, quantity/price
  differences and cash drift are *reported*; this module never creates or
  mutates a trade.

Nothing in this module writes to the database.  The management command builds
on these functions and is safe to run against a read-only copy of the ledger.

The V10.1 signal thresholds (SMA200, 1.25% re-entry buffer, 20-day vol ladder)
and the 23/5 policy defaults are deliberately untouched.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# -- price-history thresholds ------------------------------------------------

#: A raw close move at/above this size is a corporate-action candidate
#: (2:1 split = -50%, 3:2 split = -33.3%, reverse splits move up).
CORPORATE_ACTION_RAW_MOVE = 0.30
#: The adjusted series is "continuous" through the event when its own return is
#: inside this band.  It must not repeat the raw split jump.
SPLIT_ADJUSTED_MAX_MOVE = 0.20
#: A single adjusted return larger than this is never treated as an ordinary
#: return; it is either a broken adjustment or an unexplained discontinuity.
DISCONTINUITY_ABS_MIN = 0.30
#: Distribution guard: flag a return more than this many standard deviations
#: from the prior mean (with at least MIN_SAMPLES prior returns).
DISCONTINUITY_SIGMA = 8.0
DISCONTINUITY_STAT_MIN = 0.10
RETURN_LOOKBACK = 60
MIN_SAMPLES = 30

#: A dividend changes the adjusted return relative to the raw return by the
#: ex-dividend amount.  Tiny differences are normal rounding; very large ones
#: are an unexplained adjustment change.
DIVIDEND_MIN_GAP = 0.0005  # 5 bps
DIVIDEND_MAX_GAP = 0.15
ADJUSTMENT_SUSPECT_GAP = 0.25  # 25% change the wrong way / large mismatch

# -- fill-reconciliation tolerances -----------------------------------------

DEFAULT_QUANTITY_TOLERANCE = Decimal("0.000001")
DEFAULT_PRICE_TOLERANCE_BPS = Decimal("5")
DEFAULT_CASH_TOLERANCE = Decimal("0.01")

SUSPECT_CODES = frozenset(
    {"discontinuity", "inconsistent_adjustment", "adjustment_mismatch"}
)
CORPORATE_ACTION_CODES = frozenset({"split", "dividend"})


@dataclass(frozen=True)
class PriceFinding:
    ticker: str
    day: date
    code: str
    severity: str
    detail: str
    raw_return: float
    adjusted_return: float
    implied_factor: Optional[float] = None


@dataclass(frozen=True)
class BrokerFill:
    """Normalised broker execution slice (read-only)."""

    broker: str
    order_id: str
    ticker: str
    side: str
    quantity: Decimal
    price: Optional[Decimal]
    client_order_id: str = ""
    fill_id: str = ""
    commission: Decimal = Decimal("0")
    filled_at: Optional[datetime] = None


@dataclass(frozen=True)
class ReconcileFinding:
    code: str
    severity: str
    message: str
    ticker: str = ""
    order_id: str = ""
    broker_quantity: Optional[Decimal] = None
    local_quantity: Optional[Decimal] = None
    broker_price: Optional[Decimal] = None
    local_price: Optional[Decimal] = None
    cash_local: Optional[Decimal] = None
    cash_broker: Optional[Decimal] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dec(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _float(value: Any) -> Optional[float]:
    dec = _dec(value)
    return float(dec) if dec is not None else None


def _bar_fields(bar: Any) -> Tuple[Optional[date], Optional[float], Optional[float]]:
    """Return ``(day, raw_close, adjusted_close)`` from a bar-like object."""

    if isinstance(bar, Mapping):
        day = bar.get("date") or bar.get("day")
        close = bar.get("close") or bar.get("raw_close")
        adjusted = bar.get("adjusted_close") or bar.get("adjusted")
    elif hasattr(bar, "close"):
        day = getattr(bar, "date", None)
        close = getattr(bar, "close", None)
        adjusted = getattr(bar, "adjusted_close", None)
    elif isinstance(bar, (tuple, list)):
        # Common synthetic shapes: (date, close, adjusted) or
        # (date, open, high, low, close, volume, adjusted).
        if len(bar) >= 7:
            day, close, adjusted = bar[0], bar[4], bar[6]
        elif len(bar) >= 3:
            day, close, adjusted = bar[0], bar[1], bar[2]
        else:
            return None, None, None
    else:
        return None, None, None

    raw = _float(close)
    adj = _float(adjusted)
    if not isinstance(day, date):
        return None, raw, adj
    return day, raw, adj


def _safe_return(current: float, previous: float) -> Optional[float]:
    if previous is None or current is None:
        return None
    if previous <= 0 or current <= 0:
        return None
    return current / previous - 1.0


def _pct(value: float) -> str:
    return f"{value * 100.0:+.2f}%"


# ---------------------------------------------------------------------------
# Price-history integrity
# ---------------------------------------------------------------------------


def analyze_price_series(
    ticker: str,
    bars: Iterable[Any],
    *,
    lookback: int = RETURN_LOOKBACK,
    sigma: float = DISCONTINUITY_SIGMA,
) -> Dict[str, Any]:
    """Detect splits, dividends and unexplained gaps in one ticker's history.

    ``bars`` may contain ``PriceData`` rows, mappings with ``date``/``close``/
    ``adjusted_close``, or tuples accepted by :func:`_bar_fields`.  Rows whose
    raw or adjusted close is missing/non-positive are ignored for pair-wise
    detection; the readiness checks in :mod:`trading.services.v10_history` are
    responsible for reporting those separately.
    """

    clean: List[Tuple[date, float, Optional[float]]] = []
    for bar in bars:
        day, raw, adjusted = _bar_fields(bar)
        if day is None:
            continue
        clean.append((day, raw, adjusted))
    clean.sort(key=lambda item: item[0])

    findings: List[PriceFinding] = []
    adjusted_returns: List[float] = []

    def add(code: str, day: date, raw_ret: float, adj_ret: float, detail: str,
            implied: Optional[float] = None) -> None:
        findings.append(
            PriceFinding(
                ticker=ticker,
                day=day,
                code=code,
                severity="info" if code in CORPORATE_ACTION_CODES else "error",
                detail=detail,
                raw_return=round(raw_ret, 8),
                adjusted_return=round(adj_ret, 8),
                implied_factor=round(implied, 8) if implied is not None else None,
            )
        )

    for index in range(1, len(clean)):
        prev_day, prev_raw, prev_adj = clean[index - 1]
        day, raw, adjusted = clean[index]
        raw_ret = _safe_return(raw, prev_raw)
        adj_ret = _safe_return(adjusted, prev_adj)
        if raw_ret is None or adj_ret is None:
            adjusted_returns.append(0.0)
            continue

        prior = adjusted_returns[-lookback:] if lookback > 0 else []
        stat_suspect = False
        if len(prior) >= MIN_SAMPLES:
            mean = statistics.fmean(prior)
            stdev = statistics.pstdev(prior)
            limit = max(DISCONTINUITY_STAT_MIN, sigma * stdev)
            stat_suspect = abs(adj_ret - mean) > limit

        raw_jump = abs(raw_ret) >= CORPORATE_ACTION_RAW_MOVE
        adjusted_jump = abs(adj_ret) >= DISCONTINUITY_ABS_MIN
        implied_factor = (1.0 + adj_ret) / (1.0 + raw_ret) if (1.0 + raw_ret) else None

        if raw_jump:
            if adjusted_jump:
                # A raw and adjusted series that jump by the same amount is
                # either an unadjusted split or an unexplained one-bar gap.
                # From daily closes alone the two are indistinguishable, so
                # fail closed rather than guess.
                same_jump = abs(raw_ret - adj_ret) <= max(
                    0.05, 0.10 * max(abs(raw_ret), abs(adj_ret))
                )
                if same_jump:
                    add(
                        "discontinuity",
                        day,
                        raw_ret,
                        adj_ret,
                        (
                            f"raw and adjusted close both jumped "
                            f"({_pct(raw_ret)} / {_pct(adj_ret)}) with no "
                            "continuous adjusted series; unexplained gap or "
                            "unadjusted split"
                        ),
                        implied_factor,
                    )
                else:
                    add(
                        "inconsistent_adjustment",
                        day,
                        raw_ret,
                        adj_ret,
                        (
                            f"raw close jumped {_pct(raw_ret)} but adjusted close "
                            f"jumped {_pct(adj_ret)}; the adjusted series is not "
                            "consistent with the corporate action"
                        ),
                        implied_factor,
                    )
            elif abs(adj_ret) > SPLIT_ADJUSTED_MAX_MOVE:
                add(
                    "inconsistent_adjustment",
                    day,
                    raw_ret,
                    adj_ret,
                    (
                        f"raw close jumped {_pct(raw_ret)} while adjusted close "
                        f"moved {_pct(adj_ret)}; the adjusted series is not "
                        "continuous through the corporate action"
                    ),
                    implied_factor,
                )
            elif stat_suspect:
                add(
                    "inconsistent_adjustment",
                    day,
                    raw_ret,
                    adj_ret,
                    (
                        f"raw close jumped {_pct(raw_ret)} while adjusted close "
                        f"moved {_pct(adj_ret)}, outside its recent distribution"
                    ),
                    implied_factor,
                )
            else:
                add(
                    "split",
                    day,
                    raw_ret,
                    adj_ret,
                    (
                        f"raw {_pct(raw_ret)} / adjusted {_pct(adj_ret)}: "
                        f"split-like corporate action (implied factor "
                        f"{implied_factor:.4f}); adjusted series is continuous"
                        if implied_factor
                        else f"raw {_pct(raw_ret)} / adjusted {_pct(adj_ret)}: "
                        "split-like corporate action; adjusted series is continuous"
                    ),
                    implied_factor,
                )
        else:
            if adjusted_jump or stat_suspect:
                detail = (
                    f"single-bar adjusted move {_pct(adj_ret)} is outside the "
                    "recent return distribution and has no matching raw split"
                )
                if stat_suspect and not adjusted_jump:
                    detail = (
                        f"single-bar adjusted move {_pct(adj_ret)} is more than "
                        f"{sigma:g} standard deviations from the prior {len(prior)} "
                        "returns and has no matching raw split"
                    )
                add("discontinuity", day, raw_ret, adj_ret, detail)
            else:
                gap = raw_ret - adj_ret
                if DIVIDEND_MIN_GAP <= gap <= DIVIDEND_MAX_GAP:
                    add(
                        "dividend",
                        day,
                        raw_ret,
                        adj_ret,
                        (
                            f"adjusted return is {gap * 100.0:.3f}% below the raw "
                            "return with no raw jump; consistent with an "
                            "ex-dividend adjustment (not a split)"
                        ),
                    )
                elif gap < 0 and abs(gap) >= ADJUSTMENT_SUSPECT_GAP:
                    add(
                        "adjustment_mismatch",
                        day,
                        raw_ret,
                        adj_ret,
                        (
                            f"adjusted return is {abs(gap) * 100.0:.3f}% above the "
                            "raw return without a split; unexplained adjustment"
                        ),
                    )
                elif gap >= ADJUSTMENT_SUSPECT_GAP:
                    add(
                        "adjustment_mismatch",
                        day,
                        raw_ret,
                        adj_ret,
                        (
                            f"adjusted return is {gap * 100.0:.3f}% below the raw "
                            "return; larger than a plausible daily dividend"
                        ),
                    )

        adjusted_returns.append(adj_ret)

    suspect = any(finding.severity == "error" for finding in findings)
    suspect_reasons = [
        f"{finding.day.isoformat()} {finding.code}: {finding.detail}"
        for finding in findings
        if finding.severity == "error"
    ]
    corporate_actions = [
        asdict(finding)
        for finding in findings
        if finding.code in CORPORATE_ACTION_CODES
    ]
    return {
        "ticker": ticker,
        "bars": len(clean),
        "suspect": suspect,
        "ok": not suspect,
        "suspect_reasons": suspect_reasons,
        "findings": [asdict(finding) for finding in findings],
        "corporate_actions": corporate_actions,
    }


# Friendly aliases: callers can use the vocabulary that fits the context.
detect_corporate_actions = analyze_price_series
audit_price_series = analyze_price_series


def audit_price_history(
    ticker: str,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> Dict[str, Any]:
    """Read ``PriceData`` for ``ticker`` and analyse it without writing."""

    from trading.models import PriceData

    if end is None:
        from trading.services.market_calendar import expected_decision_session

        end = expected_decision_session()
    if start is None:
        from trading.services.v10_history import DIAGNOSTIC_LOOKBACK_DAYS

        start = end - timedelta(days=DIAGNOSTIC_LOOKBACK_DAYS)

    rows = (
        PriceData.objects.filter(
            stock__ticker=ticker,
            date__gte=start,
            date__lte=end,
        )
        .order_by("date")
        .values("date", "close", "adjusted_close")
    )
    return analyze_price_series(ticker, rows)


def audit_price_histories(
    tickers: Iterable[str] = ("QQQ", "TQQQ", "QLD", "BIL"),
    *,
    expected: Optional[date] = None,
    lookback_days: Optional[int] = None,
) -> Dict[str, Dict[str, Any]]:
    """Analyse every ticker in ``tickers`` with a single table read."""

    from trading.models import PriceData
    from trading.services.market_calendar import expected_decision_session

    ticker_list = list(dict.fromkeys(str(ticker).upper() for ticker in tickers))
    end = expected or expected_decision_session()
    if lookback_days is None:
        from trading.services.v10_history import DIAGNOSTIC_LOOKBACK_DAYS

        lookback_days = DIAGNOSTIC_LOOKBACK_DAYS
    start = end - timedelta(days=int(lookback_days))

    grouped: Dict[str, List[Dict[str, Any]]] = {ticker: [] for ticker in ticker_list}
    rows = (
        PriceData.objects.filter(
            stock__ticker__in=ticker_list,
            date__gte=start,
            date__lte=end,
        )
        .order_by("date")
        .values("stock__ticker", "date", "close", "adjusted_close")
    )
    for row in rows:
        grouped.setdefault(str(row["stock__ticker"]).upper(), []).append(row)

    return {
        ticker: analyze_price_series(ticker, bars)
        for ticker, bars in grouped.items()
    }


def suspect_tickers(report: Mapping[str, Mapping[str, Any]]) -> List[str]:
    return sorted(
        ticker for ticker, row in report.items() if bool(row.get("suspect"))
    )


# ---------------------------------------------------------------------------
# Broker-fill normalisation and reconciliation
# ---------------------------------------------------------------------------


def _mapping(value: Any) -> Dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            converted = to_dict()
            if isinstance(converted, Mapping):
                return dict(converted)
        except Exception:
            pass
    result: Dict[str, Any] = {}
    for name in dir(value):
        if name.startswith("_"):
            continue
        try:
            attr = getattr(value, name)
        except Exception:
            continue
        if not callable(attr):
            result[name] = attr
    return result


def _pick(data: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in data and data[name] is not None:
            return data[name]
    return None


def _extract_ticker(data: Any) -> str:
    if isinstance(data, str):
        text = data.strip()
        # A UUID is a universal-symbol id, never a ticker.
        if len(text) == 36 and text.count("-") == 4:
            return ""
        return text.upper()
    if not isinstance(data, (Mapping,)) and not hasattr(data, "get"):
        data = _mapping(data)
    for key in ("ticker", "raw_symbol", "symbol", "underlying_symbol"):
        value = _pick(data, key) if isinstance(data, Mapping) else None
        if value is None:
            continue
        if isinstance(value, str):
            ticker = _extract_ticker(value)
            if ticker:
                return ticker
        else:
            ticker = _extract_ticker(value)
            if ticker:
                return ticker
    return ""


def _normalise_side(value: Any) -> str:
    text = str(value or "").strip().upper()
    if "SELL" in text:
        return "SELL"
    if "BUY" in text:
        return "BUY"
    return text


def normalize_alpaca_fills(
    orders: Iterable[Any], *, broker: str = "alpaca"
) -> List[BrokerFill]:
    """Turn Alpaca order objects into execution-like fills (read-only)."""

    fills: List[BrokerFill] = []
    for order in orders or []:
        data = _mapping(order)
        quantity = _dec(
            _pick(data, "filled_qty", "filled_quantity", "qty", "quantity")
        )
        if quantity is None or quantity <= 0:
            continue
        price = _dec(_pick(data, "filled_avg_price", "avg_price", "price"))
        order_id = str(_pick(data, "id", "order_id", "brokerage_order_id") or "")
        side = _normalise_side(_pick(data, "side", "action"))
        ticker = _extract_ticker(_pick(data, "symbol", "ticker") or "")
        fills.append(
            BrokerFill(
                broker=broker,
                order_id=order_id,
                client_order_id=str(_pick(data, "client_order_id") or ""),
                fill_id=str(_pick(data, "fill_id", "execution_id", "id") or ""),
                ticker=ticker,
                side=side,
                quantity=quantity,
                price=price,
                commission=_dec(_pick(data, "commission", "fees")) or Decimal("0"),
                filled_at=_pick(data, "filled_at", "transaction_time", "time"),
            )
        )
    return fills


def normalize_snaptrade_fills(
    orders: Iterable[Any], *, broker: str = "snaptrade"
) -> List[BrokerFill]:
    """Turn SnapTrade order/execution records into execution-like fills."""

    fills: List[BrokerFill] = []
    for order in orders or []:
        data = _mapping(order)
        # V2 detail responses wrap the order as ``order_record``.
        if isinstance(data.get("order_record"), Mapping):
            data = dict(data["order_record"])
        legs = data.get("legs")
        if isinstance(legs, list) and legs and not (
            data.get("state") or data.get("status")
        ):
            data = {**data, **_mapping(legs[0])}

        status = str(_pick(data, "state", "status") or "").strip().upper()
        if status and status not in (
            "EXECUTED",
            "FILLED",
            "COMPLETE",
            "SETTLED",
            "PARTIALLY_FILLED",
            "PARTIAL_FILL",
        ):
            continue
        quantity = _dec(
            _pick(
                data,
                "filled_quantity",
                "filled_units",
                "filled_qty",
                "units",
                "total_quantity",
            )
        )
        if quantity is None or quantity <= 0:
            continue
        price = _dec(
            _pick(
                data,
                "execution_price",
                "filled_avg_price",
                "avg_price",
                "average_price",
                "price",
            )
        )
        order_id = str(
            _pick(data, "brokerage_order_id", "order_id", "id") or ""
        )
        ticker = _extract_ticker(
            _pick(data, "symbol", "universal_symbol", "ticker") or ""
        )
        fills.append(
            BrokerFill(
                broker=broker,
                order_id=order_id,
                client_order_id=str(_pick(data, "client_order_id") or ""),
                fill_id=str(_pick(data, "fill_id", "execution_id", "id") or ""),
                ticker=ticker,
                side=_normalise_side(_pick(data, "action", "side", "type")),
                quantity=quantity,
                price=price,
                commission=_dec(_pick(data, "commission", "fees")) or Decimal("0"),
                filled_at=_pick(
                    data,
                    "filled_at",
                    "execution_time",
                    "time_placed",
                    "created_at",
                ),
            )
        )
    return fills


def fetch_alpaca_fills(
    client: Any = None,
    *,
    since: Optional[date] = None,
    limit: int = 500,
) -> List[BrokerFill]:
    """Fetch closed Alpaca orders and normalise filled ones. No writes."""

    if client is None:
        from trading.services.alpaca_client import get_alpaca_client

        client = get_alpaca_client()
    orders = client.list_orders(status="closed", limit=limit) or []
    fills = normalize_alpaca_fills(orders)
    if since is not None:
        fills = [
            fill
            for fill in fills
            if not isinstance(fill.filled_at, (date, datetime))
            or _as_date(fill.filled_at) >= since
        ]
    return fills


def fetch_snaptrade_fills(
    portfolio: Any,
    *,
    executor: Any = None,
    days: int = 7,
) -> List[BrokerFill]:
    """Fetch SnapTrade account orders and normalise filled ones. No writes."""

    if portfolio is None:
        raise ValueError("portfolio is required for SnapTrade fill reconciliation")
    if not (
        getattr(portfolio, "snaptrade_user_id", "")
        and getattr(portfolio, "snaptrade_account_id", "")
    ):
        return []
    if executor is None:
        from trading.services.snaptrade_client import get_trading_executor

        executor = get_trading_executor()
    user_secret = getattr(portfolio, "snaptrade_user_secret", None)
    response = executor.snaptrade.account_information.get_user_account_orders_v2(
        user_id=portfolio.snaptrade_user_id,
        user_secret=user_secret,
        account_id=portfolio.snaptrade_account_id,
        days=days,
    )
    body = getattr(response, "body", response)
    if isinstance(body, Mapping):
        orders = (
            body.get("orders")
            or body.get("results")
            or body.get("data")
            or []
        )
    elif isinstance(body, list):
        orders = body
    else:
        orders = []
    return normalize_snaptrade_fills(orders)


def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
        except ValueError:
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                return None
    return None


def _weighted_average(quantity: Decimal, notional: Decimal) -> Optional[Decimal]:
    if quantity <= 0 or notional <= 0:
        return None
    return (notional / quantity).quantize(Decimal("0.000001"))


def _price_gap_bps(broker_price: Decimal, local_price: Decimal) -> Decimal:
    if local_price <= 0:
        return Decimal("0")
    return (abs(broker_price - local_price) / local_price * Decimal("10000")).quantize(
        Decimal("0.0001")
    )


def reconcile_fills(
    portfolio: Any,
    broker_fills: Iterable[Any],
    *,
    broker: str = "",
    broker_cash: Any = None,
    price_tolerance_bps: Decimal = DEFAULT_PRICE_TOLERANCE_BPS,
    quantity_tolerance: Decimal = DEFAULT_QUANTITY_TOLERANCE,
    cash_tolerance: Decimal = DEFAULT_CASH_TOLERANCE,
    check_local_only: bool = True,
    since: Optional[date] = None,
) -> Dict[str, Any]:
    """Compare broker fills with local Trade/TradeFill rows and cash.

    The function is intentionally side-effect free.  A broker fill with no
    local row is reported as ``missing_local_fill``; it is never created.
    """

    from portfolio.models import Trade

    if portfolio is None:
        raise ValueError("portfolio is required for fill reconciliation")

    fills: List[BrokerFill] = []
    raw_fills: Any = broker_fills or []
    if isinstance(raw_fills, Mapping):
        raw_fills = (
            raw_fills.get("orders")
            or raw_fills.get("fills")
            or raw_fills.get("results")
            or raw_fills.get("data")
            or []
        )
    for fill in raw_fills:
        if isinstance(fill, BrokerFill):
            fills.append(fill)
        elif isinstance(fill, Mapping):
            data = dict(fill)
            if any(
                key in data
                for key in ("filled_qty", "filled_avg_price", "client_order_id")
            ) and "filled_units" not in data:
                fills.extend(normalize_alpaca_fills([data], broker=broker or "alpaca"))
                continue
            if any(
                key in data
                for key in (
                    "filled_units",
                    "brokerage_order_id",
                    "order_record",
                    "legs",
                    "state",
                )
            ):
                fills.extend(
                    normalize_snaptrade_fills([data], broker=broker or "snaptrade")
                )
                continue
            fills.append(
                BrokerFill(
                    broker=str(data.get("broker") or broker or ""),
                    order_id=str(
                        data.get("order_id") or data.get("brokerage_order_id") or ""
                    ),
                    client_order_id=str(data.get("client_order_id") or ""),
                    fill_id=str(data.get("fill_id") or ""),
                    ticker=str(data.get("ticker") or data.get("symbol") or "").upper(),
                    side=_normalise_side(data.get("side") or data.get("action")),
                    quantity=_dec(data.get("quantity")) or Decimal("0"),
                    price=_dec(data.get("price")),
                    commission=_dec(data.get("commission")) or Decimal("0"),
                    filled_at=data.get("filled_at"),
                )
            )
        else:
            # Object from a broker SDK.  Try the Alpaca-shaped fields first,
            # then the SnapTrade-shaped ones.
            data = _mapping(fill)
            if any(key in data for key in ("filled_qty", "filled_avg_price")):
                fills.extend(normalize_alpaca_fills([data], broker=broker or "alpaca"))
            elif any(
                key in data
                for key in ("filled_units", "brokerage_order_id", "order_record", "legs")
            ):
                fills.extend(
                    normalize_snaptrade_fills([data], broker=broker or "snaptrade")
                )
            else:
                fills.extend(normalize_alpaca_fills([data], broker=broker or "alpaca"))

    if since is not None:
        fills = [
            fill
            for fill in fills
            if fill.filled_at is None or (_as_date(fill.filled_at) or since) >= since
        ]

    # Group execution slices under their broker order.  Alpaca usually returns
    # one aggregate order; SnapTrade can expose several legs/fills.
    grouped: Dict[str, Dict[str, Any]] = {}
    for fill in fills:
        key = fill.order_id or fill.client_order_id or fill.fill_id
        if not key:
            key = f"anonymous:{fill.ticker}:{fill.side}:{fill.quantity}:{fill.price}"
        bucket = grouped.setdefault(
            key,
            {
                "key": key,
                "order_ids": set(),
                "client_ids": set(),
                "fill_ids": set(),
                "tickers": set(),
                "sides": set(),
                "quantity": Decimal("0"),
                "notional": Decimal("0"),
                "priced_quantity": Decimal("0"),
                "commission": Decimal("0"),
            },
        )
        bucket["order_ids"].add(fill.order_id)
        if fill.client_order_id:
            bucket["client_ids"].add(fill.client_order_id)
        if fill.fill_id:
            bucket["fill_ids"].add(fill.fill_id)
        if fill.ticker:
            bucket["tickers"].add(fill.ticker)
        if fill.side:
            bucket["sides"].add(fill.side)
        bucket["quantity"] += fill.quantity
        if fill.price is not None:
            bucket["notional"] += fill.quantity * fill.price
            bucket["priced_quantity"] += fill.quantity
        bucket["commission"] += fill.commission or Decimal("0")

    local_qs = Trade.objects.filter(portfolio=portfolio).prefetch_related("fills")
    if since is not None:
        local_qs = local_qs.filter(created_at__date__gte=since)
    local_trades = list(local_qs)

    local_by_id: Dict[str, Any] = {}
    for trade in local_trades:
        for candidate in (
            getattr(trade, "external_order_id", ""),
            getattr(trade, "snaptrade_order_id", ""),
        ):
            if candidate:
                local_by_id[str(candidate)] = trade
        for fill in getattr(trade, "fills").all():
            if getattr(fill, "external_fill_id", ""):
                local_by_id[str(fill.external_fill_id)] = trade

    findings: List[ReconcileFinding] = []
    matched_trade_ids: set = set()

    for key, bucket in grouped.items():
        candidates = set(bucket["order_ids"]) | set(bucket["client_ids"]) | set(
            bucket["fill_ids"]
        )
        trade = next(
            (local_by_id[candidate] for candidate in candidates if candidate in local_by_id),
            None,
        )
        broker_qty = bucket["quantity"]
        broker_price = _weighted_average(
            bucket["priced_quantity"], bucket["notional"]
        )
        ticker = ",".join(sorted(bucket["tickers"]))
        side = ",".join(sorted(bucket["sides"]))
        order_id = ",".join(sorted(str(item) for item in bucket["order_ids"] if item)) or key

        if trade is None:
            findings.append(
                ReconcileFinding(
                    code="missing_local_fill",
                    severity="error",
                    message=(
                        f"broker fill {order_id or key} for {ticker or '?'} "
                        f"{side or '?'} {broker_qty} @ {broker_price or 'n/a'} has "
                        "no matching local Trade or TradeFill; no Trade was created"
                    ),
                    ticker=ticker,
                    order_id=order_id or key,
                    broker_quantity=broker_qty,
                    broker_price=broker_price,
                )
            )
            continue

        matched_trade_ids.add(trade.pk)
        local_qty = _dec(getattr(trade, "filled_quantity", None)) or Decimal("0")
        if local_qty <= 0:
            local_qty = _dec(getattr(trade, "quantity", None)) or Decimal("0")

        if abs(local_qty - broker_qty) > quantity_tolerance:
            findings.append(
                ReconcileFinding(
                    code="quantity_mismatch",
                    severity="error",
                    message=(
                        f"local Trade #{trade.pk} {ticker} quantity {local_qty} does "
                        f"not match broker fill quantity {broker_qty}"
                    ),
                    ticker=ticker,
                    order_id=order_id,
                    broker_quantity=broker_qty,
                    local_quantity=local_qty,
                )
            )

        local_fills = list(getattr(trade, "fills").all())
        fill_qty = sum(
            (_dec(getattr(fill, "fill_quantity", 0)) or Decimal("0"))
            for fill in local_fills
        )
        fill_notional = sum(
            (
                (_dec(getattr(fill, "fill_quantity", 0)) or Decimal("0"))
                * (_dec(getattr(fill, "fill_price", 0)) or Decimal("0"))
            )
            for fill in local_fills
        )
        fill_price = _weighted_average(fill_qty, fill_notional)

        if not local_fills and broker_qty > 0:
            findings.append(
                ReconcileFinding(
                    code="missing_local_fill_row",
                    severity="warning",
                    message=(
                        f"local Trade #{trade.pk} {ticker} has no TradeFill rows for "
                        f"the broker fill {order_id or key}"
                    ),
                    ticker=ticker,
                    order_id=order_id,
                    broker_quantity=broker_qty,
                    local_quantity=local_qty,
                )
            )
        elif local_fills and abs(fill_qty - local_qty) > quantity_tolerance:
            findings.append(
                ReconcileFinding(
                    code="fill_rows_quantity_mismatch",
                    severity="error",
                    message=(
                        f"local Trade #{trade.pk} {ticker} says {local_qty} shares "
                        f"but its TradeFill rows total {fill_qty}"
                    ),
                    ticker=ticker,
                    order_id=order_id,
                    broker_quantity=broker_qty,
                    local_quantity=local_qty,
                )
            )

        local_price_candidates: List[Tuple[str, Decimal]] = []
        trade_price = _dec(getattr(trade, "filled_price", None))
        if trade_price is not None:
            local_price_candidates.append(("Trade.filled_price", trade_price))
        if fill_price is not None and fill_price not in {
            value for _label, value in local_price_candidates
        }:
            local_price_candidates.append(("TradeFill average", fill_price))
        if not local_price_candidates:
            fallback_price = _dec(getattr(trade, "price", None))
            if fallback_price is not None:
                local_price_candidates.append(("Trade.price", fallback_price))

        if broker_price is not None:
            for label, local_price in local_price_candidates:
                gap_bps = _price_gap_bps(broker_price, local_price)
                if gap_bps <= price_tolerance_bps:
                    continue
                findings.append(
                    ReconcileFinding(
                        code="price_mismatch",
                        severity="error",
                        message=(
                            f"local Trade #{trade.pk} {ticker} {label} "
                            f"{local_price} differs from broker fill price "
                            f"{broker_price} ({gap_bps} bps > "
                            f"{price_tolerance_bps} bps)"
                        ),
                        ticker=ticker,
                        order_id=order_id,
                        broker_quantity=broker_qty,
                        local_quantity=local_qty,
                        broker_price=broker_price,
                        local_price=local_price,
                    )
                )

        if side and _normalise_side(getattr(trade, "trade_type", "")) != side:
            findings.append(
                ReconcileFinding(
                    code="side_mismatch",
                    severity="error",
                    message=(
                        f"local Trade #{trade.pk} side {trade.trade_type} does not "
                        f"match broker side {side}"
                    ),
                    ticker=ticker,
                    order_id=order_id,
                )
            )
        if ticker and getattr(trade, "stock", None) is not None:
            local_ticker = str(getattr(trade.stock, "ticker", "")).upper()
            if local_ticker and local_ticker not in bucket["tickers"]:
                findings.append(
                    ReconcileFinding(
                        code="ticker_mismatch",
                        severity="error",
                        message=(
                            f"local Trade #{trade.pk} ticker {local_ticker} does "
                            f"not match broker fill ticker {ticker}"
                        ),
                        ticker=ticker,
                        order_id=order_id,
                    )
                )

    if check_local_only and fills:
        for trade in local_trades:
            if trade.pk in matched_trade_ids:
                continue
            if getattr(trade, "filled_quantity", 0) and trade.filled_quantity <= 0:
                continue
            status = str(getattr(trade, "status", "")).upper()
            if status != "FILLED" and not (trade.filled_quantity or 0) > 0:
                continue
            broker_id = str(
                getattr(trade, "external_order_id", "")
                or getattr(trade, "snaptrade_order_id", "")
            )
            # Paper orders have locally generated ids and never appear at a
            # broker; they are not a reconciliation failure.
            if not broker_id or broker_id.startswith(("ORD-", "PAPER-")):
                continue
            findings.append(
                ReconcileFinding(
                    code="missing_broker_fill",
                    severity="warning",
                    message=(
                        f"local Trade #{trade.pk} ({trade.stock.ticker}) is filled "
                        f"but broker feed has no order {broker_id}"
                    ),
                    ticker=str(getattr(trade.stock, "ticker", "")),
                    order_id=broker_id,
                    local_quantity=_dec(getattr(trade, "filled_quantity", None)),
                    local_price=_dec(getattr(trade, "filled_price", None)),
                )
            )

    cash_report: Dict[str, Any] = {
        "local": _dec(getattr(portfolio, "current_cash", None)),
        "broker": _dec(broker_cash),
        "drift": None,
        "tolerance": cash_tolerance,
    }
    if broker_cash is not None:
        local_cash = cash_report["local"] or Decimal("0")
        broker_cash_dec = _dec(broker_cash) or Decimal("0")
        drift = (local_cash - broker_cash_dec).quantize(Decimal("0.01"))
        cash_report["drift"] = drift
        if abs(drift) > cash_tolerance:
            findings.append(
                ReconcileFinding(
                    code="cash_drift",
                    severity="error",
                    message=(
                        f"local cash {local_cash} differs from broker cash "
                        f"{broker_cash_dec} by {drift} (tolerance {cash_tolerance})"
                    ),
                    cash_local=local_cash,
                    cash_broker=broker_cash_dec,
                )
            )

    error_count = sum(1 for finding in findings if finding.severity == "error")
    warning_count = sum(1 for finding in findings if finding.severity == "warning")
    return {
        "portfolio": {
            "id": getattr(portfolio, "pk", None),
            "name": getattr(portfolio, "name", ""),
        },
        "broker": broker,
        "broker_fills": len(fills),
        "local_trades": len(local_trades),
        "ok": error_count == 0,
        "error_count": error_count,
        "warning_count": warning_count,
        "findings": [asdict(finding) for finding in findings],
        "cash": cash_report,
    }


# Friendly aliases used by callers/tests that describe the same operation.
reconcile_broker_fills = reconcile_fills
reconcile_portfolio_fills = reconcile_fills


def report_to_json(report: Mapping[str, Any]) -> str:
    """JSON-serialise a report containing Decimal/datetime values."""

    def _default(value: Any) -> Any:
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        return str(value)

    return json.dumps(report, indent=2, default=_default, sort_keys=True)


def build_integrity_report(
    *,
    tickers: Iterable[str] = ("QQQ", "TQQQ", "QLD", "BIL"),
    expected: Optional[date] = None,
    portfolio: Any = None,
    broker_fills: Optional[Iterable[Any]] = None,
    broker: str = "",
    broker_cash: Any = None,
) -> Dict[str, Any]:
    """One read-only payload for the management command / operator report."""

    histories = audit_price_histories(tickers, expected=expected)
    histories_json = {
        ticker: {
            **row,
            "findings": _json_safe(row.get("findings", [])),
        }
        for ticker, row in histories.items()
    }
    report: Dict[str, Any] = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "histories": histories_json,
        "suspect_histories": suspect_tickers(histories),
    }
    if portfolio is not None:
        report["fills"] = reconcile_fills(
            portfolio,
            broker_fills or [],
            broker=broker,
            broker_cash=broker_cash,
            check_local_only=bool(broker_fills),
        )
    return report


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


__all__ = [
    "ADJUSTMENT_SUSPECT_GAP",
    "BrokerFill",
    "CORPORATE_ACTION_CODES",
    "CORPORATE_ACTION_RAW_MOVE",
    "DEFAULT_CASH_TOLERANCE",
    "DEFAULT_PRICE_TOLERANCE_BPS",
    "DEFAULT_QUANTITY_TOLERANCE",
    "DISCONTINUITY_ABS_MIN",
    "DISCONTINUITY_SIGMA",
    "DISCONTINUITY_STAT_MIN",
    "DIVIDEND_MAX_GAP",
    "DIVIDEND_MIN_GAP",
    "MIN_SAMPLES",
    "PriceFinding",
    "RETURN_LOOKBACK",
    "ReconcileFinding",
    "SPLIT_ADJUSTED_MAX_MOVE",
    "SUSPECT_CODES",
    "analyze_price_series",
    "audit_price_history",
    "audit_price_histories",
    "build_integrity_report",
    "detect_corporate_actions",
    "fetch_alpaca_fills",
    "fetch_snaptrade_fills",
    "normalize_alpaca_fills",
    "normalize_snaptrade_fills",
    "reconcile_broker_fills",
    "reconcile_fills",
    "reconcile_portfolio_fills",
    "report_to_json",
    "suspect_tickers",
]
