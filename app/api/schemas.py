"""Typed request models for /api/v1. Every input is bounded and validated."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Symbol = Literal["BTCUSD", "ETHUSD"]
StrategyKey = Literal["ema_21_55", "ema_50_200", "donchian_48", "supertrend_10_3"]
Mode = Literal["off", "observe", "resize_only", "full"]
Lang = Literal["en", "hi", "hinglish"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContractIn(Strict):
    symbol: Symbol = "BTCUSD"
    strategy: StrategyKey = "ema_21_55"


class CheckIn(Strict):
    symbol: Symbol = "BTCUSD"
    strategy: StrategyKey = "ema_21_55"
    side: Literal["buy", "sell"] = "buy"
    size: int = Field(10, ge=1, le=100_000)
    leverage: int = Field(10, ge=1, le=200)
    equity_usd: float = Field(1000, gt=0, le=10_000_000)
    risk_pct: float = Field(1.0, gt=0, le=100)
    max_slippage_bps: float = Field(10, gt=0, le=500)
    mode: Mode = "full"
    vol_multiplier: float = Field(1.0, ge=0.25, le=5.0)
    scenario: str = Field("live", max_length=40)
    alert_id: str | None = Field(None, max_length=64, pattern=r"^[A-Za-z0-9_.:\-]+$")
    alert_age_s: float = Field(0, ge=0, le=86_400)
    order_type: Literal["market_order", "limit_order"] = "market_order"
    limit_price: float | None = Field(None, gt=0, le=10_000_000)
    stop_loss: float | None = Field(None, gt=0, le=10_000_000)
    take_profit: float | None = Field(None, gt=0, le=10_000_000)


class ExecuteIn(Strict):
    decision_id: str = Field(..., max_length=40, pattern=r"^d_[0-9a-f]{16}$")


class ProtectIn(Strict):
    symbol: Symbol = "BTCUSD"
    size: int = Field(200, ge=-100_000, le=100_000)
    horizon_hours: float = Field(24, gt=0, le=168)
    risk_budget_usd: float = Field(100, gt=0, le=10_000_000)
    liquidation_price: float | None = Field(None, gt=0)
    entry_price: float | None = Field(None, gt=0)
    scenario: str = Field("live", max_length=40)
    vol_multiplier: float = Field(1.0, ge=0.25, le=5.0)
    use_live_position: bool = False


class HedgeIn(Strict):
    plan_id: str = Field(..., max_length=40, pattern=r"^p_[0-9a-f]{16}$")


class ValueIn(Strict):
    n_users: int = Field(750, ge=50, le=5000)
    start_capital: float = Field(1000, ge=50, le=1_000_000)
    exposure: float = Field(3.0, gt=0, le=50)
    churn_loss_pct: float = Field(50, ge=5, le=95)
    harsh_churn_pct: float = Field(30, ge=5, le=95)
    fee_rate_pct: float = Field(0.05, ge=0, le=1)
    bot_users: int = Field(10_000, ge=1, le=10_000_000)
    seed: int = Field(7, ge=0, le=1_000_000)


class ReplayIn(Strict):
    symbol: Symbol = "BTCUSD"
    strategy: StrategyKey = "ema_21_55"
    notional_usd: float = Field(3000, gt=0, le=10_000_000)


class ExplainIn(Strict):
    decision_id: str = Field(..., max_length=40, pattern=r"^d_[0-9a-f]{16}$")
    lang: Lang = "en"
    question: str | None = Field(None, max_length=500)


class ControlsIn(Strict):
    kill_switch: bool | None = None
    webhook_mode: Mode | None = None


class ChaosIn(Strict):
    scenario: str = Field("live", max_length=40)


class ClosePositionIn(Strict):
    symbol: Symbol = "BTCUSD"


class CancelIn(Strict):
    symbol: Symbol = "BTCUSD"
    order_id: int = Field(..., gt=0)


class SimulateWebhookIn(Strict):
    """A TradingView alert body, sent through the exact webhook handler (no token needed from the UI)."""
    symbol: str = Field("BTCUSD.P", max_length=20)
    side: Literal["buy", "sell"] = "buy"
    qty: int = Field(1, ge=1, le=100_000)
    strategy: StrategyKey = "ema_21_55"
    leverage: int = Field(5, ge=1, le=200)
    order_type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(None, gt=0)
    stop_loss: float | None = Field(None, gt=0)
    take_profit: float | None = Field(None, gt=0)
    equity_usd: float = Field(1000, gt=0)
    risk_pct: float = Field(1, gt=0, le=100)
    mode: Mode | None = None
    execute: bool = False


class PositionBracketIn(Strict):
    symbol: Symbol = "BTCUSD"
    stop_loss: float | None = Field(None, gt=0)
    take_profit: float | None = Field(None, gt=0)


class OverrideIn(Strict):
    decision_id: str = Field(..., max_length=40, pattern=r"^d_[0-9a-f]{16}$")
    acknowledgement: str = Field(..., max_length=20)
    reason: str = Field("", max_length=300)


class WatchConfigIn(Strict):
    enabled: bool | None = None
    mode: Literal["alert", "prepare", "auto"] | None = None
    loss_budget_usd: float | None = Field(None, gt=0, le=10_000_000)
    min_liq_moves: float | None = Field(None, ge=0.5, le=10)
    horizon_h: float | None = Field(None, ge=1, le=48)


class WatchActIn(Strict):
    action_id: str = Field(..., max_length=20, pattern=r"^w_[0-9a-f]{12}$")


class WatchReplayIn(Strict):
    symbol: Symbol = "BTCUSD"
    start: str = Field(..., max_length=40)
    side: Literal["long", "short"] = "long"
    size: int = Field(100, ge=1, le=100_000)
    leverage: float = Field(10, ge=1, le=100)
    loss_budget_usd: float = Field(100, gt=0, le=10_000_000)
    min_liq_moves: float = Field(2.0, ge=0.5, le=10)
    hours: int = Field(24, ge=2, le=72)
