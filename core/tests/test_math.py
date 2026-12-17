"""Unit tests for the statistical primitives and regime classification."""
from __future__ import annotations

import math
import time

import numpy as np
import pandas as pd
import pytest

from sentinel_core import GuardMode, SentinelConfig, decide, replay
from sentinel_core.config import ConfigError
from sentinel_core.market import compute_regimes
from sentinel_core.stats import (
    cell_expectancy, cusum_drift, edge_verdict, ewma_sigma, grade_strategy, max_size_within_slippage, shrink, var95,
    walk_book,
)
from sentinel_core.types import BookLevel, OrderBook

from .conftest import make_account, make_alert


def test_shrinkage_formula():
    assert shrink(0, 0.05, 0.01, 15) == pytest.approx(0.01)            # no data -> prior
    assert shrink(15, 0.05, 0.01, 15) == pytest.approx(0.03)           # equal weight
    assert shrink(10_000, 0.05, 0.01, 15) == pytest.approx(0.05, abs=1e-4)


def test_cell_expectancy_uses_only_given_cell():
    est = cell_expectancy([0.1, 0.1, -0.1, -0.1], [1, 1, 2, 2], 1, k=2)
    assert est.n_cell == 2 and est.cell_mean == pytest.approx(0.1)
    assert est.shrunk_mean == pytest.approx((2 * 0.1 + 2 * 0.0) / 4)


def test_edge_verdict_thresholds():
    assert edge_verdict(0.001, 0.01) == "allow"
    assert edge_verdict(-0.005, 0.01) == "resize"
    assert edge_verdict(-0.02, 0.01) == "block"


def test_cusum_alarm_ladder_and_recovery():
    bad = cusum_drift([-0.05] * 20, expected=0.0, sd=0.02, slack_sd=0.25, threshold_sd=4)
    assert bad.alarms >= 2 and bad.mode == 0.0
    ok = cusum_drift([0.0] * 20, expected=0.0, sd=0.02, slack_sd=0.25, threshold_sd=4)
    assert ok.alarms == 0 and ok.mode == 1.0 and ok.s == 0.0
    recover = cusum_drift([-0.05] * 6 + [0.05] * 20, 0.0, 0.02, 0.25, 4)
    assert recover.mode == 1.0


def test_ewma_and_var():
    rng = np.random.default_rng(1)
    r = list(rng.normal(0, 0.01, 5000))
    assert ewma_sigma(r, 0.94) == pytest.approx(0.01, rel=0.35)
    assert var95(10_000, 0.01, 24, 1.65) == pytest.approx(1.65 * 0.01 * math.sqrt(24) * 10_000)


def test_walk_book_slippage():
    book = OrderBook([BookLevel(99, 10)], [BookLevel(101, 10), BookLevel(102, 10)])
    bps, depth, avg = walk_book(book, "buy", 20)
    assert avg == pytest.approx(101.5) and depth == 20
    assert bps == pytest.approx((101.5 / 100 - 1) * 1e4)
    assert walk_book(book, "buy", 21)[0] is None                    # beyond visible book
    assert max_size_within_slippage(book, "buy", 100.0, 20) == 10   # 101 = 100 bps vs mid 100


def test_grade_is_honest():
    assert grade_strategy([-0.01, -0.012, -0.009, -0.011] * 50, 4)["grade"] == "F"
    assert grade_strategy([0.01, 0.012, 0.009, 0.011] * 50, 4)["grade"] == "A"


def test_regime_cutoffs_have_no_lookahead(btc_df):
    """Changing the FUTURE must not change past regime cells."""
    reg_full = compute_regimes(btc_df)
    cut = len(btc_df) - 2000
    future_shocked = btc_df.copy()
    future_shocked.iloc[cut:, :4] = future_shocked.iloc[cut:, :4] * np.linspace(1, 3, len(btc_df) - cut)[:, None]
    reg_shock = compute_regimes(future_shocked)
    past = slice(0, cut - 1)
    pd.testing.assert_series_equal(reg_full["cell"].iloc[past], reg_shock["cell"].iloc[past])
    pd.testing.assert_series_equal(reg_full["vol_q1"].iloc[past], reg_shock["vol_q1"].iloc[past])


def test_track_record_is_walk_forward(bundle, now):
    t = now - 200 * 86400
    tr = bundle.track_record_as_of(t)
    assert tr.trades and all(x.exit_time <= t for x in tr.trades)


def test_config_validation():
    with pytest.raises(ConfigError):
        SentinelConfig(ewma_lambda=1.5)
    with pytest.raises(ConfigError):
        SentinelConfig.from_dict({"nope": 1})
    assert SentinelConfig().fingerprint.startswith("2026.12.1+")


def test_inputs_change_decisions(bundle, live_market, now):
    track = bundle.track_record_as_of(now)
    snap = live_market.snapshot("BTCUSD", now)
    small = decide(make_alert(now, alert_id="s", size=1, leverage=2), snap, track, make_account(), mode=GuardMode.FULL)
    big = decide(make_alert(now, alert_id="b", size=4000, leverage=100), snap, track, make_account(equity_usd=500))
    assert (small.action, small.approved.size) != (big.action, big.approved.size)
    stressed = decide(make_alert(now, alert_id="v", size=1, leverage=20), live_market.snapshot("BTCUSD", now, 3.0),
                      track, make_account())
    calm = decide(make_alert(now, alert_id="c", size=1, leverage=20), live_market.snapshot("BTCUSD", now, 0.5),
                  track, make_account())
    lev = lambda d: next(c for c in d.checks if c.id == "liq").numbers["safe_leverage"]  # noqa: E731
    assert lev(stressed) < lev(calm)


def test_replay_shapes(bundle):
    r = replay(bundle.trades, bundle.contract.contract_mean, bundle.contract.contract_std)
    assert r["evaluated"] > 50 and r["with"]["trades"] <= r["without"]["trades"]
    assert "simulated" in r["saved_you"]["label"]


def test_latency_budget(bundle, live_market, now):
    """decide() must run well under 100 ms from in-memory data."""
    track = bundle.track_record_as_of(now)
    snap = live_market.snapshot("BTCUSD", now)
    t0 = time.perf_counter()
    for i in range(200):
        decide(make_alert(now, alert_id=f"l{i}", size=50, leverage=20), snap, track, make_account())
    per = (time.perf_counter() - t0) / 200 * 1000
    assert per < 20, f"{per:.2f} ms per decision"


def test_edge_calibration_is_walk_forward_and_reports_uncertainty(bundle):
    from sentinel_core.replay import edge_calibration, walk_forward
    c = bundle.contract
    cal = edge_calibration(bundle.trades, c.contract_mean, c.contract_std)
    assert cal["n"] > 50 and len(cal["buckets"]) == 5
    assert sum(b["n"] for b in cal["buckets"]) == cal["n"]
    assert -1 <= cal["spearman"] <= 1 and cal["spearman_se"] > 0
    preds = [b["predicted_bps"] for b in cal["buckets"]]
    assert preds == sorted(preds)
    # the multiplier and the edge come from the same walk-forward pass
    wf = walk_forward(bundle.trades, c.contract_mean, c.contract_std)
    assert all((m is None) == (e is None) for m, e in wf)


def test_spearman_known_values():
    from sentinel_core.replay import _spearman
    assert _spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert _spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
