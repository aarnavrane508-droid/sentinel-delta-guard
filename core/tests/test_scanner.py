"""Beta risk scanner: Parkinson volatility, safe leverage, tiers."""
from __future__ import annotations

import math

import pytest

from sentinel_core.scanner import parkinson_sigma, safe_leverage, scan, tier


def test_parkinson_known_value():
    # ln(1.05) / sqrt(4 ln 2)
    assert parkinson_sigma(105, 100) == pytest.approx(math.log(1.05) / math.sqrt(4 * math.log(2)))
    assert parkinson_sigma(100, 100) == 0.0
    assert parkinson_sigma(99, 100) is None and parkinson_sigma(0, 1) is None


def test_safe_leverage_matches_guard_rule():
    # 3 sigma + mm must fit inside 1/leverage
    lev = safe_leverage(0.02, 0.005, 3.0, 100)
    assert lev == int(1 / (0.065)) and (1 / lev - 0.005) >= 3 * 0.02
    assert safe_leverage(0.0001, 0.005, 3.0, 100) == 100        # capped
    assert safe_leverage(1.0, 0.005, 3.0, 100) == 1             # floor at 1


def test_tiers():
    assert tier(0.01, 2, 1e6) == "calm" and tier(0.03, 2, 1e6) == "elevated" and tier(0.08, 2, 1e6) == "extreme"
    assert tier(0.01, 60, 1e6) == "thin" and tier(0.01, 2, 10) == "thin"


def test_scan_filters_and_sorts():
    tick = lambda s, vol, hi, lo: {"symbol": s, "contract_type": "perpetual_futures", "mark_price": "100",  # noqa: E731
                                   "mark_high_24h": str(hi), "mark_low_24h": str(lo), "turnover_usd": vol,
                                   "funding_rate": "0.01", "quotes": {"best_bid": "99.99", "best_ask": "100.01"}}
    out = scan([tick("A", 1e6, 101, 99), tick("B", 5e6, 120, 90),
                {"symbol": "C-OPT", "contract_type": "call_options", "mark_price": "1"}])
    assert [r["symbol"] for r in out["rows"]] == ["B", "A"]
    a = out["rows"][1]
    assert a["tier"] == "calm" and a["safe_leverage"] > out["rows"][0]["safe_leverage"]
    assert a["funding_annual_pct"] == pytest.approx(0.01 * 3 * 365)
    assert a["spread_bps"] == pytest.approx(2.0, rel=1e-3)
