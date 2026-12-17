"""Ports (interfaces). Delta's internal services, our Delta REST client, SQLite, or in-memory
fakes are all just implementations. The core never imports an adapter."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from .safety import ApprovedOrder
from .types import AccountState, Decision, MarketSnapshot, Position, TrackRecord


@runtime_checkable
class Clock(Protocol):
    def now(self) -> float: ...


@runtime_checkable
class MarketDataProvider(Protocol):
    def snapshot(self, symbol: str, now: float, vol_multiplier: float = 1.0,
                 replay_time: str | None = None) -> MarketSnapshot: ...

    def hourly_returns(self, symbol: str, replay_time: str | None = None, n: int = 720) -> Sequence[float]: ...


@runtime_checkable
class TradeHistoryStore(Protocol):
    def track_record(self, symbol: str, strategy: str, as_of: float) -> TrackRecord: ...


@runtime_checkable
class AccountProvider(Protocol):
    def account_state(self, account_id: str) -> AccountState: ...

    def positions(self, account_id: str) -> list[Position]: ...


@runtime_checkable
class OrderGateway(Protocol):
    """Implementations MUST call ``safety.assert_sendable(order)`` before sending."""

    def send(self, order: ApprovedOrder) -> dict[str, Any]: ...

    def lookup(self, order: ApprovedOrder) -> dict[str, Any] | None: ...


@runtime_checkable
class DecisionStore(Protocol):
    def recent_alert_ids(self, account_id: str, since: float) -> frozenset[str]: ...

    def save_decision(self, decision: Decision, inputs: dict[str, Any]) -> None: ...

    def claim_intent(self, intent_id: str, payload: dict[str, Any]) -> bool:
        """Atomically mark an order intent as being sent. False if it was already claimed."""
        ...

    def record_order(self, intent_id: str, result: dict[str, Any]) -> None: ...

    def get_order(self, intent_id: str) -> dict[str, Any] | None: ...


@runtime_checkable
class Explainer(Protocol):
    def explain(self, facts: dict[str, Any], lang: str, question: str | None = None) -> tuple[str, str]:
        """Return (text, source) where source is 'model-written' or 'rule-based'."""
        ...


@runtime_checkable
class EventSink(Protocol):
    def emit(self, event: str, payload: dict[str, Any]) -> None: ...
