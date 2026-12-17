"""Order-path safety: the ONLY way to turn a decision into something an OrderGateway will send.

:func:`approve_entry` and :func:`approve_hedge` build an :class:`ApprovedOrder`; gateways must
call :func:`assert_sendable` immediately before sending. Together they enforce the four hard
invariants at the lowest layer that can send an order, regardless of what the caller does.
"""
from __future__ import annotations

from dataclasses import dataclass

from .types import Decision, ProtectionPlan


class InvariantViolation(RuntimeError):
    """Raised when an order would break a hard invariant. Never caught silently."""


@dataclass(frozen=True)
class ApprovedOrder:
    intent_id: str          # idempotency key (decision id / plan id); one intent -> at most one order
    account_id: str
    symbol: str
    side: str
    size: int
    leverage: int
    reduce_only: bool
    requested_size: int     # the size the alert asked for (or the position size for hedges)
    kind: str               # "entry" | "hedge"

    @property
    def client_order_id(self) -> str:
        """Delta allows at most 32 characters for client_order_id."""
        return ("s" + self.intent_id.replace("_", ""))[:32]


def approve_entry(decision: Decision, max_contracts: int) -> ApprovedOrder:
    if decision.action == "BLOCK" or decision.approved.size < 1:
        raise InvariantViolation("BLOCKED decision can never be sent (invariant c)")
    size = min(decision.approved.size, decision.requested.size, max_contracts)
    from .decide import intent_id_for
    order = ApprovedOrder(intent_id_for(decision.account_id, decision.alert_id), decision.account_id, decision.symbol, decision.approved.side, size,
                          decision.approved.leverage, False, decision.requested.size, "entry")
    assert_sendable(order)
    return order


def approve_hedge(plan: ProtectionPlan, plan_id: str, max_contracts: int) -> ApprovedOrder:
    if plan.action != "HEDGE" or plan.hedge is None or plan.hedge.size < 1:
        raise InvariantViolation("no hedge to send")
    size = min(plan.hedge.size, abs(plan.position_size), max_contracts)
    order = ApprovedOrder(plan_id, plan.account_id, plan.symbol, plan.hedge.side, size, 1, True,
                          abs(plan.position_size), "hedge")
    assert_sendable(order)
    return order


def assert_sendable(order: ApprovedOrder) -> None:
    """Re-check every invariant right before the wire. Raises InvariantViolation."""
    if order.size < 1:
        raise InvariantViolation("size must be >= 1 (a BLOCK is never sent)")
    if order.size > order.requested_size:
        raise InvariantViolation("order larger than requested (invariant a)")
    if order.kind == "hedge" and not order.reduce_only:
        raise InvariantViolation("hedges must be reduce-only (invariant b)")
    if order.side not in ("buy", "sell"):
        raise InvariantViolation("invalid side")
    if not order.intent_id:
        raise InvariantViolation("missing intent id (idempotency, invariant d)")
