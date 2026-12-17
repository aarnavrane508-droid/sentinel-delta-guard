"""The four hard invariants, tested at the decision layer AND at the order gateway."""
from __future__ import annotations

import random

import pytest

from sentinel_core import (
    GuardMode, InvariantViolation, OrderExecutor, Position, approve_entry, approve_hedge, assess_position, decide,
)
from sentinel_core.safety import ApprovedOrder, assert_sendable
from sentinel_core.testing import FakeExchange, MemoryDecisionStore

from .conftest import make_account, make_alert


def test_a_never_larger_than_requested_fuzz(bundle, live_market, now):
    """(a) Over 2,000 random alerts in every mode and volatility, approved size <= requested."""
    rng = random.Random(42)
    track = bundle.track_record_as_of(now)
    for i in range(2000):
        vm = rng.choice([0.5, 1, 2, 3])
        snap = live_market.snapshot("BTCUSD", now, vm)
        a = make_alert(now, alert_id=f"f{i}", size=rng.randint(1, 5000), leverage=rng.randint(1, 200),
                       side=rng.choice(["buy", "sell"]))
        acct = make_account(equity_usd=rng.uniform(50, 1e6), risk_pct=rng.uniform(0.1, 20),
                            max_slippage_bps=rng.uniform(0.5, 50))
        d = decide(a, snap, track, acct, mode=rng.choice(list(GuardMode)))
        assert 0 <= d.approved.size <= d.requested.size
        assert d.approved.leverage <= d.requested.leverage
        if d.action == "BLOCK":
            assert d.approved.size == 0


def test_b_hedges_always_reduce_only(bundle, live_market, now):
    snap = live_market.snapshot("BTCUSD", now)
    rets = live_market.hourly_returns("BTCUSD")
    for size in (500, -500, 3000, -1):
        plan = assess_position(Position("acct", "BTCUSD", size, risk_budget_usd=5.0), snap, rets)
        if plan.hedge:
            assert plan.hedge.reduce_only is True
            assert plan.hedge.size <= abs(size)
            assert plan.hedge.side == ("sell" if size > 0 else "buy")
            order = approve_hedge(plan, "p_1", 10_000)
            assert order.reduce_only and order.kind == "hedge"


def test_b_gateway_refuses_non_reduce_only_hedge():
    bad = ApprovedOrder("p_x", "acct", "BTCUSD", "sell", 5, 1, False, 10, "hedge")
    with pytest.raises(InvariantViolation):
        assert_sendable(bad)


def test_c_block_never_reaches_exchange(bundle, live_market, now):
    ex, store = FakeExchange(), MemoryDecisionStore()
    snap = live_market.snapshot("BTCUSD", now)
    d = decide(make_alert(now), snap, bundle.track_record_as_of(now), make_account(), kill_switch=True)
    assert d.action == "BLOCK" and d.approved.size == 0
    with pytest.raises(InvariantViolation):
        approve_entry(d, 1000)
    assert ex.sent == [] and store.intents == {}


def test_c_gateway_refuses_zero_and_oversize():
    for o in (ApprovedOrder("i", "a", "BTCUSD", "buy", 0, 5, False, 10, "entry"),
              ApprovedOrder("i", "a", "BTCUSD", "buy", 11, 5, False, 10, "entry")):
        with pytest.raises(InvariantViolation):
            assert_sendable(o)
    ex = FakeExchange()
    with pytest.raises(InvariantViolation):
        ex.send(ApprovedOrder("i", "a", "BTCUSD", "buy", 11, 5, False, 10, "entry"))
    assert ex.sent == []


def test_d_same_alert_never_two_orders(bundle, live_market, now):
    """Retried webhook: the second evaluation is a hard BLOCK, and even if someone tries to send the
    first decision twice, the intent claim lets only one order through."""
    ex, store = FakeExchange(), MemoryDecisionStore()
    snap = live_market.snapshot("BTCUSD", now)
    track = bundle.track_record_as_of(now)
    a1 = make_alert(now, alert_id="tv-123", size=1, leverage=2)
    d1 = decide(a1, snap, track, make_account(), mode=GuardMode.OBSERVE)
    store.save_decision(d1, {})
    exe = OrderExecutor(ex, store)
    r1 = exe.execute(approve_entry(d1, 1000))
    r2 = exe.execute(approve_entry(d1, 1000))
    assert r1["status"] == "filled" and r2["status"] == "duplicate"
    assert len(ex.sent) == 1
    # webhook retry of the same alert id -> duplicate BLOCK, regardless of mode
    a2 = make_alert(now + 5, alert_id="tv-123", received_time=now + 5, trigger_time=now + 5)
    acct = make_account(recent_alert_ids=store.recent_alert_ids("acct", 0))
    for mode in GuardMode:
        d2 = decide(a2, snap, track, acct, mode=mode)
        assert d2.action == "BLOCK" and "ALERT_DUPLICATE" in d2.reason_codes


def test_executor_records_failure_and_reconciles(bundle, live_market, now):
    ex, store = FakeExchange(fail_next=True), MemoryDecisionStore()
    snap = live_market.snapshot("BTCUSD", now)
    d = decide(make_alert(now, size=1, leverage=2), snap, bundle.track_record_as_of(now), make_account(),
               mode=GuardMode.OBSERVE)
    r = OrderExecutor(ex, store).execute(approve_entry(d, 1000))
    assert r["status"] == "error" and ex.sent == []     # never assume success
    r2 = OrderExecutor(ex, store).execute(approve_entry(d, 1000))
    assert r2["status"] == "duplicate"                  # failed intent is not silently re-sent


def test_reduce_only_cannot_flip_position():
    ex = FakeExchange(positions={"BTCUSD": 10})
    res = ex.send(ApprovedOrder("p", "a", "BTCUSD", "sell", 10, 1, True, 10, "hedge"))
    assert res["status"] == "filled" and ex.positions["BTCUSD"] == 0
    res = ex.send(ApprovedOrder("p2", "a", "BTCUSD", "sell", 5, 1, True, 10, "hedge"))
    assert res["status"] == "rejected"
