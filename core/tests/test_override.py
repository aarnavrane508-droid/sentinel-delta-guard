"""Trader override of a Sentinel BLOCK/RESIZE: explicit, logged, bounded, never for safety blocks."""
from __future__ import annotations

import pytest

from sentinel_core import GuardMode, InvariantViolation, approve_legs, approve_override, decide, structured
from sentinel_core.testing import FakeExchange, MemoryDecisionStore
from sentinel_core.guard import OrderExecutor

from .conftest import make_account, make_alert


@pytest.fixture()
def ctx(bundle, live_market, now):
    return bundle.track_record_as_of(now), live_market.snapshot("BTCUSD", now), now


def risky(ctx, mode=GuardMode.FULL):
    track, snap, now = ctx
    return decide(make_alert(now, size=400, leverage=100), snap, track, make_account(equity_usd=500), mode=mode)


def test_structured_reasons_for_rejection(ctx):
    d = risky(ctx)
    s = structured(d)
    assert s["verdict"] in ("BLOCK", "RESIZE") and s["failed"] and s["fixes"]
    assert all({"check", "code", "value", "limit", "effect", "why"} <= set(f) for f in s["failed"])
    assert s["can_override"] is True and s["override_risks"]


def test_structured_reasons_for_approval(ctx):
    track, snap, now = ctx
    d = decide(make_alert(now, alert_id="ok", size=1, leverage=2), snap, track, make_account(), mode=GuardMode.OBSERVE)
    s = structured(d)
    assert s["verdict"] == "ALLOW" and s["can_override"] is False and s["passed"]


def test_override_needs_typed_acknowledgement(ctx):
    d = risky(ctx)
    with pytest.raises(InvariantViolation):
        approve_override(d, 1000, "yes")
    legs = approve_override(d, 1000, "override")
    assert sum(o.size for o in legs) == d.requested.size and legs[-1].kind == "override"
    assert all(o.size <= o.requested_size for o in legs)


def test_override_respects_hard_cap(ctx):
    d = risky(ctx)
    legs = approve_override(d, 50, "OVERRIDE")
    assert sum(o.size for o in legs) <= 50


def test_safety_blocks_cannot_be_overridden(ctx):
    track, snap, now = ctx
    dup = decide(make_alert(now, alert_id="dup", size=5), snap, track, make_account(recent_alert_ids=frozenset({"dup"})))
    stale = decide(make_alert(now, alert_id="st", size=5, trigger_time=now - 900), snap, track, make_account())
    kill = decide(make_alert(now, alert_id="ks", size=5), snap, track, make_account(), kill_switch=True)
    fat = decide(make_alert(now, alert_id="ff", size=5, order_type="limit_order", limit_price=snap.price * 1.5), snap, track,
                 make_account())
    for d in (dup, stale, kill, fat):
        assert structured(d)["can_override"] is False
        with pytest.raises(InvariantViolation):
            approve_override(d, 1000, "OVERRIDE")


def test_override_shares_the_alert_intent_so_never_two_orders(ctx):
    d = risky(ctx, GuardMode.RESIZE_ONLY)
    store, ex = MemoryDecisionStore(), FakeExchange()
    exe = OrderExecutor(ex, store)
    assert exe.execute(approve_legs(d, 1000)[0])["status"] == "filled"           # resized order sent first
    r = exe.execute(approve_override(d, 1000, "OVERRIDE")[-1])                   # then an override attempt
    assert r["status"] == "duplicate" and len(ex.sent) == 1
