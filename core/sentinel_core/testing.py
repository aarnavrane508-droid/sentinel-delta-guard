"""In-memory implementations of every port. Used by tests, by the swap test, and as the
reference for anyone writing a new adapter (e.g. against Delta's internal services)."""
from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd

from .contract import ContractBundle
from .market import regime_state
from .safety import ApprovedOrder, assert_sendable
from .types import AccountState, BookLevel, Decision, MarketSnapshot, OrderBook, Position, TrackRecord, to_dict


class FixedClock:
    def __init__(self, t: float) -> None:
        self.t = t

    def now(self) -> float:
        return self.t


class BundleMarket:
    """MarketDataProvider backed by contract bundles (historical candles + regimes).

    ``book``/``funding`` may be supplied to emulate live microstructure."""

    def __init__(self, bundles: dict[str, ContractBundle], contract_values: dict[str, float],
                 books: dict[str, OrderBook] | None = None, funding: dict[str, float] | None = None,
                 live: bool = False) -> None:
        self.bundles, self.cv, self.books, self.funding, self.live = bundles, contract_values, books or {}, funding or {}, live

    def snapshot(self, symbol: str, now: float, vol_multiplier: float = 1.0, replay_time: str | None = None) -> MarketSnapshot:
        b = self.bundles[symbol]
        ts = pd.Timestamp(replay_time) if replay_time else None
        reg = regime_state(b.regimes, ts, vol_multiplier)
        close = b.candles["close"] if ts is None else b.candles["close"].loc[:ts]
        is_replay = replay_time is not None or not self.live
        return MarketSnapshot(symbol, float(close.iloc[-1]), "replay close" if is_replay else "fixture mark",
                              self.cv[symbol], reg, None if is_replay else self.books.get(symbol),
                              None if is_replay else self.funding.get(symbol), data_time=now, is_replay=is_replay)

    def hourly_returns(self, symbol: str, replay_time: str | None = None, n: int = 720) -> Sequence[float]:
        c = self.bundles[symbol].candles["close"]
        if replay_time:
            c = c.loc[: pd.Timestamp(replay_time)]
        return [float(x) for x in np.log(c).diff().dropna().to_numpy()[-n:]]


class BundleHistory:
    def __init__(self, bundles: dict[tuple[str, str], ContractBundle]) -> None:
        self.bundles = bundles

    def track_record(self, symbol: str, strategy: str, as_of: float) -> TrackRecord:
        return self.bundles[(symbol, strategy)].track_record_as_of(as_of)


class StaticAccounts:
    def __init__(self, equity: float = 1000.0, risk_pct: float = 1.0, positions: list[Position] | None = None) -> None:
        self.equity, self.risk_pct, self._positions = equity, risk_pct, positions or []

    def account_state(self, account_id: str) -> AccountState:
        return AccountState(account_id, self.equity, self.risk_pct)

    def positions(self, account_id: str) -> list[Position]:
        return [p for p in self._positions if p.account_id == account_id]


class MemoryDecisionStore:
    def __init__(self) -> None:
        self.decisions: dict[str, dict[str, Any]] = {}
        self.alerts: dict[str, set[str]] = {}
        self.intents: dict[str, dict[str, Any]] = {}
        self.orders: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def recent_alert_ids(self, account_id: str, since: float) -> frozenset[str]:
        return frozenset(self.alerts.get(account_id, set()))

    def save_decision(self, decision: Decision, inputs: dict[str, Any]) -> None:
        with self._lock:
            self.decisions.setdefault(decision.decision_id, {"decision": to_dict(decision), "inputs": inputs})
            self.alerts.setdefault(decision.account_id, set()).add(decision.alert_id)

    def claim_intent(self, intent_id: str, payload: dict[str, Any]) -> bool:
        with self._lock:
            if intent_id in self.intents:
                return False
            self.intents[intent_id] = payload
            return True

    def record_order(self, intent_id: str, result: dict[str, Any]) -> None:
        self.orders[intent_id] = result

    def get_order(self, intent_id: str) -> dict[str, Any] | None:
        return self.orders.get(intent_id)


class FakeExchange:
    """OrderGateway that records orders and enforces the invariants like a real adapter must."""

    def __init__(self, positions: dict[str, int] | None = None, fail_next: bool = False) -> None:
        self.sent: list[ApprovedOrder] = []
        self.positions = positions or {}
        self.fail_next = fail_next

    def send(self, order: ApprovedOrder) -> dict[str, Any]:
        assert_sendable(order)
        if self.fail_next:
            self.fail_next = False
            raise ConnectionError("simulated network failure")
        if order.reduce_only:
            pos = self.positions.get(order.symbol, 0)
            closing = (pos > 0 and order.side == "sell") or (pos < 0 and order.side == "buy")
            if not closing or order.size > abs(pos):
                return {"status": "rejected", "error": "reduce_only would increase position"}
        self.sent.append(order)
        delta = order.size if order.side == "buy" else -order.size
        self.positions[order.symbol] = self.positions.get(order.symbol, 0) + delta
        return {"status": "filled", "order_id": len(self.sent), "client_order_id": order.client_order_id,
                "size": order.size, "side": order.side, "reduce_only": order.reduce_only}

    def lookup(self, order: ApprovedOrder) -> dict[str, Any] | None:
        for o in self.sent:
            if o.client_order_id == order.client_order_id:
                return {"client_order_id": o.client_order_id, "size": o.size}
        return None


def synthetic_book(mid: float, levels: int = 20, tick: float = 0.5, size: int = 2000) -> OrderBook:
    return OrderBook([BookLevel(mid - tick * (i + 1), size) for i in range(levels)],
                     [BookLevel(mid + tick * (i + 1), size) for i in range(levels)])
