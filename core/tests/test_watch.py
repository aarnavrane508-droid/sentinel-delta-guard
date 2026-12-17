"""Night Watch: decisions, reduce-only guarantees, past-only replay, real flash-crash night."""
from __future__ import annotations

import pandas as pd
import pytest

from sentinel_core.market import compute_regimes, find_scenarios
from sentinel_core.watch import WatchLimits, ewma_sigma_series, liquidation_price, replay_night, watch_step


def test_liquidation_price_both_sides():
    assert liquidation_price(100, 10, 1, 0.005) == pytest.approx(90.5)
    assert liquidation_price(100, 10, -1, 0.005) == pytest.approx(109.5)


def test_decisions_ladder():
    lim = WatchLimits(loss_budget_usd=100, min_liq_moves=2, horizon_h=8)
    calm = watch_step(10, 50_000, 0.002, 0.001, 40_000, lim)
    assert calm.action == "HOLD"
    hedge = watch_step(500, 50_000, 0.01, 0.001, 30_000, lim)
    assert hedge.action == "HEDGE" and 1 <= hedge.reduce_size <= 500
    # after the hedge, VaR fits the budget
    after = watch_step(500 - hedge.reduce_size, 50_000, 0.01, 0.001, 30_000, lim)
    assert after.var95_usd <= 100 + 1e-6
    stop = watch_step(10, 50_000, 0.01, 0.001, 49_000, lim)
    assert stop.action == "STOP" and 49_000 < stop.stop_price < 50_000            # between liq and mark, long
    short = watch_step(-10, 50_000, 0.01, 0.001, 51_000, lim)
    assert short.action == "STOP" and 50_000 < short.stop_price < 51_000
    assert watch_step(0, 50_000, 0.01, 0.001, None, lim).action == "NONE"


def test_limits_validated():
    with pytest.raises(ValueError):
        WatchLimits(loss_budget_usd=0)


@pytest.fixture(scope="module")
def crash(btc_df):
    fc = next(x for x in find_scenarios(btc_df, compute_regimes(btc_df)) if x["key"] == "flash_crash")
    return pd.Timestamp(fc["time"]) - pd.Timedelta(hours=24)


def test_real_crash_night_prevents_liquidation(btc_df, crash):
    r = replay_night(btc_df, crash, 1, 100, 5, 0.001, WatchLimits(loss_budget_usd=100), hours=24)
    assert r["without"]["liquidated"] is True
    assert r["with"]["liquidated"] is False and r["saved_usd"] > 0
    held = [e["held"] for e in r["timeline"] if "held" in e]
    assert held == sorted(held, reverse=True)                     # the position only ever shrinks (reduce-only)


def test_replay_is_past_only(btc_df, crash):
    """Changing prices AFTER the night must not change any decision inside it."""
    a = replay_night(btc_df, crash, 1, 100, 10, 0.001, WatchLimits(loss_budget_usd=100), hours=24)
    future = btc_df.copy()
    end = pd.Timestamp(a["end"])
    future.loc[future.index > end, ["open", "high", "low", "close"]] *= 3
    b = replay_night(future, crash, 1, 100, 10, 0.001, WatchLimits(loss_budget_usd=100), hours=24)
    assert a["timeline"] == b["timeline"] and a["with"] == b["with"]


def test_inputs_change_outcome(btc_df, crash):
    tight = replay_night(btc_df, crash, 1, 100, 5, 0.001, WatchLimits(loss_budget_usd=20), hours=24)
    loose = replay_night(btc_df, crash, 1, 100, 5, 0.001, WatchLimits(loss_budget_usd=5000), hours=24)
    assert tight["with"] != loose["with"]


def test_ewma_series_matches_length(btc_df):
    s = ewma_sigma_series(btc_df["close"], 0.94)
    assert len(s) == len(btc_df) and (s > 0).all()
