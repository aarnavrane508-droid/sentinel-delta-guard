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
    kind: str               # "entry" | "reduce" | "hedge" | "close" | "override"
    order_type: str = "market_order"
    limit_price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None

    @property
    def client_order_id(self) -> str:
        """Delta allows at most 32 characters for client_order_id."""
        return ("s" + self.intent_id.replace("_", ""))[:32]


def approve_legs(decision: Decision, max_contracts: int, order_type: str = "market_order",
                 limit_price: float | None = None, stop_loss: float | None = None,
                 take_profit: float | None = None) -> list[ApprovedOrder]:
    """Turn a decision into at most two orders: a reduce-only leg that closes an existing opposite
    position, then the guarded opening leg. Both use the trader's order type and limit price; the
    bracket (stop-loss / take-profit) attaches to the opening leg only."""
    if decision.action == "BLOCK" or decision.approved.size < 1:
        raise InvariantViolation("BLOCKED decision can never be sent (invariant c)")
    from .decide import intent_id_for
    total = min(decision.approved.size, decision.requested.size)
    reduce = min(decision.reduce_size, total)
    opening = min(total - reduce, max_contracts)
    base = intent_id_for(decision.account_id, decision.alert_id)
    legs: list[ApprovedOrder] = []
    if reduce > 0:
        legs.append(ApprovedOrder(base + "r", decision.account_id, decision.symbol, decision.approved.side,
                                  min(reduce, max_contracts), decision.approved.leverage, True, reduce, "reduce",
                                  order_type, limit_price))
    if opening > 0:
        legs.append(ApprovedOrder(base, decision.account_id, decision.symbol, decision.approved.side, opening,
                                  decision.approved.leverage, False, decision.requested.size - reduce, "entry",
                                  order_type, limit_price, stop_loss, take_profit))
    if sum(o.size for o in legs) > decision.requested.size:
        raise InvariantViolation("legs exceed requested size (invariant a)")
    for o in legs:
        assert_sendable(o)
    return legs


OVERRIDE_PHRASE = "OVERRIDE"


def approve_override(decision: Decision, max_contracts: int, acknowledgement: str, order_type: str = "market_order",
                     limit_price: float | None = None, stop_loss: float | None = None,
                     take_profit: float | None = None) -> list[ApprovedOrder]:
    """A trader's explicit override of a BLOCK / RESIZE: sends the ORIGINAL requested size and leverage.

    Still enforced: never above the requested size or the hard contract cap (invariant a), one alert ->
    one order (same intent id as the normal path, invariant d), and never for hard-safety blocks
    (duplicate/stale alert, missing data, kill switch, invalid or fat-finger input)."""
    from .explain import structured
    if acknowledgement.strip().upper() != OVERRIDE_PHRASE:
        raise InvariantViolation(f"override needs the typed acknowledgement '{OVERRIDE_PHRASE}'")
    info = structured(decision)
    if not info["can_override"]:
        raise InvariantViolation(info["override_reason"])
    import dataclasses as _dc
    full = _dc.replace(decision, action="RESIZE", approved=_dc.replace(decision.requested))
    legs = approve_legs(full, max_contracts, order_type, limit_price, stop_loss, take_profit)
    return [_dc.replace(o, kind="override") if o.kind == "entry" else o for o in legs]


def approve_entry(decision: Decision, max_contracts: int) -> ApprovedOrder:
    """The opening leg only (kept for callers that never hold positions)."""
    legs = [o for o in approve_legs(decision, max_contracts) if o.kind == "entry"]
    if not legs:
        raise InvariantViolation("decision has no opening leg")
    return legs[0]


def approve_close(account_id: str, symbol: str, position_size: int, intent_id: str, max_contracts: int) -> ApprovedOrder:
    """Reduce-only market order that flattens one instrument (never flips or grows it)."""
    if position_size == 0:
        raise InvariantViolation("no position to close")
    size = min(abs(position_size), max_contracts)
    order = ApprovedOrder(intent_id, account_id, symbol, "sell" if position_size > 0 else "buy", size, 1, True,
                          abs(position_size), "close")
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
    if order.kind in ("hedge", "reduce", "close") and not order.reduce_only:
        raise InvariantViolation("hedges, closes and reduce legs must be reduce-only (invariant b)")
    if order.order_type not in ("market_order", "limit_order"):
        raise InvariantViolation("unsupported order type")
    if order.order_type == "limit_order" and not (order.limit_price and order.limit_price > 0):
        raise InvariantViolation("limit order without a price")
    if order.side not in ("buy", "sell"):
        raise InvariantViolation("invalid side")
    if not order.intent_id:
        raise InvariantViolation("missing intent id (idempotency, invariant d)")
