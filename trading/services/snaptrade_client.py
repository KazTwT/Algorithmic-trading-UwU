from django.conf import settings
from snaptrade_client import SnapTrade, SnapTradeAuth
from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock
from typing import Any, Dict, List, Optional, Tuple, Union
from decimal import Decimal
from datetime import datetime, date, timedelta
from django.utils import timezone
from django.core.cache import cache
from django.db.models import Q
import logging
import math
import re
import uuid

logger = logging.getLogger(__name__)

from trading.services.process_lock import portfolio_sync_lock  # noqa: E402
from trading.services.broker_errors import BrokerOrderStatusError  # noqa: E402
from trading.services.redaction import redact_secrets  # noqa: E402


def _quantize_units(value: Any, default: Any = 0) -> Decimal:
    """Convert a broker unit count to exact Decimal shares (never round)."""
    try:
        return Decimal(str(value)).quantize(Decimal("0.000001"))
    except (ArithmeticError, TypeError, ValueError):
        return Decimal(str(default)).quantize(Decimal("0.000001"))

# Monkey-patch snaptrade_client.request_after_hook.compute_request_signature at module level
# so that Decimal objects (and datetime/date) in request bodies convert to int or float
# without raising "TypeError: Object of type Decimal is not JSON serializable".
try:
    import snaptrade_client.request_after_hook as _snaptrade_rah
    from snaptrade_client import schemas as _snaptrade_schemas

    def _convert_for_request_signature(val: Any) -> Any:
        if isinstance(val, Decimal):
            return int(val) if val % 1 == 0 else float(val)
        if isinstance(val, (datetime, date)):
            return val.isoformat()
        if isinstance(val, dict):
            return {k: _convert_for_request_signature(v) for k, v in val.items()}
        if isinstance(val, (list, tuple)):
            return [_convert_for_request_signature(v) for v in val]
        return val

    _orig_compute_request_signature = _snaptrade_rah.compute_request_signature

    def _patched_compute_request_signature(path: str, consumer_key: str, body: Any):
        if "?" in path:
            subpath, query = path.split("?", 1)
        else:
            subpath, query = path, ""

        clean_body = _convert_for_request_signature(body)
        sig_object = {
            "content": None if (clean_body is getattr(_snaptrade_schemas, "unset", None) or clean_body == {}) else clean_body,
            "path": subpath,
            "query": query,
        }

        def _json_fallback(o):
            if isinstance(o, Decimal):
                return int(o) if o % 1 == 0 else float(o)
            if isinstance(o, (datetime, date)):
                return o.isoformat()
            raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")

        sig_content = _snaptrade_rah.json.dumps(
            sig_object,
            separators=(",", ":"),
            sort_keys=True,
            default=_json_fallback,
        )
        sig_digest = _snaptrade_rah.hmac.new(
            consumer_key.encode(),
            sig_content.encode(),
            _snaptrade_rah.hashlib.sha256,
        ).digest()
        return _snaptrade_rah.b64encode(sig_digest).decode()

    _snaptrade_rah.compute_request_signature = _patched_compute_request_signature
except Exception as _patch_err:
    logger.warning("Failed to monkey-patch snaptrade_client.request_after_hook: %s", _patch_err)

def _user_orders_call(account_information):
    """Newest supported user-orders callable.

    ``get_user_account_orders_v2`` existed in the 12.x SDK line and was removed
    in 13.x, where ``get_user_account_orders`` is the supported name.  Selecting
    at runtime keeps the pinned 13.0.37 SDK and future bumps working.
    """

    return getattr(account_information, "get_user_account_orders", None) or getattr(
        account_information, "get_user_account_orders_v2", None
    )


_UUID_REGEX = re.compile(    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_UNIVERSAL_SYMBOL_CACHE: Dict[str, Tuple[str, str]] = {}
_UNIVERSAL_SYMBOL_BY_TICKER_CACHE: Dict[str, str] = {}


def _record_sync_attempt(portfolio, ok, error="", at=None):
    """Persist the last broker-sync attempt, including failed/early returns."""

    stamp = at or timezone.now()
    message = redact_secrets(error or "")[:500]
    try:
        Portfolio.objects.filter(pk=portfolio.pk).update(
            last_sync_attempt_at=stamp,
            last_sync_attempt_ok=ok,
            last_sync_attempt_error=message,
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("[Sync] Could not persist sync attempt: %s", exc)
    portfolio.last_sync_attempt_at = stamp
    portfolio.last_sync_attempt_ok = ok
    portfolio.last_sync_attempt_error = message


def _is_uuid(val: Any) -> bool:
    if not val or not isinstance(val, str):
        return False
    return bool(_UUID_REGEX.match(val.strip()))


def _format_api_exception(e: Exception) -> str:
    """Formats OpenAPI ApiException with HTTP status code, reason, and response body."""
    body = getattr(e, "body", None)
    status = getattr(e, "status", None)
    reason = getattr(e, "reason", None)
    if body is not None or status is not None:
        parts = []
        if status is not None:
            parts.append(f"({status})")
        if reason:
            parts.append(str(reason))
        if body is not None:
            parts.append(f"body: {body}")
        return " - ".join(parts)
    return str(e)


# SnapTrade rejects an order identifier with a 400 ("bad request"/symbol) or a
# 404 code 1011 ("Trading instrument for <T> not found") when the identifier
# does not resolve to an instrument the brokerage trades.  Both mean the other
# identifier form (brokerage symbol vs universal_symbol_id) is worth a retry.
_SYMBOL_RETRY_MARKERS = (
    "400",
    "404",
    "1011",
    "symbol",
    "bad request",
    "not found",
    "instrument",
)


def _is_symbol_resolution_error(err: Exception) -> bool:
    """True when a SnapTrade order error looks like the identifier was rejected."""
    text = str(err).lower()
    return any(marker in text for marker in _SYMBOL_RETRY_MARKERS)


def _extract_snaptrade_val(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    try:
        val = getattr(obj, key, None)
        if val is not None:
            return val
    except Exception:
        pass
    try:
        if hasattr(obj, "get"):
            val = obj.get(key, default)
            if val is not None:
                return val
    except Exception:
        pass
    try:
        val = obj[key]
        if val is not None:
            return val
    except Exception:
        pass
    return default


def _extract_snaptrade_float(obj, key=None, default=None):
    if obj is None:
        return default
    if hasattr(obj, "_mock_return_value") and not isinstance(obj, (dict, list)):
        return default
    val = _extract_snaptrade_val(obj, key) if key is not None else obj
    if val is None or hasattr(val, "_mock_return_value"):
        return default
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        try:
            clean_str = val.strip().replace("$", "").replace(",", "")
            return float(clean_str)
        except (ValueError, TypeError):
            return default
    # If val is a dict or OpenAPI model object with numeric field (e.g. SnapTradeHoldingsTotalValue has 'value')
    for subkey in (
        "value",
        "amount",
        "total",
        "equity",
        "val",
        "cash",
        "buying_power",
        "price",
        "raw_value",
        "balance",
        "market_value",
        "current_value",
    ):
        sub_val = _extract_snaptrade_val(val, subkey)
        if (
            sub_val is not None
            and not hasattr(sub_val, "_mock_return_value")
            and not isinstance(sub_val, (dict, list, tuple, set))
        ):
            try:
                if isinstance(sub_val, (int, float)):
                    return float(sub_val)
                if isinstance(sub_val, str):
                    clean_str = sub_val.strip().replace("$", "").replace(",", "")
                    return float(clean_str)
            except (ValueError, TypeError):
                continue
    return default


def _snaptrade_order_payload(body):
    """Normalise V2 order-detail responses into a flat dict.

    The V2 endpoint returns an order with a ``legs`` list; older callers
    expected a single ``order_record`` dict.  Keep the order-level fields and
    merge the first leg's execution fields so existing status/quantity parsing
    keeps working.
    """

    if hasattr(body, "to_dict"):
        try:
            body = body.to_dict()
        except Exception:
            pass
    if not isinstance(body, dict):
        return {}
    data = body.get("order_record") or body
    if hasattr(data, "to_dict"):
        try:
            data = data.to_dict()
        except Exception:
            pass
    if not isinstance(data, dict):
        return {}
    legs = data.get("legs")
    if not (data.get("state") or data.get("status")) and isinstance(legs, list) and legs:
        leg = legs[0]
        if hasattr(leg, "to_dict"):
            try:
                leg = leg.to_dict()
            except Exception:
                pass
        if isinstance(leg, dict):
            merged = dict(data)
            merged.update(leg)
            return merged
    return data


def _balance_entries(balance_data):
    """Normalise SnapTrade balance payloads into a list of dict-like entries.

    The API is inconsistent: it may return a bare list, a single dict, or a dict
    wrapping the list under ``balances``/``data``/``results``. Only reading the
    first element (or only the top-level dict) is what made buying power read
    ``None`` for accounts that actually do report it.
    """
    if balance_data is None:
        return []
    if isinstance(balance_data, (list, tuple)):
        return [e for e in balance_data if e is not None]
    wrapped = None
    for key in ("balances", "data", "results", "items"):
        candidate = _extract_snaptrade_val(balance_data, key)
        if isinstance(candidate, (list, tuple)):
            wrapped = candidate
            break
    if wrapped is not None:
        return [e for e in wrapped if e is not None]
    return [balance_data]


def _best_buying_power(entries, reference_equity=None):
    """Broker-reported *cash* buying power across entries.

    The book sizes from its own cash and equity, not broker margin.
    ``regt_buying_power`` and
    the generic ``buying_power`` field are the broker's margin figures (Alpaca
    reports about 2x equity for a margin account), so preferring them let the
    sync advertise twice the spendable cash and the risk gate size purchases
    the account could not settle.  Only settled/ cash fields are eligible.
    ``reference_equity`` still rejects absurd outliers such as a foreign
    currency quoted in cents.
    """
    candidates = []
    for entry in entries:
        for key in (
            "cash_buying_power",
            "non_marginable_buying_power",
            "cash",
        ):
            val = _extract_snaptrade_float(entry, key)
            if val is not None and val > 0:
                candidates.append(val)
    if not candidates:
        return None
    best = max(candidates)
    if reference_equity is not None and reference_equity > 0 and best > reference_equity:
        # Cash buying power can never exceed net equity in a cash-only account.
        plausible = [c for c in candidates if c <= reference_equity]
        best = max(plausible) if plausible else None
    return best


def _positions_market_value(positions_data):
    """Broker-confirmed market value of the returned positions.

    Some re-linked accounts (notably Alpaca Paper) return only ``cash`` in the
    balance payload, with no total/equity.  The cash figure plus the broker's
    own position values is still a confirmed book, not a local estimate.  A
    row whose value cannot be derived makes the whole calculation unknown.
    """

    total = Decimal("0")
    for pos_data in positions_data or []:
        if pos_data is None:
            continue
        units = (
            _extract_snaptrade_float(pos_data, "units")
            or _extract_snaptrade_float(pos_data, "total_quantity")
            or _extract_snaptrade_float(pos_data, "quantity")
            or _extract_snaptrade_float(pos_data, "shares")
            or 0.0
        )
        market = (
            _extract_snaptrade_float(pos_data, "market_value")
            or _extract_snaptrade_float(pos_data, "current_value")
            or _extract_snaptrade_float(pos_data, "value")
        )
        if market is None:
            price = _extract_snaptrade_float(pos_data, "price")
            if price is None:
                if not units:
                    continue
                return None
            market = price * units
        if not units and not market:
            continue
        value = Decimal(str(abs(market)))
        total += -value if units < 0 else value
    return total


# SnapTrade spells a completed order in several ways across API versions.
_FILLED_ORDER_STATUSES = frozenset(
    {"EXECUTED", "FILLED", "COMPLETE", "SETTLED"}
)


def _confirmed_filled_net_quantities(orders_data):
    """Net signed filled share quantity per ticker from confirmed broker orders.

    Positive means bought, negative means sold.  This lets the cash-only-book
    guard distinguish a genuine full exit (the broker confirms a SELL that
    covers the local slice) from a truncated positions response.  Without it a
    real sale stays a phantom local holding because the positions list is
    empty and the guard refuses to close anything.
    """

    net: Dict[str, Decimal] = {}
    for item in orders_data or []:
        try:
            status = str(
                _extract_snaptrade_val(item, "status", "")
            ).upper()
            if status not in _FILLED_ORDER_STATUSES:
                continue
            action = str(
                _extract_snaptrade_val(item, "action", "")
            ).upper()
            if "SELL" in action:
                sign = Decimal("-1")
            elif "BUY" in action:
                sign = Decimal("1")
            else:
                continue
            symbol, _ = _extract_ticker_and_name(item)
            if not symbol:
                continue
            qty = (
                _extract_snaptrade_float(item, "filled_quantity", 0)
                or _extract_snaptrade_float(item, "total_quantity", 0)
                or _extract_snaptrade_float(item, "units", 0)
                or 0
            )
            if qty <= 0:
                continue
            key = symbol.strip().upper()
            net[key] = net.get(key, Decimal("0.00")) + (
                Decimal(str(qty)) * sign
            )
        except Exception:
            continue
    return net


def _extract_ticker_and_name(pos_data):
    """
    Safely extract ticker symbol and company name from any SnapTrade position payload structure.
    Handles UniversalSymbol, PositionSymbol, Instrument, flat dict, nested dict,
    stringified JSON, or OpenAPI model objects without raising AttributeError or returning dict strings.
    Guarantees UUIDs are NEVER returned as ticker candidates and resolves universal symbols via cache or DB.
    """
    if pos_data is None:
        return "", ""

    symbol = None
    company_name = ""
    seen_uuids = []

    def _resolve_symbol_candidate(obj):
        nonlocal company_name
        if obj is None:
            return None
        if isinstance(obj, str):
            clean = obj.strip()
            if _is_uuid(clean):
                if clean not in seen_uuids:
                    seen_uuids.append(clean)
                return None
            # If string is stringified dict/object, extract raw_symbol, ticker, or symbol
            if clean.startswith("{") and ("raw_symbol" in clean or "ticker" in clean or "symbol" in clean):
                m = (
                    re.search(r"['\"]raw_symbol['\"]\s*:\s*['\"]([A-Za-z0-9.\-]+)['\"]", clean)
                    or re.search(r"['\"]ticker['\"]\s*:\s*['\"]([A-Za-z0-9.\-]+)['\"]", clean)
                    or re.search(r"['\"]symbol['\"]\s*:\s*['\"]([A-Za-z0-9.\-]+)['\"]", clean)
                )
                if m:
                    cand = m.group(1).strip()
                    if _is_uuid(cand):
                        if cand not in seen_uuids:
                            seen_uuids.append(cand)
                    else:
                        return cand
            elif clean and not clean.startswith("{") and not clean.startswith("<"):
                if not _is_uuid(clean):
                    return clean
                else:
                    if clean not in seen_uuids:
                        seen_uuids.append(clean)
            return None

        # Check for description or name for company metadata
        desc = _extract_snaptrade_val(obj, "description") or _extract_snaptrade_val(obj, "name")
        if desc and isinstance(desc, str) and not _is_uuid(desc) and not company_name:
            company_name = desc.strip()

        # Capture any universal symbol id or object id if UUID
        obj_id = _extract_snaptrade_val(obj, "id")
        if isinstance(obj_id, str) and _is_uuid(obj_id) and obj_id not in seen_uuids:
            seen_uuids.append(obj_id)

        # Prioritize checking universal_symbol, raw_symbol, ticker BEFORE symbol
        for k in ("universal_symbol", "raw_symbol", "ticker", "symbol", "underlying_symbol", "option_symbol"):
            val = _extract_snaptrade_val(obj, k)
            if isinstance(val, str):
                s_val = val.strip()
                if _is_uuid(s_val):
                    if s_val not in seen_uuids:
                        seen_uuids.append(s_val)
                elif s_val and not s_val.startswith("{") and not s_val.startswith("<"):
                    return s_val
            elif val is not None and not isinstance(val, (int, float, bool)):
                inner = _resolve_symbol_candidate(val)
                if inner and not _is_uuid(inner):
                    return inner
        return None

    # Check pos_data fields: prioritize universal_symbol, raw_symbol, ticker BEFORE symbol
    for field in ("universal_symbol", "raw_symbol", "ticker", "symbol", "instrument", "underlying_symbol", "option_symbol"):
        cand = _extract_snaptrade_val(pos_data, field)
        symbol = _resolve_symbol_candidate(cand)
        if symbol and not _is_uuid(symbol):
            break

    if not symbol:
        symbol = _resolve_symbol_candidate(pos_data)

    if not company_name:
        cand_name = _extract_snaptrade_val(pos_data, "description") or _extract_snaptrade_val(pos_data, "name") or ""
        if isinstance(cand_name, str) and not _is_uuid(cand_name):
            company_name = cand_name.strip()

    # Also capture universal_symbol_id, symbol_id, or id on pos_data if UUID
    for u_key in ("universal_symbol_id", "symbol_id", "id"):
        cand_id = _extract_snaptrade_val(pos_data, u_key)
        if isinstance(cand_id, str) and _is_uuid(cand_id) and cand_id not in seen_uuids:
            seen_uuids.append(cand_id)

    clean_sym = (symbol or "").strip().upper()
    clean_sym = clean_sym.strip("{}'\" :")
    if _is_uuid(clean_sym):
        clean_sym = ""

    # If valid ticker found, cache for all seen UUIDs
    if clean_sym:
        for u in seen_uuids:
            _UNIVERSAL_SYMBOL_CACHE[u.lower()] = (clean_sym, company_name)
            _UNIVERSAL_SYMBOL_CACHE[u] = (clean_sym, company_name)
    else:
        # If clean_sym is not resolved, resolve from cache or Stock database
        for u in seen_uuids:
            cached = _UNIVERSAL_SYMBOL_CACHE.get(u.lower()) or _UNIVERSAL_SYMBOL_CACHE.get(u)
            if cached and cached[0] and not _is_uuid(cached[0]):
                clean_sym = cached[0]
                if not company_name and cached[1]:
                    company_name = cached[1]
                break

        if not clean_sym and seen_uuids:
            # Attempt resolution via Stock database
            try:
                from trading.models import Stock
                for u in seen_uuids:
                    stk = Stock.objects.filter(ticker__iexact=u).first()
                    if stk:
                        if stk.name and not _is_uuid(stk.name):
                            name_clean = stk.name.strip()
                            if len(name_clean) <= 10 and name_clean.replace(".", "").isalnum():
                                clean_sym = name_clean.upper()
                            else:
                                if not company_name:
                                    company_name = name_clean
                                real_s = Stock.objects.filter(name__iexact=name_clean).exclude(ticker__contains="-").first()
                                if real_s and real_s.ticker and not _is_uuid(real_s.ticker):
                                    clean_sym = real_s.ticker.upper()
                    if clean_sym:
                        break
            except Exception:
                pass

        if not clean_sym and company_name:
            try:
                from trading.models import Stock
                stk = Stock.objects.filter(name__iexact=company_name).exclude(ticker__contains="-").first()
                if stk and stk.ticker and not _is_uuid(stk.ticker):
                    clean_sym = stk.ticker.upper()
                elif len(company_name) <= 10 and company_name.replace(".", "").isalnum() and not _is_uuid(company_name):
                    clean_sym = company_name.upper()
            except Exception:
                pass

        if clean_sym and not _is_uuid(clean_sym):
            for u in seen_uuids:
                _UNIVERSAL_SYMBOL_CACHE[u.lower()] = (clean_sym, company_name)
                _UNIVERSAL_SYMBOL_CACHE[u] = (clean_sym, company_name)

    if _is_uuid(clean_sym):
        clean_sym = ""

    return clean_sym, company_name.strip()


class TradingExecutor:
    @staticmethod
    def _merge_uuid_stock(bad_stock: Stock, real_ticker: str, real_name: str = ""):
        """
        Safely merges an existing Stock with a UUID ticker into the canonical Stock record,
        re-pointing all ForeignKeys (Trades, Positions, PriceData, MomentumScores, Signals).
        """
        if not bad_stock or not real_ticker or _is_uuid(real_ticker):
            return
        real_ticker = real_ticker.strip().upper()
        if bad_stock.ticker.strip().upper() == real_ticker:
            return

        from portfolio.models import Position, Trade
        from trading.models import PriceData, MomentumScore, TradingSignal

        target_stock, _ = Stock.objects.get_or_create(
            ticker=real_ticker,
            defaults={"name": real_name or bad_stock.name or real_ticker, "is_active": True},
        )
        if real_name and (not target_stock.name or target_stock.name == real_ticker):
            target_stock.name = real_name
            target_stock.save(update_fields=["name"])

        # Re-point Trades
        Trade.objects.filter(stock=bad_stock).update(stock=target_stock)

        # Re-point / Merge Positions
        for bad_pos in Position.objects.filter(stock=bad_stock):
            target_pos = Position.objects.filter(
                portfolio=bad_pos.portfolio, stock=target_stock
            ).first()
            if target_pos:
                if target_pos.quantity == 0 and bad_pos.quantity != 0:
                    target_pos.quantity = bad_pos.quantity
                    target_pos.average_cost = bad_pos.average_cost
                    target_pos.current_price = bad_pos.current_price
                    target_pos.current_value = bad_pos.current_value
                    target_pos.unrealized_pnl = bad_pos.unrealized_pnl
                    target_pos.unrealized_pnl_percent = bad_pos.unrealized_pnl_percent
                    target_pos.save()
                bad_pos.delete()
            else:
                bad_pos.stock = target_stock
                bad_pos.save(update_fields=["stock"])

        # Re-point Signals
        TradingSignal.objects.filter(stock=bad_stock).update(stock=target_stock)

        # PriceData deduplication & re-pointing
        for pd in PriceData.objects.filter(stock=bad_stock):
            if PriceData.objects.filter(stock=target_stock, date=pd.date).exists():
                pd.delete()
            else:
                pd.stock = target_stock
                pd.save(update_fields=["stock"])

        # MomentumScore deduplication & re-pointing.  The model field is
        # ``calculation_date`` (there is no ``date`` attribute); the old typo
        # raised AttributeError and rolled back the entire broker sync.
        for ms in MomentumScore.objects.filter(stock=bad_stock):
            if MomentumScore.objects.filter(
                stock=target_stock, calculation_date=ms.calculation_date
            ).exists():
                ms.delete()
            else:
                ms.stock = target_stock
                ms.save(update_fields=["stock"])

        # Delete orphan bad stock
        bad_stock.delete()
        logger.info(f"[SnapTrade] Successfully merged UUID stock '{bad_stock.ticker}' into '{real_ticker}'")

    @staticmethod
    def _cleanup_uuid_stocks():
        """Scans database for any Stock records with UUID tickers and merges them if the real ticker is known."""
        try:
            for uuid_stk in Stock.objects.filter(ticker__contains="-"):
                if len(uuid_stk.ticker) >= 32 and _is_uuid(uuid_stk.ticker):
                    real_sym = None
                    real_name = ""
                    cached = _UNIVERSAL_SYMBOL_CACHE.get(uuid_stk.ticker.lower()) or _UNIVERSAL_SYMBOL_CACHE.get(uuid_stk.ticker)
                    if cached and cached[0] and not _is_uuid(cached[0]):
                        real_sym = cached[0]
                        real_name = cached[1]
                    elif uuid_stk.name and not _is_uuid(uuid_stk.name):
                        cand_n = uuid_stk.name.strip()
                        if len(cand_n) <= 10 and cand_n.replace(".", "").isalnum():
                            real_sym = cand_n.upper()
                        else:
                            matching = Stock.objects.filter(name__iexact=cand_n).exclude(ticker__contains="-").first()
                            if matching and matching.ticker and not _is_uuid(matching.ticker):
                                real_sym = matching.ticker.upper()
                                real_name = cand_n
                    if real_sym and not _is_uuid(real_sym):
                        TradingExecutor._merge_uuid_stock(uuid_stk, real_sym, real_name)
        except Exception as e:
            logger.debug(f"[SnapTrade] Note during UUID stock cleanup: {e}")


    def __init__(self):
        consumer_key = getattr(settings, "SNAPTRADE_CLIENT_SECRET", "")
        client_id = getattr(settings, "SNAPTRADE_CLIENT_ID", "")
        if not consumer_key or not client_id:
            raise ValueError(
                "SnapTrade client is not configured. Set SNAPTRADE_CLIENT_SECRET and SNAPTRADE_CLIENT_ID."
            )
        self.snaptrade = SnapTrade(
            auth=SnapTradeAuth.commercial_api_key(
                consumer_key=consumer_key,
                client_id=client_id,
            )
        )

    def _check_configured(self):
        # Fails fast if the hardcoded credential default was removed and the app still
        # starts without the required SnapTrade Django settings.
        if not getattr(settings, "SNAPTRADE_CLIENT_SECRET", ""):
            raise ValueError("SNAPTRADE_CLIENT_SECRET is not configured.")
        if not getattr(settings, "SNAPTRADE_CLIENT_ID", ""):
            raise ValueError("SNAPTRADE_CLIENT_ID is not configured.")


    def get_universal_symbol_id(self, ticker: str) -> Optional[str]:
        """
        Resolves universal_symbol_id for a given ticker using self.snaptrade.reference_data.get_symbols_by_ticker(query=stock.ticker).
        Uses in-memory caching to avoid redundant API queries.
        """
        if not ticker or _is_uuid(ticker):
            return None
        tk = str(ticker).strip().upper()
        if tk in _UNIVERSAL_SYMBOL_BY_TICKER_CACHE:
            return _UNIVERSAL_SYMBOL_BY_TICKER_CACHE[tk]

        try:
            resp = self.snaptrade.reference_data.get_symbols_by_ticker(query=tk)
            body = getattr(resp, "body", resp)
            items = []
            if isinstance(body, list):
                items = body
            elif isinstance(body, dict):
                if "results" in body and isinstance(body["results"], list):
                    items = body["results"]
                elif "id" in body:
                    items = [body]
            elif hasattr(body, "__iter__") and not hasattr(body, "_mock_return_value"):
                items = list(body)

            matched_id = None
            for item in items:
                cand_id = _extract_snaptrade_val(item, "id")
                if not cand_id or hasattr(cand_id, "_mock_return_value"):
                    continue
                cand_sym = (
                    _extract_snaptrade_val(item, "raw_symbol")
                    or _extract_snaptrade_val(item, "symbol")
                    or _extract_snaptrade_val(item, "ticker")
                )
                if isinstance(cand_sym, str) and cand_sym.strip().upper() == tk:
                    matched_id = str(cand_id)
                    break
                if matched_id is None and isinstance(cand_id, (str, int)):
                    matched_id = str(cand_id)

            if matched_id:
                _UNIVERSAL_SYMBOL_BY_TICKER_CACHE[tk] = matched_id
                return matched_id
        except Exception as e:
            logger.warning(f"[SnapTrade] Could not resolve universal_symbol_id for {tk}: {e}")

        return None

    @portfolio_sync_lock
    def sync_portfolio_positions(
        self, portfolio: Portfolio, user_secret: str = None
    ) -> List[Position]:
        if not portfolio.snaptrade_user_id or not portfolio.snaptrade_account_id:
            raise ValueError("Portfolio must have SnapTrade user and account IDs")

        user_secret = user_secret or portfolio.snaptrade_user_secret
        if not user_secret:
            raise ValueError("SnapTrade user secret is required for API operations")

        _record_sync_attempt(portfolio, None)

        # Freshness marker for the execution host.  The caller must not size a
        # rotation against a portfolio that still holds last-seen local values
        # because the broker positions endpoint failed.
        portfolio._broker_sync_ok = False
        portfolio._broker_sync_at = timezone.now()
        portfolio._broker_sync_error = None

        try:
            positions_data = []
            api_positions_success = False
            cash_balance = None
            total_equity = None
            buying_power = None
            broker_is_paper = getattr(portfolio, "broker_is_paper", None)
            raw_orders_from_holdings = []

            # The combined holdings endpoint is deprecated (HTTP 410 for new
            # customers) and duplicated the balance/positions/orders calls
            # below, so it is intentionally not queried anymore.

            # Strategy 2: get_all_account_positions (always query and merge to capture all positions)
            try:
                positions_response = (
                    self.snaptrade.account_information.get_all_account_positions(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        account_id=portfolio.snaptrade_account_id,
                    )
                )
                body = positions_response.body if hasattr(positions_response, "body") else positions_response
                extra_pos = []
                if body is not None:
                    # The positions endpoint answered successfully. Even an
                    # empty list is a valid answer and must be allowed to close
                    # local rows; only an exception should preserve them.
                    api_positions_success = True
                if isinstance(body, dict):
                    extra_pos = (
                        body.get("results")
                        or body.get("positions")
                        or body.get("holdings")
                        or body.get("data")
                        or []
                    )
                    opt_pos = body.get("option_positions") or []
                    if isinstance(opt_pos, list) and opt_pos:
                        extra_pos = list(extra_pos) + list(opt_pos)
                    b_tot = (
                        _extract_snaptrade_float(body, "total_value")
                        or _extract_snaptrade_float(body, "total")
                        or _extract_snaptrade_float(body, "equity")
                    )
                    if b_tot is not None and b_tot > 0 and (total_equity is None or total_equity <= 0):
                        total_equity = b_tot
                elif isinstance(body, (list, tuple)):
                    extra_pos = list(body)
                elif hasattr(body, "results"):
                    extra_pos = list(body.results)
                elif hasattr(body, "positions"):
                    extra_pos = list(body.positions)
                elif hasattr(body, "__iter__"):
                    extra_pos = list(body)

                if extra_pos:
                    api_positions_success = True
                    # Merge by extracted ticker so no positions are dropped from either endpoint
                    seen_tickers = set()
                    merged = []
                    for p in extra_pos:
                        sym, _ = _extract_ticker_and_name(p)
                        if sym:
                            seen_tickers.add(sym)
                            merged.append(p)
                    for p in positions_data:
                        sym, _ = _extract_ticker_and_name(p)
                        if sym and sym not in seen_tickers:
                            seen_tickers.add(sym)
                            merged.append(p)
                    positions_data = merged if merged else list(extra_pos)
            except Exception as e:
                logger.warning(f"get_all_account_positions error (rate limit or network): {e}")
                if not api_positions_success and not positions_data:
                    portfolio._broker_sync_error = redact_secrets(f"positions endpoint failed: {e}")
                    _record_sync_attempt(
                        portfolio,
                        False,
                        portfolio._broker_sync_error,
                    )
                    return list(portfolio.positions.filter(quantity__gt=0).select_related("stock"))

            # Strategy 3: Fetch live balance details
            try:
                balance_response = (
                    self.snaptrade.account_information.get_user_account_balance(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        account_id=portfolio.snaptrade_account_id,
                    )
                )
                balance_data = balance_response.body if hasattr(balance_response, "body") else balance_response
                entries = _balance_entries(balance_data)
                for balance_item in entries:
                    if cash_balance is None:
                        c = _extract_snaptrade_float(balance_item, "cash")
                        if c is not None:
                            cash_balance = c
                    if not total_equity or total_equity <= 0:
                        tot = (
                            _extract_snaptrade_float(balance_item, "total")
                            or _extract_snaptrade_float(balance_item, "equity")
                            or _extract_snaptrade_float(balance_item, "total_value")
                            or _extract_snaptrade_float(balance_item, "portfolio_value")
                        )
                        if tot is not None and tot > 0:
                            total_equity = tot
                if entries:
                    bp = _best_buying_power(entries, reference_equity=total_equity)
                    if bp is not None:
                        buying_power = bp
            except Exception as bex:
                logger.warning(f"Could not fetch account cash balance: {bex}")

            # Primary/Fallback balance lookup via list_all_user_accounts to retrieve live account total equity & buying power
            if not total_equity or total_equity <= 0 or cash_balance is None or buying_power is None:
                try:
                    list_func = getattr(self.snaptrade.account_information, "list_all_user_accounts", None) or self.snaptrade.account_information.list_user_accounts
                    accts_resp = list_func(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                    )
                    accts = accts_resp.body if hasattr(accts_resp, "body") else accts_resp
                    if isinstance(accts, list):
                        for acc in accts:
                            acc_id = _extract_snaptrade_val(acc, "id", "")
                            acc_num = _extract_snaptrade_val(acc, "number", "")
                            acc_name = _extract_snaptrade_val(acc, "name", "")
                            is_target = (
                                not portfolio.snaptrade_account_id
                                or str(acc_id).strip() == str(portfolio.snaptrade_account_id).strip()
                                or str(acc_num).strip() == str(portfolio.snaptrade_account_id).strip()
                                or len(accts) == 1
                            )
                            if is_target:
                                is_paper = ("PA" in str(acc_num).upper() or "PAPER" in str(acc_name).upper() or "PAPER" in str(portfolio.name).upper())
                                if is_paper and not portfolio.description:
                                    portfolio.description = f"Alpaca Paper Trading Account ({acc_num or 'PA'})"
                                bal = _extract_snaptrade_val(acc, "balance", {})
                                tot = (
                                    _extract_snaptrade_float(bal, "total")
                                    or _extract_snaptrade_float(acc, "total_value")
                                    or _extract_snaptrade_float(bal, "equity")
                                    or _extract_snaptrade_float(bal, "total_value")
                                    or _extract_snaptrade_float(bal, "portfolio_value")
                                )
                                if tot is not None and tot > 0:
                                    total_equity = tot
                                if cash_balance is None:
                                    cash_balance = _extract_snaptrade_float(bal, "cash")
                                if buying_power is None:
                                    bp = _best_buying_power(
                                        [bal, acc], reference_equity=total_equity
                                    )
                                    if bp is not None:
                                        buying_power = bp
                                break
                except Exception as acc_ex:
                    logger.debug(f"Account list balance inspection note: {acc_ex}")

            # Strategy 4: get_account_details supplies the missing total equity
            # and the explicit paper/live flag the header needs.
            if (not total_equity or total_equity <= 0) or broker_is_paper is None:
                try:
                    detail_resp = self.snaptrade.account_information.get_account_details(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        account_id=portfolio.snaptrade_account_id,
                    )
                    det = detail_resp.body if hasattr(detail_resp, "body") else detail_resp
                    is_paper = _extract_snaptrade_val(det, "is_paper")
                    acc_num = str(_extract_snaptrade_val(det, "number") or "")
                    if is_paper is not None:
                        broker_is_paper = bool(is_paper) or acc_num.upper().startswith("PA")
                    elif acc_num:
                        broker_is_paper = acc_num.upper().startswith("PA")
                    bal = _extract_snaptrade_val(det, "balance", {})
                    tot = (
                        _extract_snaptrade_float(bal, "total")
                        or _extract_snaptrade_float(det, "total_value")
                        or _extract_snaptrade_float(bal, "equity")
                        or _extract_snaptrade_float(bal, "total_value")
                        or _extract_snaptrade_float(bal, "portfolio_value")
                    )
                    if tot is not None and tot > 0:
                        total_equity = tot
                    if cash_balance is None:
                        cash_balance = _extract_snaptrade_float(bal, "cash")
                    if buying_power is None:
                        bp = (
                            _extract_snaptrade_float(bal, "cash_buying_power")
                            or _extract_snaptrade_float(bal, "non_marginable_buying_power")
                            or _extract_snaptrade_float(bal, "cash")
                        )
                        if bp is not None:
                            buying_power = bp
                except Exception as det_ex:
                    logger.debug(f"Account detail balance inspection note: {det_ex}")

            # Re-linked Alpaca Paper accounts can report only ``cash`` in the
            # balance payload (no total/equity).  When the positions call was
            # successful, cash + the broker's own position values is still a
            # confirmed book.  This must never use local/stale values.
            equity_derived_from_positions = False
            if (
                api_positions_success
                and cash_balance is not None
                and (total_equity is None or total_equity <= 0)
            ):
                holdings = _positions_market_value(positions_data)
                if holdings is not None:
                    derived = Decimal(str(cash_balance)) + holdings
                    if derived > 0:
                        total_equity = float(derived)
                        equity_derived_from_positions = True
                        logger.info(
                            "[SnapTrade] Balance payload omitted total/equity for "
                            "portfolio %s; derived %.2f from confirmed cash + "
                            "%d position(s).",
                            portfolio.pk,
                            float(derived),
                            len(positions_data),
                        )

            synced_positions = []
            active_symbols = set()

            # Pre-fetch broker orders OUTSIDE the database transaction to eliminate SQLite lock contention
            orders_data = list(raw_orders_from_holdings)
            orders_confirmed = True
            orders_error = None
            try:
                if hasattr(self.snaptrade, "account_information"):
                    # Per-account orders; the SDK renamed the v2 method to
                    # ``get_user_account_orders`` in the 13.x line.
                    # ``days`` keeps the sync window bounded and includes open
                    # as well as executed orders.
                    orders_func = _user_orders_call(
                        self.snaptrade.account_information
                    )
                    if orders_func:
                        ord_resp = orders_func(
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=user_secret,
                            account_id=portfolio.snaptrade_account_id,
                            days=7,
                        )
                        o_body = ord_resp.body if hasattr(ord_resp, "body") else ord_resp
                        if isinstance(o_body, dict):
                            extra_orders = o_body.get("orders") or o_body.get("results") or o_body.get("data") or []
                            if isinstance(extra_orders, list) and not hasattr(extra_orders, "_mock_return_value"):
                                orders_data.extend(extra_orders)
                        elif isinstance(o_body, list) and not hasattr(o_body, "_mock_return_value"):
                            orders_data.extend(o_body)
            except Exception as o_err:
                orders_confirmed = False
                orders_error = redact_secrets(str(o_err))
                logger.warning(
                    "[SnapTrade] orders/fills endpoint failed; sync will be "
                    "reported as PARTIAL: %s",
                    o_err,
                )

            # A sync is only complete when the book, the cash/equity balance,
            # and the trade history were all confirmed.  Marking an orders
            # outage as "OK" told operators the trade ledger was current when
            # it could be stale.
            positions_confirmed = bool(api_positions_success)
            balance_confirmed = (
                cash_balance is not None
                and total_equity is not None
                and total_equity > 0
            )
            sync_complete = (
                positions_confirmed and balance_confirmed and orders_confirmed
            )
            if not positions_confirmed:
                sync_error = "positions endpoint did not confirm the book"
            elif not balance_confirmed:
                sync_error = "balance endpoint did not confirm cash/equity"
            elif not orders_confirmed:
                sync_error = (
                    "orders/fills endpoint did not confirm trade history"
                    + (f": {orders_error}" if orders_error else "")
                )
            else:
                sync_error = None
            portfolio._broker_sync_ok = sync_complete
            portfolio._broker_sync_error = redact_secrets(sync_error) if sync_error else sync_error

            from trading.services.db_concurrency import atomic_transaction

            with atomic_transaction():
                port = Portfolio.objects.select_for_update().get(pk=portfolio.pk)
                previous_synced_at = port.last_synced_at
                self._cleanup_uuid_stocks()

                for pos_data in positions_data:
                    symbol, company_name = _extract_ticker_and_name(pos_data)
                    if not symbol:
                        continue

                    # If any existing Stock in database has a UUID associated with this position, merge it
                    for u_key in ("symbol", "universal_symbol_id", "symbol_id", "id"):
                        u_val = _extract_snaptrade_val(pos_data, u_key)
                        if isinstance(u_val, str) and _is_uuid(u_val):
                            bad_stk = Stock.objects.filter(ticker__iexact=u_val.strip()).first()
                            if bad_stk:
                                self._merge_uuid_stock(bad_stk, symbol, company_name)

                    raw_units = (
                        _extract_snaptrade_float(pos_data, "units")
                        or _extract_snaptrade_float(pos_data, "total_quantity")
                        or _extract_snaptrade_float(pos_data, "quantity")
                        or _extract_snaptrade_float(pos_data, "shares")
                        or 0.0
                    )
                    frac_units = _extract_snaptrade_float(pos_data, "fractional_units", 0.0) or 0.0
                    if frac_units:
                        if abs(raw_units) < abs(frac_units) or (raw_units == int(raw_units) and 0.0 < abs(frac_units) < 1.0):
                            raw_units = raw_units + frac_units if raw_units >= 0 else raw_units - frac_units
                        elif raw_units == 0.0:
                            raw_units = frac_units

                    current_price = _extract_snaptrade_float(pos_data, "price", 0.0) or 0.0
                    market_val_broker = (
                        _extract_snaptrade_float(pos_data, "market_value")
                        or _extract_snaptrade_float(pos_data, "current_value")
                        or _extract_snaptrade_float(pos_data, "value")
                    )

                    if raw_units == 0 and (not market_val_broker or market_val_broker == 0):
                        continue

                    active_symbols.add(symbol)

                    stock, _ = Stock.objects.get_or_create(
                        ticker=symbol, defaults={"name": company_name or symbol, "is_active": True}
                    )
                    if company_name and (not stock.name or stock.name == symbol):
                        stock.name = company_name
                        stock.save(update_fields=["name"])

                    # Preserve fractional units exactly.  Rounding 0.4 to 1
                    # (or skipping the row) erased or doubled real holdings.
                    if raw_units:
                        qty = Decimal(str(raw_units)).quantize(
                            Decimal("0.000001")
                        )
                    else:
                        qty = Decimal("1.000000")

                    # Extract per-share average cost cleanly
                    avg_purchase_p = _extract_snaptrade_float(pos_data, "average_purchase_price")
                    cost_basis_val = _extract_snaptrade_float(pos_data, "cost_basis")
                    if avg_purchase_p is not None and avg_purchase_p > 0:
                        raw_cost = avg_purchase_p
                    elif cost_basis_val is not None and cost_basis_val > 0:
                        abs_units = abs(raw_units) if raw_units else 1.0
                        if abs_units > 1.0 and (cost_basis_val > (current_price * 1.5 * abs_units) or abs((cost_basis_val / abs_units) - current_price) < abs(cost_basis_val - current_price)):
                            raw_cost = cost_basis_val / abs_units
                        else:
                            raw_cost = cost_basis_val
                    else:
                        raw_cost = current_price

                    avg_cost_val = Decimal(str(round(abs(raw_cost), 4))) if raw_cost != 0 else Decimal(str(round(current_price, 4)))
                    curr_price_val = Decimal(str(round(current_price, 4))) if current_price > 0 else avg_cost_val

                    position, created = Position.objects.select_for_update().update_or_create(
                        portfolio=port,
                        stock=stock,
                        defaults={
                            "quantity": qty,
                            "average_cost": avg_cost_val,
                            "current_price": curr_price_val,
                        },
                    )

                    # If broker provides exact position market value, use it directly to eliminate rounding discrepancies (Flaw 16)
                    if qty < 0:
                        # Short position: market value is negative liability obligation on balance sheet
                        liability = Decimal(str(round(abs(market_val_broker), 2))) if (market_val_broker is not None and market_val_broker != 0) else (Decimal(str(abs(qty))) * curr_price_val)
                        cost_b = Decimal(str(abs(qty))) * avg_cost_val
                        position.current_value = -abs(liability)
                        # Short PnL: Gain when market price drops below short cost basis: (CB - P) * |Q|
                        position.unrealized_pnl = Decimal(str(round(float(cost_b - liability), 2)))
                        if cost_b > Decimal("0"):
                            raw_pct = (position.unrealized_pnl / cost_b) * Decimal("100")
                            position.unrealized_pnl_percent = Decimal(str(round(max(min(float(raw_pct), 9999.9999), -9999.9999), 4)))
                        else:
                            position.unrealized_pnl_percent = Decimal("0.0000")
                    elif market_val_broker is not None and market_val_broker > 0:
                        position.current_value = Decimal(str(round(market_val_broker, 2)))
                        cost_b = Decimal(str(abs(qty))) * avg_cost_val
                        position.unrealized_pnl = Decimal(str(round(float(position.current_value - cost_b), 2)))
                        if cost_b > Decimal("0"):
                            raw_pct = (position.unrealized_pnl / cost_b) * Decimal("100")
                            position.unrealized_pnl_percent = Decimal(str(round(max(min(float(raw_pct), 9999.9999), -9999.9999), 4)))
                        else:
                            position.unrealized_pnl_percent = Decimal("0.0000")
                    else:
                        position.update_current_value(curr_price_val)

                    position.save()
                    synced_positions.append(position)

                    # Auto-generate baseline Trade record for orphan broker
                    # positions (pre-connection trades).  Trade quantities are
                    # whole shares, so skip a fractional holding here; the
                    # Position row still carries the exact units.
                    if qty != 0 and qty == qty.to_integral_value():
                        has_existing_trade = Trade.objects.filter(
                            portfolio=port,
                            stock=stock,
                            status="FILLED"
                        ).exists()
                        if not has_existing_trade:
                            trade_qty = int(abs(qty))
                            exec_p = avg_cost_val if avg_cost_val > Decimal("0") else curr_price_val
                            Trade.objects.create(
                                portfolio=port,
                                stock=stock,
                                trade_type="BUY" if qty > 0 else "SELL",
                                order_type="MARKET",
                                quantity=trade_qty,
                                price=exec_p,
                                filled_quantity=trade_qty,
                                filled_price=exec_p,
                                order_value=(Decimal(str(trade_qty)) * exec_p).quantize(Decimal("0.01")),
                                status="FILLED",
                                external_order_id=f"BROKER-IMPORT-{symbol}-{port.id}",
                                error_message="Historical broker position imported from Alpaca",
                                is_settled=True,
                                filled_at=timezone.now(),
                            )
                            logger.info(f"Auto-created baseline Trade for pre-connection position {symbol} ({trade_qty} shares)")

                    logger.info(
                        f"{'Created' if created else 'Updated'} position: {symbol} - {qty} shares @ ${avg_cost_val}"
                    )

                # A successful positions call can still return a truncated
                # list.  If the account's holdings value cannot be explained
                # by the returned positions, preserve local rows and mark the
                # sync partial instead of zeroing the book.
                synced_value = sum(
                    (abs(p.current_value) for p in synced_positions),
                    Decimal("0.00"),
                )
                # Only a confirmed balance can tell an empty book from a
                # truncated positions response.  When cash/equity failed we
                # must not close local rows: an empty list would otherwise
                # erase a real position book on a partial sync.
                book_confirmed = balance_confirmed
                if (
                    cash_balance is not None
                    and total_equity is not None
                    and total_equity > 0
                ):
                    expected_holdings = Decimal(str(total_equity)) - Decimal(
                        str(cash_balance)
                    )
                    tolerance = max(
                        Decimal("1.00"),
                        abs(Decimal(str(total_equity))) * Decimal("0.01"),
                    )
                    # An empty list with real holdings is certainly truncated;
                    # a non-empty list that explains less than half the
                    # account's holdings is likewise untrustworthy.
                    if expected_holdings > tolerance and (
                        not synced_positions
                        or synced_value < expected_holdings * Decimal("0.5")
                    ):
                        book_confirmed = False
                        sync_complete = False
                        sync_error = (
                            "positions list is incomplete relative to account equity"
                        )

                if equity_derived_from_positions:
                    # The broker omitted total/equity, so the derived total is
                    # self-consistent with whatever (possibly truncated)
                    # positions list came back.  A local holding absent from
                    # that list cannot be proven sold *by the list alone*.
                    # Corroborate it against the confirmed filled orders
                    # already fetched above: a net SELL covering the slice (or
                    # a net BUY covering a short) is proof the broker closed
                    # it, so the row must be zeroed even though the positions
                    # list is untrustworthy.  Uncorroborated rows stay put and
                    # keep the sync PARTIAL as true truncation.
                    confirmed_net = _confirmed_filled_net_quantities(orders_data)
                    local_only = list(
                        port.positions.select_for_update()
                        .exclude(stock__ticker__in=active_symbols)
                        .exclude(quantity=0)
                    )
                    unexplained = []
                    for old_pos in local_only:
                        ticker = (old_pos.stock.ticker or "").strip().upper()
                        net = confirmed_net.get(ticker, Decimal("0.00"))
                        if old_pos.quantity > 0:
                            corroborated = net <= -abs(old_pos.quantity)
                        else:
                            corroborated = net >= abs(old_pos.quantity)
                        if corroborated:
                            # Broker cash/equity already includes the
                            # proceeds; only the local share row is stale.
                            old_pos.quantity = Decimal("0")
                            old_pos.current_value = Decimal("0.00")
                            old_pos.unrealized_pnl = Decimal("0.00")
                            old_pos.unrealized_pnl_percent = Decimal("0.00")
                            old_pos.save(
                                update_fields=[
                                    "quantity",
                                    "current_value",
                                    "unrealized_pnl",
                                    "unrealized_pnl_percent",
                                ]
                            )
                        else:
                            unexplained.append(old_pos)
                    if unexplained:
                        book_confirmed = False
                        sync_complete = False
                        sync_error = (
                            "positions list is incomplete relative to the "
                            "cash-only balance"
                        )

                # Close out any local positions that were completely sold/covered in SnapTrade
                if api_positions_success and book_confirmed:
                    for old_pos in port.positions.select_for_update().exclude(stock__ticker__in=active_symbols):
                        if old_pos.quantity != 0:
                            old_pos.quantity = 0
                            old_pos.current_value = Decimal("0.00")
                            old_pos.unrealized_pnl = Decimal("0.00")
                            old_pos.unrealized_pnl_percent = Decimal("0.00")
                            old_pos.save(update_fields=["quantity", "current_value", "unrealized_pnl", "unrealized_pnl_percent"])

                if cash_balance is not None:
                    port.current_cash = Decimal(str(round(cash_balance, 2)))
                    # Cash-only policy: overwrite any previously stored margin
                    # figure on every sync.  Keeping an old Reg T balance when a
                    # later sync omits cash_buying_power advertised borrowed
                    # capacity the account did not have.
                    port.broker_buying_power = max(
                        Decimal("0.00"), port.current_cash
                    )
                elif buying_power is not None and buying_power > 0:
                    port.broker_buying_power = Decimal(str(round(buying_power, 2)))
                if total_equity is not None and total_equity > 0:
                    port.broker_total_equity = Decimal(str(round(total_equity, 2)))
                else:
                    # Never manufacture net equity from a stale local cash
                    # balance: a failed balance endpoint must leave the last
                    # confirmed value in place, not invent a new one.
                    logger.warning(
                        f"[SnapTrade] Broker equity unconfirmed for portfolio "
                        f"{port.pk}; leaving broker_total_equity unchanged."
                    )

                if portfolio.description and portfolio.description != port.description:
                    port.description = portfolio.description
                if portfolio.name and portfolio.name != port.name:
                    port.name = portfolio.name

                if sync_complete:
                    port.last_synced_at = timezone.now()
                    port.sync_status = "OK"
                    port.broker_sync_error = ""
                else:
                    # Keep the last fully confirmed timestamp so the UI cannot
                    # present a partial sync as fresh.  Persist the reason so a
                    # restart still explains the PARTIAL status.
                    port.sync_status = "PARTIAL"
                    port.broker_sync_error = redact_secrets(sync_error or "")
                port.calculate_total_value()
                if broker_is_paper is not None:
                    port.broker_is_paper = bool(broker_is_paper)
                port.save(update_fields=["current_cash", "total_value", "broker_total_equity", "broker_buying_power", "broker_is_paper", "last_synced_at", "sync_status", "broker_sync_error", "description", "name", "updated_at"])

                portfolio.current_cash = port.current_cash
                portfolio.total_value = port.total_value
                portfolio.last_synced_at = port.last_synced_at
                portfolio.broker_total_equity = port.broker_total_equity
                portfolio.broker_buying_power = port.broker_buying_power
                portfolio.broker_is_paper = port.broker_is_paper
                portfolio.sync_status = port.sync_status
                portfolio.broker_sync_error = port.broker_sync_error
                portfolio.description = port.description
                portfolio.name = port.name

                # Phase 4: Sync Broker Orders and Executed Trades (pre-fetched outside atomic block)
                synced_orders_count = 0
                order_import_errors = []
                try:
                    if orders_data:
                        seen_order_ids = set()
                        for o_item in orders_data:
                            b_order_id = ""
                            try:
                                b_order_id = str(_extract_snaptrade_val(o_item, "brokerage_order_id") or _extract_snaptrade_val(o_item, "id") or "").strip()
                                if not b_order_id:
                                    order_import_errors.append(
                                        "order without a brokerage id"
                                    )
                                    logger.warning(
                                        "[SnapTrade] Skipping broker order "
                                        "without an id for portfolio %s",
                                        port.pk,
                                    )
                                    continue
                                if b_order_id in seen_order_ids:
                                    continue
                                seen_order_ids.add(b_order_id)

                                sym, comp_name = _extract_ticker_and_name(o_item)
                                if not sym:
                                    # A malformed order with no resolvable ticker
                                    # must not vanish silently: the next sync
                                    # would never revisit it and the caller
                                    # would keep reporting a fresh, healthy sync.
                                    order_import_errors.append(
                                        f"{b_order_id}: order without a ticker"
                                    )
                                    logger.warning(
                                        "[SnapTrade] Skipping broker order %s "
                                        "without a resolvable ticker for "
                                        "portfolio %s",
                                        b_order_id,
                                        port.pk,
                                    )
                                    continue

                                for u_key in ("symbol", "universal_symbol_id", "symbol_id"):
                                    u_cand = _extract_snaptrade_val(o_item, u_key)
                                    if isinstance(u_cand, str) and _is_uuid(u_cand):
                                        bad_stk = Stock.objects.filter(ticker__iexact=u_cand.strip()).first()
                                        if bad_stk:
                                            self._merge_uuid_stock(bad_stk, sym, comp_name)

                                stock, _ = Stock.objects.get_or_create(
                                    ticker=sym,
                                    defaults={"name": comp_name or sym, "is_active": True}
                                )

                                raw_action = str(_extract_snaptrade_val(o_item, "action", "BUY")).upper()
                                trade_type = "SELL" if "SELL" in raw_action else "BUY"

                                raw_status = str(_extract_snaptrade_val(o_item, "status", "PENDING")).upper()
                                if raw_status in ("EXECUTED", "FILLED", "COMPLETE", "SETTLED"):
                                    trade_status = "FILLED"
                                elif raw_status in ("CANCELED", "CANCELLED", "VOID"):
                                    trade_status = "CANCELLED"
                                elif raw_status in ("REJECTED", "FAILED", "ERROR"):
                                    trade_status = "REJECTED"
                                elif raw_status in ("EXPIRED",):
                                    trade_status = "EXPIRED"
                                else:
                                    trade_status = "SUBMITTED"

                                raw_ot = str(_extract_snaptrade_val(o_item, "order_type", "MARKET")).upper()
                                if "LIMIT" in raw_ot and "STOP" in raw_ot:
                                    order_type = "STOP_LIMIT"
                                elif "TRAILING" in raw_ot:
                                    order_type = "TRAILING_STOP"
                                elif "STOP" in raw_ot:
                                    order_type = "STOP"
                                elif "LIMIT" in raw_ot:
                                    order_type = "LIMIT"
                                else:
                                    order_type = "MARKET"

                                tot_qty = Decimal(
                                    str(
                                        _extract_snaptrade_float(
                                            o_item, "total_quantity", 0
                                        )
                                        or _extract_snaptrade_float(
                                            o_item, "units", 0
                                        )
                                        or 1
                                    )
                                ).quantize(Decimal("0.000001"))
                                filled_qty = Decimal(
                                    str(
                                        _extract_snaptrade_float(
                                            o_item, "filled_quantity", 0
                                        )
                                    )
                                ).quantize(Decimal("0.000001"))
                                exec_price = _extract_snaptrade_float(o_item, "execution_price") or _extract_snaptrade_float(o_item, "price")
                                limit_price = _extract_snaptrade_float(o_item, "limit_price")
                                stop_price = _extract_snaptrade_float(o_item, "stop_price")

                                trade = Trade.objects.filter(
                                    portfolio=port,
                                    external_order_id=b_order_id
                                ).first()

                                if not trade and trade_status in ("PENDING", "SUBMITTED"):
                                    trade = Trade.objects.filter(
                                        portfolio=port,
                                        stock=stock,
                                        trade_type=trade_type,
                                        status__in=["PENDING", "SUBMITTED"]
                                    ).first()

                                if trade:
                                    # Snapshot to avoid re-saving unchanged rows:
                                    # every save fires an audit post_save hook.
                                    before = {
                                        "external_order_id": trade.external_order_id,
                                        "status": trade.status,
                                        "filled_quantity": trade.filled_quantity,
                                        "filled_price": trade.filled_price,
                                        "filled_at": trade.filled_at,
                                        "is_settled": trade.is_settled,
                                        "order_value": trade.order_value,
                                    }
                                    trade.external_order_id = b_order_id
                                    trade.status = trade_status
                                    if filled_qty > 0:
                                        trade.filled_quantity = filled_qty
                                    elif trade_status == "FILLED" and (not trade.filled_quantity or trade.filled_quantity <= 0):
                                        trade.filled_quantity = trade.quantity
                                    if exec_price and exec_price > 0:
                                        trade.filled_price = Decimal(str(round(exec_price, 4)))
                                    elif trade_status == "FILLED" and (not trade.filled_price or trade.filled_price <= Decimal("0")):
                                        if trade.price and trade.price > Decimal("0"):
                                            trade.filled_price = trade.price
                                        elif trade.limit_price and trade.limit_price > Decimal("0"):
                                            trade.filled_price = trade.limit_price
                                        elif trade.stop_price and trade.stop_price > Decimal("0"):
                                            trade.filled_price = trade.stop_price
                                    if trade_status == "FILLED":
                                        if not trade.filled_at:
                                            trade.filled_at = timezone.now()
                                        if not api_positions_success and not getattr(trade, "is_settled", False):
                                            # If broker positions/holdings API failed, reconcile position and cash from trade fill
                                            trade.update_position()
                                        else:
                                            trade.is_settled = True

                                        # Sibling OCO bracket order cancellation
                                        if trade.parent_trade_id:
                                            sibs = Trade.objects.filter(
                                                parent_trade_id=trade.parent_trade_id,
                                                status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                                            ).exclude(pk=trade.pk)
                                            for sib in sibs:
                                                sib.status = "CANCELLED"
                                                sib.error_message = f"Cancelled by OCO bracket completion: Sibling Trade #{trade.id} filled."
                                                sib.save(update_fields=["status", "error_message"])
                                                b_oid = sib.external_order_id or sib.snaptrade_order_id
                                                if b_oid and not b_oid.startswith("ORD-"):
                                                    try:
                                                        self.cancel_order(b_oid, portfolio=port)
                                                    except Exception:
                                                        pass
                                    elif trade_status in (
                                        "CANCELLED",
                                        "EXPIRED",
                                        "REJECTED",
                                    ):
                                        # If positions came from the broker, the
                                        # partial slice is already in the local book;
                                        # do not let the evaluator apply it again.
                                        if api_positions_success and not trade.is_settled:
                                            trade.is_settled = True
                                    eff_price = trade.filled_price or trade.price or trade.limit_price or trade.stop_price or Decimal("0")
                                    t_qty = trade.filled_quantity or trade.quantity or tot_qty
                                    if eff_price > Decimal("0") and t_qty:
                                        trade.order_value = (Decimal(str(t_qty)) * eff_price).quantize(Decimal("0.01"))
                                    changed = [
                                        field
                                        for field in (
                                            "external_order_id",
                                            "status",
                                            "filled_quantity",
                                            "filled_price",
                                            "filled_at",
                                            "is_settled",
                                            "order_value",
                                        )
                                        if getattr(trade, field) != before[field]
                                    ]
                                    if changed:
                                        trade.save(update_fields=changed)
                                    if trade.status == "FILLED":
                                        trade.ensure_fill_record(
                                            external_fill_id=b_order_id,
                                        )
                                    synced_orders_count += 1
                                else:
                                    f_qty = filled_qty if filled_qty > 0 else (tot_qty if trade_status == "FILLED" else 0)
                                    f_prc = Decimal(str(round(exec_price, 4))) if exec_price else (
                                        Decimal(str(round(limit_price or stop_price or 1.0, 4))) if trade_status == "FILLED" else None
                                    )
                                    eff_p = f_prc or Decimal(str(round(exec_price or limit_price or stop_price or 1.0, 4)))
                                    ord_val = (Decimal(str(tot_qty)) * eff_p).quantize(Decimal("0.01"))
                                    created_t = Trade.objects.create(
                                        portfolio=port,
                                        stock=stock,
                                        trade_type=trade_type,
                                        order_type=order_type,
                                        quantity=tot_qty,
                                        price=Decimal(str(round(exec_price or limit_price or 1.0, 4))) if (exec_price or limit_price) else None,
                                        limit_price=Decimal(str(round(limit_price, 4))) if limit_price else None,
                                        stop_price=Decimal(str(round(stop_price, 4))) if stop_price else None,
                                        filled_quantity=f_qty,
                                        filled_price=f_prc,
                                        order_value=ord_val,
                                        status=trade_status,
                                        external_order_id=b_order_id,
                                        is_settled=(trade_status == "FILLED"),
                                        filled_at=timezone.now() if trade_status == "FILLED" else None,
                                    )
                                    if created_t.status == "FILLED":
                                        created_t.ensure_fill_record(
                                            external_fill_id=b_order_id,
                                        )
                                    if trade_status == "FILLED" and not api_positions_success:
                                        created_t.update_position()
                                    synced_orders_count += 1
                            except Exception as ord_sync_err:
                                order_import_errors.append(
                                    f"{b_order_id or 'unknown order'}: {ord_sync_err}"
                                )
                                logger.warning(
                                    "[SnapTrade] Skipping malformed broker order %s for portfolio %s: %s",
                                    b_order_id or "unknown",
                                    port.pk,
                                    ord_sync_err,
                                )
                                continue
                except Exception as ord_sync_err:
                    order_import_errors.append(
                        f"order import loop failed: {ord_sync_err}"
                    )
                    logger.warning(
                        "[SnapTrade] Broker order import failed for portfolio %s: %s",
                        port.pk,
                        ord_sync_err,
                    )

                if order_import_errors:
                    sync_complete = False
                    skipped = len(order_import_errors)
                    detail = order_import_errors[0]
                    if skipped > 1:
                        detail += f" (+{skipped - 1} more)"
                    order_error = (
                        f"broker order import incomplete: {skipped} order(s) "
                        f"skipped: {detail}"
                    )
                    sync_error = (
                        f"{sync_error}; {order_error}"
                        if sync_error
                        else order_error
                    )
                    # The status write above may already have advanced to
                    # OK/fresh.  Undo it: an incomplete trade history cannot
                    # be presented as a confirmed sync (#288).
                    port.sync_status = "PARTIAL"
                    port.broker_sync_error = redact_secrets(sync_error)
                    port.last_synced_at = previous_synced_at
                    port.save(
                        update_fields=[
                            "sync_status",
                            "broker_sync_error",
                            "last_synced_at",
                        ]
                    )
                    portfolio.sync_status = port.sync_status
                    portfolio.broker_sync_error = port.broker_sync_error
                    portfolio.last_synced_at = port.last_synced_at

                portfolio._last_synced_orders_count = synced_orders_count
                self._cleanup_uuid_stocks()

                try:
                    from trading.models import AutomationLog
                    if sync_complete:
                        AutomationLog.objects.create(
                            action="BROKER_SYNC",
                            status="SUCCESS",
                            details=f"Synced with broker: Net Equity ${port.total_value:,.2f}, Cash ${port.current_cash:,.2f}, {len(synced_positions)} active positions, {synced_orders_count} orders/trades updated.",
                            trades_count=len(synced_positions),
                            total_value=port.total_value,
                        )
                    else:
                        AutomationLog.objects.create(
                            action="BROKER_SYNC",
                            status="WARNING",
                            details=(
                                f"Partial broker sync: {sync_error}. "
                                f"Kept last confirmed cash/equity and sync timestamp; "
                                f"{len(synced_positions)} positions and "
                                f"{synced_orders_count} orders/trades were read."
                            ),
                            trades_count=len(synced_positions),
                            total_value=port.total_value,
                        )
                except Exception:
                    pass

                logger.info(f"Updated portfolio cash to ${portfolio.current_cash}, total: ${portfolio.total_value}")

            # Phase 5: Reconcile AutoTrader pending trades OUTSIDE database transaction
            try:
                from trading.services.autotrader import AutoTrader
                trader = AutoTrader(portfolio=portfolio)
                trader.sync_pending_trades(already_locked=True)
            except Exception as at_err:
                logger.debug(f"[AutoTrader] trade sync note: {at_err}")

            # Cash is as important as positions: a rotation sized against a
            # stale cash figure can overdraft a cash account or skip a valid
            # buy.  Both legs must confirm before the execution host may plan.
            balance_confirmed = (
                cash_balance is not None
                and total_equity is not None
                and total_equity > 0
            )
            portfolio._broker_sync_ok = sync_complete
            portfolio._broker_sync_error = redact_secrets(sync_error)
            portfolio._broker_sync_at = timezone.now()
            _record_sync_attempt(portfolio, sync_complete, sync_error or "")
            return synced_positions

        except (ValueError, TypeError, KeyError) as e:
            portfolio._broker_sync_error = redact_secrets(str(e))
            _record_sync_attempt(portfolio, False, str(e))
            logger.error(f"Error syncing portfolio positions: {str(e)}")
            raise

    def execute_buy_orders(
        self,
        portfolio: Portfolio,
        buy_list: List[Stock],
        total_value: Decimal = Decimal("0"),
        user_secret: str = None,
        allocations_map: dict = None,
    ) -> List[Trade]:
        if not buy_list:
            return []

        user_secret = user_secret or portfolio.snaptrade_user_secret
        if not user_secret:
            raise ValueError("SnapTrade user secret is required for trading operations")

        # Calculate equal fallback only from a real cash budget.  The old
        # $100 default manufactured an order when the caller supplied no cash.
        if total_value <= 0 and not allocations_map:
            raise ValueError("A positive total_value or allocations_map is required")
        equal_allocation = (total_value / len(buy_list)) if total_value > 0 else Decimal("0.00")
        executed_trades = []

        for stock in buy_list:
            allocation_per_stock = (
                allocations_map.get(stock.ticker, equal_allocation)
                if allocations_map and stock.ticker in allocations_map
                else equal_allocation
            )
            allocation_per_stock = max(Decimal("1.00"), allocation_per_stock)
            latest_p = stock.latest_close_price
            if not latest_p or latest_p <= Decimal("0"):
                logger.warning(
                    f"[TradingExecutor] Skipping buy for {stock.ticker}: no usable market price."
                )
                continue
            est_qty = max(1, int(float(allocation_per_stock) / float(latest_p)))

            # In-Flight Deduplication: Ensure duplicate BUY orders cannot be submitted for the same ticker within 60s
            sixty_secs_ago = timezone.now() - timedelta(seconds=60)
            has_recent_or_inflight = Trade.objects.filter(
                portfolio=portfolio,
                stock=stock,
                trade_type="BUY",
                parent_trade__isnull=True,
            ).filter(
                Q(status__in=["PENDING", "SUBMITTED", "TRIGGERED", "ACCEPTED", "NEW", "HELD"], is_settled=False)
                | Q(created_at__gte=sixty_secs_ago)
            ).exclude(status__in=["REJECTED", "CANCELLED"]).exists()
            if has_recent_or_inflight:
                logger.info(f"[TradingExecutor] Skipping buy for {stock.ticker}: active or recent buy order already exists within last 60 seconds.")
                continue

            trade = None
            # Stable idempotency key: a timeout must not turn into a second buy.
            cid = str(uuid.uuid4())
            try:
                # Pre-Trade Risk Gatekeeper Validation
                from trading.services.risk_manager import get_risk_manager
                risk_mgr = get_risk_manager()
                risk_res = risk_mgr.validate_order(
                    portfolio=portfolio,
                    stock=stock,
                    order_type="BUY",
                    quantity=est_qty,
                    price=latest_p,
                    total_value=allocation_per_stock,
                )
                if not risk_res.is_approved:
                    logger.warning(
                        f"[TradingExecutor] Pre-trade risk guardrail REJECTED BUY for {stock.ticker}: {risk_res.rejection_reason} [{risk_res.risk_code}]"
                    )
                    continue

                # Create trade record with estimated share quantity and share price
                trade = Trade.objects.create(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type="BUY",
                    quantity=est_qty,
                    price=latest_p,
                    order_value=allocation_per_stock,
                    status="PENDING",
                    external_order_id=cid,
                )

                # Place notional value order via SnapTrade SDK with whole-share fallback on 1119
                buy_payload = {
                    "account_id": portfolio.snaptrade_account_id,
                    "action": "BUY",
                    "order_type": "Market",
                    "time_in_force": "Day",
                    "notional_value": float(allocation_per_stock),
                    "symbol": stock.ticker,
                    "client_order_id": cid,
                }
                buy_payload = {k: v for k, v in buy_payload.items() if v is not None}

                try:
                    order_response = self.snaptrade.trading.place_force_order(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        body=buy_payload,
                    )
                except Exception as notional_err:
                    nerr_text = str(notional_err).lower()
                    if "1119" in nerr_text or "fractional" in nerr_text:
                        whole_qty = max(1, int(float(allocation_per_stock) / float(latest_p)))
                        logger.warning(
                            f"[TradingExecutor] Asset {stock.ticker} not available for fractional trading. Retrying buy with {whole_qty} whole units."
                        )
                        retry_payload = {
                            "account_id": portfolio.snaptrade_account_id,
                            "action": "BUY",
                            "order_type": "Market",
                            "time_in_force": "Day",
                            "units": float(whole_qty),
                            "symbol": stock.ticker,
                            "client_order_id": cid,
                        }
                        retry_payload = {k: v for k, v in retry_payload.items() if v is not None}

                        order_response = self.snaptrade.trading.place_force_order(
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=user_secret,
                            body=retry_payload,
                        )
                        trade.quantity = whole_qty
                        trade.save(update_fields=["quantity"])
                    elif _is_symbol_resolution_error(notional_err):
                        fallback_univ = self.get_universal_symbol_id(stock.ticker)
                        if not fallback_univ:
                            raise
                        logger.warning(
                            f"[TradingExecutor] Buy order with symbol={stock.ticker} failed ({_format_api_exception(notional_err)}). Retrying with universal_symbol_id={fallback_univ}"
                        )
                        buy_payload["universal_symbol_id"] = fallback_univ
                        buy_payload.pop("symbol", None)
                        order_response = self.snaptrade.trading.place_force_order(
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=user_secret,
                            body=buy_payload,
                        )
                    else:
                        raise

                # Handle response body (SDK returns ApiResponseFor200 object)
                order_result = (
                    order_response.body
                    if hasattr(order_response, "body")
                    else order_response
                )

                # Update trade with order details
                self._apply_buy_order_result(trade, order_result, est_qty)

                executed_trades.append(trade)
                logger.info(
                    f"Submitted buy order: ${float(allocation_per_stock)} notional value of {stock.ticker}"
                )

            except Exception as e:
                logger.error(f"Error executing buy order for {stock.ticker}: {str(e)}")
                if trade is not None:
                    from trading.services.order_router import is_deterministic_rejection

                    ambiguous = not is_deterministic_rejection(e)
                    reconciled = None
                    if ambiguous:
                        try:
                            found = self.get_order_by_client_order_id(
                                cid, user_secret=user_secret, portfolio=portfolio
                            )
                        except Exception:
                            found = None
                        if isinstance(found, dict):
                            reconciled = found
                    if reconciled is not None:
                        logger.warning(
                            f"[TradingExecutor] Buy for {stock.ticker} errored ({e}) but the broker already has client_order_id={cid}; adopting it."
                        )
                        self._apply_buy_order_result(trade, reconciled, est_qty)
                        executed_trades.append(trade)
                        continue
                    if ambiguous:
                        # A timeout does not prove the broker rejected the order.
                        # Keep the row open so the poller settles it and the
                        # duplicate guard blocks a resubmission.
                        trade.status = "SUBMITTED"
                        trade.error_message = f"Broker submission result unknown: {e}"[:500]
                        trade.save(update_fields=["status", "error_message"])
                        executed_trades.append(trade)
                        continue
                    trade.status = "REJECTED"
                    trade.error_message = str(e)
                    trade.save(update_fields=["status", "error_message"])
                # Re-raise the exception to surface SnapTrade errors to the UI
                raise Exception(f"Buy order failed for {stock.ticker}: {str(e)}")

        return executed_trades

    def _apply_buy_order_result(self, trade: Trade, order_result: Any, est_qty: Any) -> Trade:
        """Map a SnapTrade buy response onto the local Trade row."""
        if isinstance(order_result, dict):
            trade.external_order_id = (
                order_result.get("brokerage_order_id")
                or order_result.get("id")
                or trade.external_order_id
                or ""
            )
            trade.snaptrade_order_id = order_result.get("id", "")
            raw_st = str(order_result.get("state") or order_result.get("status") or "").upper().strip()
            if raw_st in ("EXECUTED", "FILLED", "COMPLETE", "COMPLETED", "ALL_DONE"):
                trade.status = "FILLED"
                trade.filled_at = timezone.now()
                trade.filled_quantity = _quantize_units(
                    order_result.get("filled_units")
                    or order_result.get("units")
                    or est_qty
                )
                exec_p = (
                    order_result.get("executed_price")
                    or order_result.get("price")
                    or order_result.get("avg_price")
                    or order_result.get("average_price")
                    or order_result.get("filled_avg_price")
                )
                if exec_p:
                    trade.filled_price = Decimal(str(round(float(exec_p), 4)))
                elif trade.price:
                    trade.filled_price = trade.price
                trade.update_position()
            elif raw_st in ("REJECTED", "FAILED", "CANCELED", "CANCELLED"):
                trade.status = "REJECTED"
                trade.error_message = str(order_result.get("error_message") or order_result.get("reason") or order_result.get("detail") or raw_st)
            else:
                trade.status = "SUBMITTED"
        else:
            trade.status = "SUBMITTED"
        trade.submitted_at = timezone.now()
        trade.save()
        try:
            from trading.services.notification_service import get_notification_publisher
            get_notification_publisher().publish_trade(trade)
        except Exception:
            pass
        return trade

    def place_advanced_order(
        self,
        portfolio: Portfolio,
        stock: Stock,
        action: str,
        order_type: str = "MARKET",
        quantity: Optional[int] = None,
        price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        trail_amount: Optional[Decimal] = None,
        notional_value: Optional[Decimal] = None,
        time_in_force: str = "DAY",
        user_secret: Optional[str] = None,
        is_short_authorized: bool = False,
        parent_trade: Optional[Trade] = None,
        client_order_id: Optional[str] = None,
        extra_params: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Trade:
        """
        Submits an advanced order (Market, Limit, Stop, StopLimit, TrailingStop)
        to SnapTrade live brokerage or creates an open pending trade record.
        """
        action = str(action).upper().strip()
        order_type = str(order_type).upper().strip()
        time_in_force = str(time_in_force).upper().strip() or "DAY"
        user_secret = user_secret or portfolio.snaptrade_user_secret

        # Safeguard: Hardware stop orders on Alpaca/SnapTrade MUST default to GTC (Good 'Til Cancelled).
        # DAY stop orders automatically expire at 4:00 PM ET market close, leaving open positions
        # unprotected overnight. Defaulting to GTC ensures continuous overnight stop protection.
        if (
            order_type in ("STOP", "STOP_LIMIT", "TRAILING_STOP")
            or stop_price is not None
            or (extra_params and "stop_loss" in extra_params)
        ):
            if time_in_force == "DAY" and not kwargs.get("force_day_stop", False):
                time_in_force = "GTC"

        # Never invent a nominal price.  It sizes notional-only orders and is
        # persisted as the order value, so a fabricated $100 would misstate
        # both.  Alpaca's executor already rejects this case.
        nominal_p = price or stop_price or stock.latest_close_price
        if nominal_p is None or nominal_p <= Decimal("0"):
            raise ValueError(
                f"SnapTrade order rejected for {stock.ticker}: no usable market price."
            )

        if quantity is not None and quantity <= 0:
            raise ValueError(
                f"SnapTrade order rejected for {stock.ticker}: quantity must be >= 1 (got {quantity})."
            )

        if quantity is None:
            if notional_value and notional_value > 0:
                quantity = max(1, int(float(notional_value) / float(nominal_p)))
            else:
                quantity = 1

        # Check broker connection
        from trading.models import SystemSettings
        sys_settings = SystemSettings.get_settings()
        is_broker_mode = (sys_settings.execution_mode == "broker")
        is_broker_connected = bool(
            portfolio.snaptrade_user_id and portfolio.snaptrade_account_id and user_secret
        )

        if is_broker_mode and is_broker_connected and order_type != "TRAILING_STOP":
            ot_map = {
                "MARKET": "Market",
                "LIMIT": "Limit",
                "STOP": "Stop",
                "STOP_LIMIT": "StopLimit",
            }
            snaptrade_ot = ot_map.get(order_type, "Market")
            tif_map = {"DAY": "Day", "GTC": "GTC", "IOC": "IOC", "FOK": "FOK"}
            snaptrade_tif = tif_map.get(time_in_force, "Day")

            body = {
                "account_id": portfolio.snaptrade_account_id,
                "action": action,
                "order_type": snaptrade_ot,
                "time_in_force": snaptrade_tif,
            }

            # SnapTrade docs: pass the brokerage symbol directly.  A resolved
            # universal_symbol_id can point at an instrument the brokerage does
            # not trade (404 code 1011 "Trading instrument for X not found"), so
            # it is only a fallback when the symbol itself is rejected.
            body["symbol"] = stock.ticker

            if quantity:
                body["units"] = float(quantity)
            if notional_value and order_type == "MARKET" and action == "BUY" and not quantity:
                body["notional_value"] = float(notional_value)
            if price and order_type in ("LIMIT", "STOP_LIMIT"):
                body["price"] = float(price)
            if stop_price and order_type in ("STOP", "STOP_LIMIT", "TRAILING_STOP"):
                body["stop"] = float(stop_price)
            if client_order_id:
                try:
                    body["client_order_id"] = str(uuid.UUID(str(client_order_id)))
                except (ValueError, TypeError, AttributeError):
                    body["client_order_id"] = str(uuid.uuid5(uuid.NAMESPACE_DNS, str(client_order_id)))
            if extra_params:
                body.update(extra_params)

            # Ensure units is float(qty), price is float(price), stop is float(stop), notional_value is float(val)
            if "units" in body and body["units"] is not None:
                body["units"] = float(body["units"])
            if "price" in body and body["price"] is not None:
                body["price"] = float(body["price"])
            if "stop" in body and body["stop"] is not None:
                body["stop"] = float(body["stop"])
            if "notional_value" in body and body["notional_value"] is not None:
                body["notional_value"] = float(body["notional_value"])

            for leg_key in ("stop_loss", "take_profit", "bracket", "trailing_stop"):
                if isinstance(body.get(leg_key), dict):
                    leg = body[leg_key]
                    if "units" in leg and leg["units"] is not None:
                        leg["units"] = float(leg["units"])
                    if "price" in leg and leg["price"] is not None:
                        leg["price"] = float(leg["price"])
                    if "stop" in leg and leg["stop"] is not None:
                        leg["stop"] = float(leg["stop"])
                    if "stop_price" in leg and leg["stop_price"] is not None:
                        leg["stop_price"] = float(leg["stop_price"])
                    body[leg_key] = {lk: lv for lk, lv in leg.items() if lv is not None}

            # Clean payload: strip all None fields to satisfy strict OpenAPI broker models
            body = {k: v for k, v in body.items() if v is not None}

            # Create trade in database
            trade = Trade.objects.create(
                portfolio=portfolio,
                stock=stock,
                trade_type=action,
                order_type=order_type,
                quantity=quantity,
                price=nominal_p,
                limit_price=price if order_type in ("LIMIT", "STOP_LIMIT") else None,
                stop_price=stop_price,
                trail_percent=trail_percent,
                trail_amount=trail_amount,
                peak_price=nominal_p,
                time_in_force=time_in_force,
                parent_trade=parent_trade,
                order_value=Decimal(str(quantity)) * nominal_p,
                status="PENDING",
                external_order_id=client_order_id or "",
            )
            if is_short_authorized:
                trade.is_short_authorized = True

            try:
                try:
                    order_response = self.snaptrade.trading.place_force_order(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        body=body,
                    )
                except Exception as place_err:
                    perr_text = str(place_err).lower()
                    if ("1119" in perr_text or "fractional" in perr_text):
                        if "notional_value" in body:
                            body.pop("notional_value", None)
                            calc_qty = max(1, int(float(notional_value) / float(nominal_p)))
                            body["units"] = float(calc_qty)
                            trade.quantity = calc_qty
                            trade.save(update_fields=["quantity"])
                        elif "units" in body:
                            whole_qty = max(1, int(math.floor(float(body["units"]))))
                            body["units"] = float(whole_qty)
                            trade.quantity = whole_qty
                            trade.save(update_fields=["quantity"])
                        else:
                            raise
                        logger.warning(
                            f"[SnapTrade] Asset {stock.ticker} not available for fractional trading. Retrying advanced order with whole units: {body['units']}"
                        )
                        order_response = self.snaptrade.trading.place_force_order(
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=user_secret,
                            body=body,
                        )
                    elif _is_symbol_resolution_error(place_err):
                        if body.get("symbol"):
                            fallback_univ = self.get_universal_symbol_id(stock.ticker)
                            if not fallback_univ:
                                raise
                            logger.warning(
                                f"[SnapTrade] Order with symbol={stock.ticker} failed ({_format_api_exception(place_err)}). Retrying with universal_symbol_id={fallback_univ}"
                            )
                            body["universal_symbol_id"] = fallback_univ
                            body.pop("symbol", None)
                        else:
                            logger.warning(
                                f"[SnapTrade] Order with universal_symbol_id failed ({_format_api_exception(place_err)}). Retrying with symbol={stock.ticker}"
                            )
                            body["symbol"] = stock.ticker
                            body.pop("universal_symbol_id", None)
                        body = {k: v for k, v in body.items() if v is not None}
                        # Keep client_order_id on every attempt: dropping it
                        # turns a retry into a second live order the ledger
                        # cannot correlate.
                        order_response = self.snaptrade.trading.place_force_order(
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=user_secret,
                            body=body,
                        )
                    else:
                        raise
                order_result = order_response.body if hasattr(order_response, "body") else order_response

                if isinstance(order_result, dict):
                    trade.external_order_id = order_result.get("brokerage_order_id") or order_result.get("id", "") or client_order_id or ""
                    trade.snaptrade_order_id = order_result.get("id", "")
                    if "legs" in order_result:
                        setattr(trade, "legs", order_result["legs"])
                    raw_st = str(order_result.get("state") or order_result.get("status") or "").upper().strip()
                    if raw_st in ("EXECUTED", "FILLED", "COMPLETE", "COMPLETED", "ALL_DONE"):
                        trade.status = "FILLED"
                        trade.filled_at = timezone.now()
                        trade.filled_quantity = _quantize_units(
                            order_result.get("filled_units")
                            or order_result.get("units")
                            or quantity
                        )
                        exec_p = (
                            order_result.get("executed_price")
                            or order_result.get("price")
                            or order_result.get("avg_price")
                            or order_result.get("average_price")
                            or order_result.get("filled_avg_price")
                        )
                        if exec_p:
                            trade.filled_price = Decimal(str(round(float(exec_p), 4)))
                        elif nominal_p:
                            trade.filled_price = nominal_p
                        trade.update_position()
                    elif raw_st in ("REJECTED", "FAILED", "CANCELED", "CANCELLED"):
                        trade.status = "REJECTED"
                        trade.error_message = str(order_result.get("error_message") or order_result.get("reason") or order_result.get("detail") or raw_st)
                    else:
                        trade.status = "SUBMITTED"
                else:
                    trade.status = "SUBMITTED"

                trade.submitted_at = timezone.now()
                trade.save()
                try:
                    from trading.services.notification_service import get_notification_publisher
                    get_notification_publisher().publish_trade(trade)
                except Exception:
                    pass
                return trade
            except Exception as e:
                formatted_err = _format_api_exception(e)
                logger.error(f"[SnapTrade] place_advanced_order error for {stock.ticker}: {formatted_err}")
                trade.status = "REJECTED"
                trade.error_message = formatted_err
                trade.save()
                raise Exception(f"Broker order submission failed for {stock.ticker}: {formatted_err}")

        else:
            # Paper execution
            if order_type == "MARKET":
                return Trade.record_filled_trade(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type=action,
                    quantity=quantity,
                    price=nominal_p,
                    order_type="MARKET",
                    time_in_force=time_in_force,
                    is_short_authorized=is_short_authorized,
                    parent_trade=parent_trade,
                )
            else:
                return Trade.create_pending_order(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type=action,
                    quantity=quantity,
                    order_type=order_type,
                    price=nominal_p,
                    limit_price=price if order_type in ("LIMIT", "STOP_LIMIT") else None,
                    stop_price=stop_price,
                    trail_percent=trail_percent,
                    trail_amount=trail_amount,
                    time_in_force=time_in_force,
                    is_short_authorized=is_short_authorized,
                    parent_trade=parent_trade,
                )

    def execute_sell_orders(
        self,
        portfolio: Portfolio,
        sell_list: List[Stock],
        user_secret: str = None,
        quantities_map: dict = None,
    ) -> List[Trade]:
        if not sell_list:
            return []

        user_secret = user_secret or portfolio.snaptrade_user_secret
        if not user_secret:
            raise ValueError("SnapTrade user secret is required for trading operations")

        executed_trades = []
        current_positions = {
            pos.stock.ticker: pos for pos in portfolio.get_current_positions()
        }

        # Query live SnapTrade positions to get exact available units (including fractional shares)
        live_units_map = {}
        try:
            pos_resp = self.snaptrade.account_information.get_all_account_positions(
                account_id=portfolio.snaptrade_account_id,
                user_id=portfolio.snaptrade_user_id,
                user_secret=user_secret,
            )
            body = pos_resp.body
            results = body.get("results", []) if isinstance(body, dict) else (body if isinstance(body, list) else [])
            for r in results:
                sym, _ = _extract_ticker_and_name(r)
                if sym:
                    raw_u = (
                        _extract_snaptrade_float(r, "units", 0.0)
                        or _extract_snaptrade_float(r, "total_quantity", 0.0)
                        or _extract_snaptrade_float(r, "quantity", 0.0)
                        or 0.0
                    )
                    frac_u = _extract_snaptrade_float(r, "fractional_units", 0.0) or 0.0
                    if frac_u:
                        if abs(raw_u) < abs(frac_u) or (raw_u == int(raw_u) and 0.0 < abs(frac_u) < 1.0):
                            raw_u = raw_u + frac_u
                        elif raw_u == 0.0:
                            raw_u = frac_u
                    live_units_map[str(sym).upper().strip()] = raw_u
        except Exception as ex:
            logger.warning(f"Could not fetch live units map: {ex}")

        for stock in sell_list:
            tk = stock.ticker.upper().strip()
            if tk not in current_positions:
                continue

            position = current_positions[tk]
            if position.quantity <= 0:
                continue

            # Prevent duplicate / rapid-fire re-selling of same position
            has_pending_sell = Trade.objects.filter(
                portfolio=portfolio,
                stock=stock,
                trade_type="SELL",
                status__in=["PENDING", "SUBMITTED"],
                created_at__gte=timezone.now() - timedelta(minutes=2),
            ).exists()
            if has_pending_sell:
                logger.info(f"Skipping sell for {tk}: active pending sell order already exists within last 2 minutes.")
                continue

            # Determine exact units to sell without exceeding broker availability
            avail_units = live_units_map.get(tk, float(position.quantity))
            if avail_units <= 0:
                continue

            # Floor to 4 decimal places to prevent floating point overflow
            units_to_sell = float(math.floor(avail_units * 10000.0) / 10000.0)
            # A caller that asked for a partial exit (e.g. a signal with a
            # target_quantity) must not have the whole position liquidated.
            if quantities_map and quantities_map.get(tk):
                try:
                    requested_units = float(quantities_map[tk])
                except (TypeError, ValueError):
                    requested_units = 0.0
                if requested_units > 0:
                    units_to_sell = min(
                        units_to_sell,
                        float(math.floor(requested_units * 10000.0) / 10000.0),
                    )
            if units_to_sell <= 0:
                continue

            units_qty = max(
                Decimal("0.000001"), _quantize_units(units_to_sell)
            )
            sell_price = position.current_price or stock.latest_close_price
            if not sell_price or sell_price <= Decimal("0"):
                logger.warning(
                    f"[TradingExecutor] Skipping sell for {tk}: no usable market price."
                )
                continue

            trade = None
            try:
                # Pre-Trade Risk Gatekeeper Validation (Naked Short & Kill-Switch Checks)
                from trading.services.risk_manager import get_risk_manager
                risk_mgr = get_risk_manager()
                risk_res = risk_mgr.validate_order(
                    portfolio=portfolio,
                    stock=stock,
                    order_type="SELL",
                    quantity=units_qty,
                    price=sell_price,
                    total_value=Decimal(str(units_to_sell)) * sell_price,
                )
                if not risk_res.is_approved:
                    logger.warning(
                        f"[TradingExecutor] Pre-trade risk guardrail REJECTED SELL for {stock.ticker}: {risk_res.rejection_reason} [{risk_res.risk_code}]"
                    )
                    continue

                # Create trade record
                trade = Trade.objects.create(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type="SELL",
                    quantity=units_qty,
                    price=sell_price,
                    status="PENDING",
                )

                # Place sell order via SnapTrade SDK using float units
                final_units = float(units_to_sell)
                sell_body = {
                    "account_id": portfolio.snaptrade_account_id,
                    "action": "SELL",
                    "order_type": "Market",
                    "time_in_force": "Day",
                    "units": final_units,
                    "symbol": stock.ticker,
                }
                sell_body = {k: v for k, v in sell_body.items() if v is not None}

                try:
                    order_response = self.snaptrade.trading.place_force_order(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        body=sell_body,
                    )
                except Exception as place_err:
                    err_text = str(place_err).lower()
                    if "1119" in err_text or "fractional" in err_text:
                        whole_units = max(1, int(math.floor(float(units_to_sell))))
                        logger.warning(
                            f"[TradingExecutor] Asset {stock.ticker} is not available for fractional trading. Retrying sell with whole units: {whole_units}"
                        )
                        sell_body["units"] = float(whole_units)
                        sell_body = {k: v for k, v in sell_body.items() if v is not None}
                        order_response = self.snaptrade.trading.place_force_order(
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=user_secret,
                            body=sell_body,
                        )
                        trade.quantity = whole_units
                        trade.save(update_fields=["quantity"])
                    elif _is_symbol_resolution_error(place_err):
                        if sell_body.get("symbol"):
                            fallback_univ = self.get_universal_symbol_id(stock.ticker)
                            if fallback_univ:
                                logger.warning(
                                    f"[TradingExecutor] Sell order with symbol={stock.ticker} failed ({_format_api_exception(place_err)}). Retrying with universal_symbol_id={fallback_univ}"
                                )
                                sell_body["universal_symbol_id"] = fallback_univ
                                sell_body.pop("symbol", None)
                            else:
                                raise
                        else:
                            logger.warning(
                                f"[TradingExecutor] Sell order with universal_symbol_id failed ({_format_api_exception(place_err)}). Retrying with symbol={stock.ticker}"
                            )
                            sell_body["symbol"] = stock.ticker
                            sell_body.pop("universal_symbol_id", None)
                        sell_body = {k: v for k, v in sell_body.items() if v is not None}
                        order_response = self.snaptrade.trading.place_force_order(
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=user_secret,
                            body=sell_body,
                        )
                    else:
                        raise

                # Handle response body
                order_result = (
                    order_response.body
                    if hasattr(order_response, "body")
                    else order_response
                )

                # Update trade with order details
                if isinstance(order_result, dict):
                    trade.external_order_id = (
                        order_result.get("brokerage_order_id") or order_result.get("id", "")
                    )
                    trade.snaptrade_order_id = order_result.get("id", "")
                    raw_st = str(order_result.get("state") or order_result.get("status") or "").upper().strip()
                    if raw_st in ("EXECUTED", "FILLED", "COMPLETE", "COMPLETED", "ALL_DONE"):
                        trade.status = "FILLED"
                        trade.filled_at = timezone.now()
                        trade.filled_quantity = _quantize_units(
                            order_result.get("filled_units")
                            or order_result.get("units")
                            or units_qty
                        )
                        exec_p = (
                            order_result.get("executed_price")
                            or order_result.get("price")
                            or order_result.get("avg_price")
                            or order_result.get("average_price")
                            or order_result.get("filled_avg_price")
                        )
                        if exec_p:
                            trade.filled_price = Decimal(str(round(float(exec_p), 4)))
                        else:
                            trade.filled_price = sell_price
                        trade.update_position()
                    elif raw_st in ("REJECTED", "FAILED", "CANCELED", "CANCELLED"):
                        trade.status = "REJECTED"
                        trade.error_message = str(order_result.get("error_message") or order_result.get("reason") or order_result.get("detail") or raw_st)
                    else:
                        trade.status = "SUBMITTED"
                else:
                    trade.external_order_id = ""
                    trade.status = "SUBMITTED"
                trade.submitted_at = timezone.now()
                trade.save()

                executed_trades.append(trade)
                logger.info(
                    f"Submitted sell order: {units_to_sell} shares of {stock.ticker}"
                )

            except Exception as e:
                formatted_err = _format_api_exception(e)
                logger.error(f"Error executing sell order for {stock.ticker}: {formatted_err}")
                if trade is not None:
                    trade.status = "REJECTED"
                    trade.error_message = formatted_err
                    trade.save(update_fields=["status", "error_message"])
                raise Exception(f"Sell order failed for {stock.ticker}: {formatted_err}")


        return executed_trades

    def update_trade_status(self, trade: Trade, user_secret: str = None) -> bool:
        if not (trade.external_order_id or trade.snaptrade_order_id):
            return False

        user_secret = user_secret or trade.portfolio.snaptrade_user_secret
        if not user_secret:
            raise ValueError(
                "SnapTrade user secret is required for trade status updates"
            )

        try:
            # Query order status using SnapTrade account_information order detail or recent orders
            order_data = {}
            target_order_id = trade.external_order_id or trade.snaptrade_order_id
            try:
                order_resp = self.snaptrade.account_information.get_user_account_order_detail_v2(
                    user_id=trade.portfolio.snaptrade_user_id,
                    user_secret=user_secret,
                    account_id=trade.portfolio.snaptrade_account_id,
                    brokerage_order_id=target_order_id,
                )
                body = order_resp.body if hasattr(order_resp, "body") else order_resp
                order_data = _snaptrade_order_payload(body)
            except Exception as e:
                logger.debug(f"get_user_account_order_detail_v2 error: {e}, falling back to recent orders")
                # Fallback: check recent orders for matching ID
                try:
                    orders_call = _user_orders_call(self.snaptrade.account_information)
                    if orders_call is None:
                        raise AttributeError(
                            "SnapTrade SDK exposes no user-orders endpoint"
                        )
                    recent_resp = orders_call(
                        user_id=trade.portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        account_id=trade.portfolio.snaptrade_account_id,
                        days=7,
                    )
                    recent_body = recent_resp.body if hasattr(recent_resp, "body") else recent_resp
                    orders_list = recent_body.get("orders", recent_body) if isinstance(recent_body, dict) else recent_body
                    if isinstance(orders_list, list):
                        for ord_item in orders_list:
                            oid = ord_item.get("brokerage_order_id") or ord_item.get("id") or ""
                            if str(oid) == str(trade.external_order_id) or str(oid) == str(trade.snaptrade_order_id):
                                order_data = ord_item
                                break
                except Exception as ex2:
                    # Both status endpoints failed: this is an outage, not a
                    # genuinely unchanged order.  Raise so the caller records
                    # a settlement failure instead of a healthy sync (#290).
                    logger.error(
                        "SnapTrade order status unavailable for %s: %s",
                        target_order_id,
                        ex2,
                    )
                    raise BrokerOrderStatusError(
                        f"SnapTrade order status unavailable for "
                        f"{target_order_id}: {ex2}"
                    ) from ex2

            if not order_data:
                return False

            old_status = trade.status
            before = {
                field: getattr(trade, field, None)
                for field in (
                    "status",
                    "filled_quantity",
                    "filled_price",
                    "filled_at",
                    "is_settled",
                    "order_value",
                    "error_message",
                )
            }
            raw_state = str(order_data.get("state") or order_data.get("status") or "").strip().upper()

            if raw_state in ("EXECUTED", "FILLED", "COMPLETE", "COMPLETED", "ALL_DONE"):
                trade.status = "FILLED"
            elif raw_state in ("PARTIALLY_FILLED", "PARTIAL"):
                trade.status = "PARTIALLY_FILLED"
            elif raw_state in ("CANCELLED", "CANCELED", "EXPIRED"):
                trade.status = "CANCELLED"
            elif raw_state in ("REJECTED", "FAILED"):
                trade.status = "REJECTED"
            elif raw_state in ("OPEN", "PENDING", "SUBMITTED", "ACCEPTED", "NEW", "QUEUED"):
                trade.status = "SUBMITTED"
            elif raw_state:
                trade.status = raw_state

            filled_units = (
                order_data.get("filled_units")
                or order_data.get("filled_quantity")
                or order_data.get("units")
                or order_data.get("quantity")
            )
            if filled_units:
                trade.filled_quantity = max(
                    Decimal("0.000001"), _quantize_units(filled_units)
                )
            elif trade.status == "FILLED" and (not trade.filled_quantity or trade.filled_quantity <= 0):
                trade.filled_quantity = trade.quantity

            executed_price = (
                order_data.get("executed_price")
                or order_data.get("price")
                or order_data.get("avg_price")
                or order_data.get("average_price")
                or order_data.get("filled_avg_price")
                or order_data.get("execution_price")
            )
            if executed_price:
                trade.filled_price = Decimal(str(round(float(executed_price), 4)))
            elif trade.status == "FILLED" and (not trade.filled_price or trade.filled_price <= Decimal("0")):
                if trade.price and trade.price > Decimal("0"):
                    trade.filled_price = trade.price
                elif trade.limit_price and trade.limit_price > Decimal("0"):
                    trade.filled_price = trade.limit_price
                elif trade.stop_price and trade.stop_price > Decimal("0"):
                    trade.filled_price = trade.stop_price

            from trading.services.db_concurrency import atomic_transaction

            with atomic_transaction():
                if trade.status == "FILLED" and (old_status != "FILLED" or not getattr(trade, "is_settled", False)):
                    if not trade.filled_at:
                        trade.filled_at = timezone.now()
                    trade.update_position()

                    # Sibling OCO bracket order cancellation
                    if trade.parent_trade_id:
                        sibs = Trade.objects.filter(
                            parent_trade_id=trade.parent_trade_id,
                            status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                        ).exclude(pk=trade.pk)
                        for sib in sibs:
                            sib.status = "CANCELLED"
                            sib.error_message = f"Cancelled by OCO bracket completion: Sibling Trade #{trade.id} filled."
                            sib.save(update_fields=["status", "error_message"])
                            b_oid = sib.external_order_id or sib.snaptrade_order_id
                            if b_oid and not b_oid.startswith("ORD-"):
                                try:
                                    self.cancel_order(b_oid, portfolio=trade.portfolio)
                                except Exception:
                                    pass

                # Persist only a real status/fill change.  Saving an unchanged
                # row fires the post_save audit hook and appends a duplicate
                # ORDER_<STATUS> record on every pending-order poll (#165).
                changed = [
                    field
                    for field, previous in before.items()
                    if getattr(trade, field, None) != previous
                ]
                if changed:
                    trade.save(update_fields=changed)
                if trade.status == "FILLED":
                    trade.ensure_fill_record(
                        external_fill_id=target_order_id,
                    )

            if old_status != trade.status:
                logger.info(
                    f"Trade {trade.id} status updated: {old_status} -> {trade.status}"
                )

            return True

        except BrokerOrderStatusError:
            raise
        except Exception as e:
            logger.error(f"Error updating trade status for trade {trade.id}: {str(e)}")
            raise BrokerOrderStatusError(
                f"SnapTrade order status unavailable for trade {trade.id}: {e}"
            ) from e

    def _get_current_stock_price(self, ticker: str) -> Optional[Decimal]:
        try:
            from trading.models import Stock, PriceData
            stk = Stock.objects.filter(ticker=ticker).first()
            if stk and stk.latest_close_price and stk.latest_close_price > Decimal("0"):
                return stk.latest_close_price
            bar = PriceData.objects.filter(stock__ticker=ticker).order_by("-date").first()
            if bar and bar.close and bar.close > Decimal("0"):
                return bar.close
        except Exception:
            pass

        try:
            from trading.services.massive_client import get_massive_client

            massive_client = get_massive_client()
            price = massive_client.get_price_on_date(ticker, datetime.now())
            return Decimal(str(price)) if price else None
        except (ValueError, TypeError) as e:
            logger.error(f"Error getting current price for {ticker}: {str(e)}")
            return None

    def get_available_cash_for_trading(self, portfolio: Portfolio) -> Decimal:
        # Cash-only policy: never manufacture margin capacity from equity.
        # Broker buying power is persisted as a cash figure by the sync; use it
        # only when the ledger cash is unavailable or non-positive.
        if portfolio.current_cash is not None and portfolio.current_cash > Decimal("0"):
            return portfolio.current_cash
        if portfolio.broker_buying_power is not None and portfolio.broker_buying_power > Decimal("0"):
            return portfolio.broker_buying_power
        return Decimal("0.00")

    def replace_broker_order(
        self,
        order_id: str,
        new_quantity: Optional[int] = None,
        new_stop_price: Optional[Decimal] = None,
        new_limit_price: Optional[Decimal] = None,
        user_secret: Optional[str] = None,
        portfolio: Optional[Portfolio] = None,
    ) -> Any:
        """
        Replaces/PATCHes an active broker order with updated quantity or stop/limit price.
        """
        port = portfolio or Portfolio.objects.filter(is_active=True).first()
        if not port or not port.snaptrade_user_id or not port.snaptrade_account_id:
            logger.warning("[TradingExecutor] No active broker portfolio for replace_broker_order.")
            return None

        user_secret = user_secret or port.snaptrade_user_secret
        try:
            kwargs = {
                "user_id": port.snaptrade_user_id,
                "user_secret": user_secret,
                "account_id": port.snaptrade_account_id,
                "brokerage_order_id": order_id,
            }
            if new_quantity is not None:
                kwargs["units"] = float(new_quantity)
            if new_stop_price is not None:
                kwargs["stop"] = float(new_stop_price)
            if new_limit_price is not None:
                kwargs["price"] = float(new_limit_price)

            resp = self.snaptrade.trading.replace_order(**kwargs)
            body = resp.body if hasattr(resp, "body") else resp
            return body
        except Exception as e:
            logger.error(f"[TradingExecutor] replace_broker_order failed for {order_id}: {e}")
            raise

    def get_order_by_id(
        self,
        order_id: str,
        user_secret: Optional[str] = None,
        portfolio: Optional[Portfolio] = None,
    ) -> Any:
        """
        Retrieves real-time order state from the broker by order ID.
        """
        port = portfolio or Portfolio.objects.filter(is_active=True).first()
        if not port or not port.snaptrade_user_id:
            return Trade.objects.filter(external_order_id=order_id).first() or Trade.objects.filter(snaptrade_order_id=order_id).first()

        user_secret = user_secret or port.snaptrade_user_secret
        try:
            resp = self.snaptrade.account_information.get_user_account_order_detail_v2(
                user_id=port.snaptrade_user_id,
                user_secret=user_secret,
                account_id=port.snaptrade_account_id,
                brokerage_order_id=order_id,
            )
            body = resp.body if hasattr(resp, "body") else resp
            return _snaptrade_order_payload(body) or body
        except Exception as e:
            logger.debug(f"[TradingExecutor] get_order_by_id broker lookup error: {e}")
            return Trade.objects.filter(external_order_id=order_id).first() or Trade.objects.filter(snaptrade_order_id=order_id).first()

    def get_order_by_client_order_id(
        self,
        client_order_id: str,
        user_secret: Optional[str] = None,
        portfolio: Optional[Portfolio] = None,
    ) -> Any:
        """
        Retrieves order status by client_order_id via recent orders or local Trade record.
        """
        target_uuids = {str(client_order_id)}
        try:
            target_uuids.add(str(uuid.UUID(str(client_order_id))))
        except Exception:
            try:
                target_uuids.add(str(uuid.uuid5(uuid.NAMESPACE_DNS, str(client_order_id))))
            except Exception:
                pass

        port = portfolio or Portfolio.objects.filter(is_active=True).first()
        if port and port.snaptrade_user_id:
            user_secret = user_secret or port.snaptrade_user_secret
            try:
                orders_call = _user_orders_call(self.snaptrade.account_information)
                if orders_call is None:
                    raise AttributeError(
                        "SnapTrade SDK exposes no user-orders endpoint"
                    )
                resp = orders_call(
                    user_id=port.snaptrade_user_id,
                    user_secret=user_secret,
                    account_id=port.snaptrade_account_id,
                    days=7,
                )
                body = resp.body if hasattr(resp, "body") else resp
                orders = body.get("orders", body) if isinstance(body, dict) else body
                if isinstance(orders, list):
                    for o in orders:
                        coid = o.get("client_order_id") or o.get("brokerage_order_id") or ""
                        if str(coid) in target_uuids:
                            return o
            except Exception as e:
                logger.debug(f"[TradingExecutor] get_order_by_client_order_id error: {e}")

        return Trade.objects.filter(Q(external_order_id=client_order_id) | Q(external_order_id__in=target_uuids)).first()

    def cancel_order(
        self,
        order_id: str,
        user_secret: Optional[str] = None,
        portfolio: Optional[Portfolio] = None,
    ) -> bool:
        """
        Submits order cancellation request to broker and marks local Trade record CANCELLED.
        """
        port = portfolio or Portfolio.objects.filter(is_active=True).first()
        if not (port and port.snaptrade_user_id and port.snaptrade_account_id):
            logger.warning(
                "[TradingExecutor] Cannot cancel broker order %s without a connected account.",
                order_id,
            )
            return False

        user_secret = user_secret or port.snaptrade_user_secret
        try:
            self.snaptrade.trading.cancel_order(
                user_id=port.snaptrade_user_id,
                user_secret=user_secret,
                account_id=port.snaptrade_account_id,
                brokerage_order_id=order_id,
            )
        except Exception as e:
            # Do not mark the local row CANCELLED when the broker did not
            # confirm; that would unlock the symbol for a duplicate order.
            logger.warning(f"[TradingExecutor] Failed to cancel broker order {order_id}: {e}")
            return False

        # Update local Trade only after the broker accepted the cancellation.
        from django.db.models import Q
        Trade.objects.filter(
            status__in=["PENDING", "SUBMITTED"]
        ).filter(
            Q(external_order_id=order_id) | Q(snaptrade_order_id=order_id)
        ).update(status="CANCELLED")
        logger.info(f"[TradingExecutor] Cancelled broker order {order_id}")
        return True


def get_trading_executor() -> TradingExecutor:
    return TradingExecutor()
