"""The pre-trade hook Delta's Trading Bot would call: ``PreTradeGuard.evaluate(order_intent)``.

It composes the ports, runs :func:`decide` under a timeout and FAILS CLOSED: any exception,
timeout, missing data or stale data produces a BLOCK with a reason code. ``OrderExecutor``
turns an approved decision into at most one exchange order (idempotent by intent id).
"""
from __future__ import annotations

import concurrent.futures as cf
from dataclasses import dataclass, field
from typing import Any

from .config import DEFAULT_CONFIG, SentinelConfig
from .decide import blocked, decide
from .ports import AccountProvider, Clock, DecisionStore, EventSink, MarketDataProvider, OrderGateway, TradeHistoryStore
from .safety import ApprovedOrder, InvariantViolation, assert_sendable
from .types import AccountState, Alert, Decision, GuardMode, to_dict

DUPLICATE_WINDOW_SECONDS = 7 * 24 * 3600


@dataclass
class OrderIntent:
    """What the bot wants to do, before Sentinel. Mirrors a TradingView alert plus tenant."""

    alert: Alert
    mode: GuardMode = GuardMode.FULL
    vol_multiplier: float = 1.0
    replay_time: str | None = None
    equity_override: float | None = None
    risk_pct: float | None = None
    max_slippage_bps: float | None = None
    open_position: int | None = None        # signed live position on this instrument, if known


@dataclass
class GuardVerdict:
    decision: Decision
    inputs: dict[str, Any] = field(default_factory=dict)

    @property
    def may_send(self) -> bool:
        return self.decision.action != "BLOCK" and self.decision.approved.size >= 1


class NullSink:
    def emit(self, event: str, payload: dict[str, Any]) -> None:  # pragma: no cover - trivial
        return None


class PreTradeGuard:
    def __init__(self, market: MarketDataProvider, history: TradeHistoryStore, accounts: AccountProvider,
                 store: DecisionStore, clock: Clock, config: SentinelConfig = DEFAULT_CONFIG,
                 sink: EventSink | None = None, timeout_s: float = 5.0) -> None:
        self.market, self.history, self.accounts, self.store, self.clock = market, history, accounts, store, clock
        self.config, self.sink, self.timeout_s = config, sink or NullSink(), timeout_s
        self._pool = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="sentinel-guard")

    def _gather_and_decide(self, intent: OrderIntent, kill_switch: bool) -> GuardVerdict:
        a = intent.alert
        snap = self.market.snapshot(a.symbol, a.received_time, intent.vol_multiplier, intent.replay_time)
        as_of = self._as_of(intent, snap)
        track = self.history.track_record(a.symbol, a.strategy, as_of)
        base = self.accounts.account_state(a.account_id)
        seen = self.store.recent_alert_ids(a.account_id, a.received_time - DUPLICATE_WINDOW_SECONDS)
        acct = AccountState(
            account_id=a.account_id,
            equity_usd=intent.equity_override if intent.equity_override is not None else base.equity_usd,
            risk_pct=intent.risk_pct if intent.risk_pct is not None else base.risk_pct,
            max_slippage_bps=intent.max_slippage_bps if intent.max_slippage_bps is not None else base.max_slippage_bps,
            recent_alert_ids=seen,
            open_position_contracts=intent.open_position if intent.open_position is not None else base.open_position_contracts,
        )
        d = decide(a, snap, track, acct, self.config, intent.mode, kill_switch)
        inputs = {"alert": to_dict(a), "market": to_dict(snap), "account": to_dict(acct) | {"recent_alert_ids": len(seen)},
                  "track_record": {"strategy": track.strategy, "n_trades": len(track.trades),
                                   "contract_mean": track.contract_mean, "contract_std": track.contract_std, "as_of": as_of},
                  "mode": intent.mode.value, "vol_multiplier": intent.vol_multiplier, "replay_time": intent.replay_time,
                  "config": self.config.to_dict()}
        return GuardVerdict(d, inputs)

    @staticmethod
    def _as_of(intent: OrderIntent, snap: Any) -> float:
        if intent.replay_time:
            import datetime as _dt
            return _dt.datetime.fromisoformat(intent.replay_time).timestamp()
        return intent.alert.received_time

    def evaluate(self, intent: OrderIntent, kill_switch: bool = False) -> GuardVerdict:
        """Fail-closed evaluation with a hard timeout. Always returns a verdict, never raises."""
        a = intent.alert
        try:
            fut = self._pool.submit(self._gather_and_decide, intent, kill_switch)
            verdict = fut.result(timeout=self.timeout_s)
        except cf.TimeoutError:
            verdict = GuardVerdict(blocked(a, "GUARD_TIMEOUT", f"Guard exceeded {self.timeout_s:g}s.", self.config, mode=intent.mode))
        except Exception as e:  # noqa: BLE001 - fail closed on anything
            verdict = GuardVerdict(blocked(a, "DATA_UNAVAILABLE", f"Live data failed: {type(e).__name__}: {str(e)[:160]}",
                                           self.config, mode=intent.mode), {"error": str(e)[:300]})
        self.store.save_decision(verdict.decision, verdict.inputs)
        self.sink.emit("decision.made", {"decision_id": verdict.decision.decision_id, "action": verdict.decision.action,
                                         "computed_action": verdict.decision.computed_action,
                                         "reason_codes": verdict.decision.reason_codes, "account_id": a.account_id})
        if verdict.decision.action == "BLOCK":
            self.sink.emit("order.blocked", {"decision_id": verdict.decision.decision_id})
        elif verdict.decision.action == "RESIZE":
            self.sink.emit("order.resized", {"decision_id": verdict.decision.decision_id,
                                             "from": verdict.decision.requested.size, "to": verdict.decision.approved.size})
        return verdict


class OrderExecutor:
    """Sends an ApprovedOrder at most once (claim-then-send) and records the exchange result."""

    def __init__(self, gateway: OrderGateway, store: DecisionStore, sink: EventSink | None = None) -> None:
        self.gateway, self.store, self.sink = gateway, store, sink or NullSink()

    def execute(self, order: ApprovedOrder) -> dict[str, Any]:
        assert_sendable(order)
        if not self.store.claim_intent(order.intent_id, {"order": to_dict(order)}):
            existing = self.store.get_order(order.intent_id)
            return {"status": "duplicate", "idempotent": True, "previous": existing}
        try:
            result = self.gateway.send(order)
        except InvariantViolation:
            raise
        except Exception as e:  # noqa: BLE001 - record and surface; never assume success
            # Reconcile: the request may have reached the exchange even though we saw an error.
            found = None
            try:
                found = self.gateway.lookup(order)
            except Exception:  # noqa: BLE001
                found = None
            result = {"status": "reconciled" if found else "error", "error": str(e)[:300], "exchange_order": found}
        self.store.record_order(order.intent_id, result)
        self.sink.emit("order.sent" if result.get("status") not in ("error",) else "order.failed",
                       {"intent_id": order.intent_id, "kind": order.kind, "size": order.size, "status": result.get("status")})
        return result
