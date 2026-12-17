"""Position-aware decisions: flips, pure closes, stacking, brackets, fat-finger limits."""
from __future__ import annotations

import random

import pytest

from sentinel_core import GuardMode, approve_close, approve_legs, decide
from sentinel_core.safety import InvariantViolation

from .conftest import make_account, make_alert


@pytest.fixture()
def ctx(bundle, live_market, now):
    return bundle.track_record_as_of(now), live_market.snapshot("BTCUSD", now), now


def test_flip_closes_first_then_guards_new_exposure(ctx):
    track, snap, now = ctx
    d = decide(make_alert(now, side="sell", size=15, leverage=5), snap, track, make_account(open_position_contracts=10))
    assert d.reduce_size == 10 and d.existing_position == 10
    assert "POSITION_REDUCE" in d.reason_codes
    assert 10 <= d.approved.size <= 15
    legs = approve_legs(d, 1000)
    assert legs[0].kind == "reduce" and legs[0].reduce_only and legs[0].size == 10 and legs[0].side == "sell"
    assert sum(o.size for o in legs) == d.approved.size <= 15
    assert all(o.intent_id != legs[0].intent_id for o in legs[1:])


def test_pure_close_is_always_allowed_even_under_kill_switch(ctx):
    track, snap, now = ctx
    for ks in (False, True):
        d = decide(make_alert(now, alert_id=f"c{ks}", side="sell", size=6, leverage=50), snap, track,
                   make_account(open_position_contracts=10, equity_usd=10), kill_switch=ks)
        assert d.action == "ALLOW" and d.approved.size == 6 and d.reduce_size == 6
        legs = approve_legs(d, 1000)
        assert len(legs) == 1 and legs[0].reduce_only


def test_kill_switch_blocks_new_exposure_but_allows_closing(ctx):
    track, snap, now = ctx
    d = decide(make_alert(now, side="buy", size=8), snap, track, make_account(open_position_contracts=-3), kill_switch=True)
    assert d.action == "RESIZE" and d.approved.size == 3 and d.reduce_size == 3
    assert decide(make_alert(now, alert_id="k2", size=8), snap, track, make_account(), kill_switch=True).action == "BLOCK"


def test_duplicate_never_closes_or_opens(ctx):
    track, snap, now = ctx
    acct = make_account(open_position_contracts=10, recent_alert_ids=frozenset({"dup"}))
    d = decide(make_alert(now, alert_id="dup", side="sell", size=5), snap, track, acct)
    assert d.action == "BLOCK" and d.approved.size == 0 and d.reduce_size == 0


def test_same_side_position_counts_against_risk_budget(ctx):
    track, snap, now = ctx
    flat = decide(make_alert(now, alert_id="f", size=50, leverage=2), snap, track, make_account(), mode=GuardMode.OBSERVE)
    held = decide(make_alert(now, alert_id="h", size=50, leverage=2), snap, track,
                  make_account(open_position_contracts=40), mode=GuardMode.OBSERVE)
    cap = lambda d: next(c for c in d.checks if c.id == "risk").numbers["cap"]  # noqa: E731
    assert cap(held) == max(0, cap(flat) - 40)


def test_stop_loss_defines_risk_distance(ctx):
    track, snap, now = ctx
    px = snap.price
    tight = decide(make_alert(now, alert_id="t", size=50, stop_loss=px * 0.995), snap, track, make_account(), mode=GuardMode.OBSERVE)
    wide = decide(make_alert(now, alert_id="w", size=50, stop_loss=px * 0.95), snap, track, make_account(), mode=GuardMode.OBSERVE)
    cap = lambda d: next(c for c in d.checks if c.id == "risk").numbers["cap"]  # noqa: E731
    assert cap(tight) > cap(wide)


def test_wrong_side_bracket_and_fat_finger_are_blocked(ctx):
    track, snap, now = ctx
    px = snap.price
    d1 = decide(make_alert(now, alert_id="b1", side="buy", stop_loss=px * 1.01), snap, track, make_account())
    assert d1.action == "BLOCK" and "BRACKET_INVALID" in d1.reason_codes
    d2 = decide(make_alert(now, alert_id="b2", side="sell", take_profit=px * 1.01), snap, track, make_account())
    assert "BRACKET_INVALID" in d2.reason_codes
    d3 = decide(make_alert(now, alert_id="b3", order_type="limit_order", limit_price=px * 1.3), snap, track, make_account())
    assert d3.action == "BLOCK" and "PRICE_FAT_FINGER" in d3.reason_codes


def test_close_order_is_reduce_only_and_opposite():
    o = approve_close("a", "BTCUSD", -7, "c_1", 1000)
    assert o.side == "buy" and o.size == 7 and o.reduce_only
    with pytest.raises(InvariantViolation):
        approve_close("a", "BTCUSD", 0, "c_2", 1000)


def test_position_fuzz_invariants(ctx):
    track, snap, now = ctx
    rng = random.Random(9)
    for i in range(1500):
        pos = rng.randint(-300, 300)
        a = make_alert(now, alert_id=f"p{i}", side=rng.choice(["buy", "sell"]), size=rng.randint(1, 400),
                       leverage=rng.randint(1, 100))
        d = decide(a, snap, track, make_account(open_position_contracts=pos, equity_usd=rng.uniform(50, 1e5)),
                   mode=rng.choice(list(GuardMode)), kill_switch=rng.random() < 0.2)
        assert 0 <= d.approved.size <= d.requested.size
        assert 0 <= d.reduce_size <= min(abs(pos), d.approved.size)
        if d.reduce_size:
            assert pos * (1 if a.side == "buy" else -1) < 0
        if d.action != "BLOCK":
            legs = approve_legs(d, 10_000)
            assert sum(o.size for o in legs) == d.approved.size
            assert all(o.reduce_only for o in legs if o.kind == "reduce")


def test_limit_order_reduce_leg_keeps_limit_price(ctx):
    track, snap, now = ctx
    px = round(snap.price * 1.01, 1)
    d = decide(make_alert(now, alert_id="lim", side="sell", size=5, order_type="limit_order", limit_price=px), snap, track,
               make_account(open_position_contracts=3), mode=GuardMode.OBSERVE)
    legs = approve_legs(d, 1000, "limit_order", px, None, None)
    assert legs[0].kind == "reduce" and legs[0].order_type == "limit_order" and legs[0].limit_price == px
    assert legs[0].stop_loss is None
