"""sentinel_core: framework-free pre-trade risk guard and strategy-health engine.

Public API (JSON-serialisable dataclasses in and out, no I/O, no clock, no global state):

    decide(alert, market_snapshot, track_record, account_state, config) -> Decision
    assess_position(position, market_snapshot, hourly_returns, config) -> ProtectionPlan
    build_contract(candles, strategy, symbol, config) -> ContractBundle (.contract = StrategyContract)
    replay(trades, contract_mean, contract_std, config) -> dict
    PreTradeGuard(...).evaluate(OrderIntent) -> GuardVerdict   (the integration hook; fails closed)
"""
from __future__ import annotations

from .config import DEFAULT_CONFIG, ConfigError, SentinelConfig
from .contract import ContractBundle, build_contract
from .decide import blocked, decide, decision_id_for, intent_id_for
from .explain import receipt, structured
from .guard import GuardVerdict, OrderExecutor, OrderIntent, PreTradeGuard
from .protect import assess_position
from .reasons import REASONS
from .replay import guard_multipliers, replay
from .safety import (
    ApprovedOrder, InvariantViolation, approve_close, approve_entry, approve_hedge, approve_legs, approve_override,
    assert_sendable,
)
from .strategies import STRATEGIES
from .types import (
    AccountState, Action, Alert, BookLevel, CheckResult, Decision, GuardMode, MarketSnapshot, OrderBook, OrderLeg,
    Position, ProtectionPlan, RegimeState, StrategyContract, TrackRecord, TradeRecord, to_dict,
)

__version__ = "1.0.0"

__all__ = [
    "DEFAULT_CONFIG", "REASONS", "STRATEGIES", "AccountState", "Action", "Alert", "ApprovedOrder", "BookLevel",
    "CheckResult", "ConfigError", "ContractBundle", "Decision", "GuardMode", "GuardVerdict", "InvariantViolation",
    "MarketSnapshot", "OrderBook", "OrderExecutor", "OrderIntent", "OrderLeg", "Position", "PreTradeGuard",
    "ProtectionPlan", "RegimeState", "SentinelConfig", "StrategyContract", "TrackRecord", "TradeRecord",
    "approve_close", "approve_entry", "approve_hedge", "approve_legs", "approve_override", "assert_sendable", "assess_position", "blocked", "build_contract", "decide",
    "decision_id_for", "intent_id_for", "guard_multipliers", "receipt", "replay", "structured", "to_dict", "__version__",
]
