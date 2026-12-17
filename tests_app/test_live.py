"""LIVE smoke tests against Delta's real public API (network). Not run by default:
    python -m pytest -m live tests_app/test_live.py
They place NO orders and need NO API key."""
from __future__ import annotations

import time

import pytest

from app.adapters.delta_http import DeltaHTTP
from app.settings import PROD_URL, TESTNET_URL

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def http():
    return DeltaHTTP(TESTNET_URL)


def test_live_ticker_fields(http):
    t = http.ticker("BTCUSD")
    assert float(t["mark_price"]) > 0 and "funding_rate" in t and float(t["contract_value"]) == 0.001
    assert abs(float(t["timestamp"]) / 1e6 - time.time()) < 120


def test_live_orderbook_shape(http):
    b = http.orderbook("BTCUSD", depth=10)
    assert b["buy"] and b["sell"] and float(b["buy"][0]["price"]) < float(b["sell"][0]["price"])
    assert isinstance(b["buy"][0]["size"], int)


def test_live_candles_paging_limit(http):
    end = int(time.time()) // 3600 * 3600
    rows = http.candles("BTCUSD", "1h", end - 1990 * 3600, end)
    assert 1000 < len(rows) <= 2000 and {"time", "open", "high", "low", "close", "volume"} <= set(rows[0])


def test_live_product_margins_are_percent(http):
    p = http.product("BTCUSD", base=PROD_URL)
    assert 0 < float(p["maintenance_margin"]) < 5          # percent, e.g. "0.25"
    tp = http.product("BTCUSD", base=TESTNET_URL)
    assert int(tp["id"]) != int(p["id"])                   # product ids differ between testnet and prod
