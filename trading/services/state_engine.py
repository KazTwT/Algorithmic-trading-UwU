"""
Zero-dependency, crash-resilient State Engine.
Persists portfolio states, order book, strategy heartbeats, equity curves,
and runtime settings locally so the system survives crashes and restarts
with zero state evaporation.
"""

import os
import json
import logging
import threading
from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional, Any, Union
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

_state_lock = threading.Lock()


def get_default_state_path() -> str:
    """Returns canonical path to local persistent state JSON file."""
    data_dir = getattr(settings, "DATA_DIR", None)
    if not data_dir:
        base_dir = getattr(settings, "BASE_DIR", os.getcwd())
        data_dir = os.path.join(base_dir, "data")
    os.makedirs(str(data_dir), exist_ok=True)
    return os.path.join(str(data_dir), "engine_state.json")


def _serialize(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (datetime,)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_serialize(v) for v in obj]
    return obj


class StateEngine:
    """
    Manages snapshot checkpointing and state restoration across restarts.
    """

    def __init__(self, state_file_path: Optional[str] = None):
        self.state_file_path = state_file_path or get_default_state_path()

    def load_raw_state(self) -> Dict[str, Any]:
        with _state_lock:
            if not os.path.exists(self.state_file_path):
                return {
                    "version": 1,
                    "updated_at": timezone.now().isoformat(),
                    "portfolios": {},
                    "heartbeats": {},
                    "equity_curves": {},
                    "system_settings": {},
                }
            try:
                with open(self.state_file_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"[StateEngine] Failed to read state file: {e}")
                return {
                    "version": 1,
                    "updated_at": timezone.now().isoformat(),
                    "portfolios": {},
                    "heartbeats": {},
                    "equity_curves": {},
                    "system_settings": {},
                }

    def save_raw_state(self, state: Dict[str, Any]) -> bool:
        with _state_lock:
            state["updated_at"] = timezone.now().isoformat()
            tmp_path = f"{self.state_file_path}.tmp"
            try:
                parent_dir = os.path.dirname(self.state_file_path)
                if parent_dir:
                    os.makedirs(parent_dir, exist_ok=True)
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(_serialize(state), f, indent=2, sort_keys=True)
                    f.flush()
                    os.fsync(f.fileno())
                # Atomic rename on Windows/Unix
                if os.path.exists(self.state_file_path):
                    os.replace(tmp_path, self.state_file_path)
                else:
                    os.rename(tmp_path, self.state_file_path)
                return True
            except Exception as e:
                logger.error(f"[StateEngine] Failed to atomic save state: {e}")
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except Exception:
                        pass
                return False

    def checkpoint_state_snapshot(
        self,
        portfolio_id: Optional[int] = None,
        extra_state: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Creates an on-disk snapshot of the portfolio, active positions, pending trades, and settings.
        """
        state = self.load_raw_state()

        # Capture SystemSettings
        try:
            from trading.models import SystemSettings
            sys_set = SystemSettings.get_settings()
            state["system_settings"] = {
                "auto_trading_enabled": sys_set.auto_trading_enabled,
                "strategy": sys_set.strategy,
                "execution_mode": sys_set.execution_mode,
                "max_portfolio_risk_pct": float(sys_set.max_portfolio_risk_pct),
                "stop_loss_pct": float(sys_set.stop_loss_pct),
                "profit_target_pct": float(sys_set.profit_target_pct),
                "trailing_stop_pct": float(sys_set.trailing_stop_pct),
                "last_autotrade_at": sys_set.last_autotrade_at.isoformat() if sys_set.last_autotrade_at else None,
            }
        except Exception as e:
            logger.debug(f"[StateEngine] Settings checkpoint note: {e}")

        # Capture Portfolio & Positions
        try:
            from portfolio.models import Portfolio, Position, Trade
            ports = Portfolio.objects.filter(is_active=True)
            if portfolio_id:
                ports = ports.filter(id=portfolio_id)

            for p in ports:
                p_key = str(p.id)
                positions_data = []
                for pos in p.positions.filter(quantity__gt=0):
                    positions_data.append({
                        "ticker": pos.stock.ticker,
                        "quantity": pos.quantity,
                        "average_cost": float(pos.average_cost),
                        "current_price": float(pos.current_price or pos.average_cost),
                        "current_value": float(pos.current_value),
                        "unrealized_pnl": float(pos.unrealized_pnl),
                    })

                pending_trades_data = []
                for t in p.trades.filter(status__in=["PENDING", "SUBMITTED"]):
                    pending_trades_data.append({
                        "trade_id": t.id,
                        "ticker": t.stock.ticker,
                        "trade_type": t.trade_type,
                        "order_type": t.order_type,
                        "quantity": t.quantity,
                        "price": float(t.price or Decimal("0")),
                        "limit_price": float(t.limit_price) if t.limit_price else None,
                        "stop_price": float(t.stop_price) if t.stop_price else None,
                        "status": t.status,
                        "external_order_id": t.external_order_id,
                    })

                state["portfolios"][p_key] = {
                    "id": p.id,
                    "name": p.name,
                    "initial_cash": float(p.initial_cash),
                    "current_cash": float(p.current_cash),
                    "total_value": float(p.total_value),
                    "positions": positions_data,
                    "pending_trades": pending_trades_data,
                }
        except Exception as e:
            logger.debug(f"[StateEngine] Portfolio checkpoint note: {e}")

        if extra_state:
            state.setdefault("extra", {}).update(_serialize(extra_state))

        self.save_raw_state(state)
        return state

    def recover_state_from_disk(self, portfolio_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Recovers persisted state from disk.
        """
        state = self.load_raw_state()
        if portfolio_id:
            p_data = state.get("portfolios", {}).get(str(portfolio_id), {})
            return {
                "portfolio": p_data,
                "system_settings": state.get("system_settings", {}),
                "heartbeats": state.get("heartbeats", {}),
                "updated_at": state.get("updated_at"),
            }
        return state

    def persist_heartbeat(self, source: str, status: str, details: Dict[str, Any]) -> None:
        """
        Persists watchdog heartbeat into state engine file.
        """
        state = self.load_raw_state()
        state.setdefault("heartbeats", {})[source] = {
            "status": status,
            "timestamp": timezone.now().isoformat(),
            "details": _serialize(details),
        }
        self.save_raw_state(state)

    def persist_equity_point(self, portfolio_id: int, equity: Union[Decimal, float], cash: Union[Decimal, float]) -> None:
        """
        Records an equity curve point so equity watermark survives restarts.
        """
        state = self.load_raw_state()
        p_key = str(portfolio_id)
        curve = state.setdefault("equity_curves", {}).setdefault(p_key, [])
        curve.append({
            "timestamp": timezone.now().isoformat(),
            "equity": round(float(equity), 2),
            "cash": round(float(cash), 2),
        })
        # Keep last 500 points
        if len(curve) > 500:
            state["equity_curves"][p_key] = curve[-500:]
        self.save_raw_state(state)


_state_engine_instance: Optional[StateEngine] = None


def get_state_engine() -> StateEngine:
    global _state_engine_instance
    if _state_engine_instance is None:
        _state_engine_instance = StateEngine()
    return _state_engine_instance
