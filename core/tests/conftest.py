"""Shared fixtures: recorded Delta history (CSV committed in sentinel/data) -> contract bundles.
No network. These CSVs are real Delta 1h candles recorded in Round 1."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from sentinel_core import AccountState, Alert, build_contract
from sentinel_core.testing import BundleMarket, synthetic_book

DATA = Path(__file__).resolve().parents[2] / "sentinel" / "data"


@pytest.fixture(scope="session")
def btc_df() -> pd.DataFrame:
    return pd.read_csv(DATA / "BTCUSD_1h.csv", parse_dates=["time"]).set_index("time")


@pytest.fixture(scope="session")
def bundle(btc_df):
    return build_contract(btc_df, "ema_21_55", "BTCUSD")


@pytest.fixture()
def now(bundle) -> float:
    return bundle.candles.index[-1].timestamp()


@pytest.fixture()
def live_market(bundle):
    px = float(bundle.candles["close"].iloc[-1])
    return BundleMarket({"BTCUSD": bundle}, {"BTCUSD": 0.001}, books={"BTCUSD": synthetic_book(px)},
                        funding={"BTCUSD": 0.01}, live=True)


def make_alert(now: float, **kw) -> Alert:
    base = dict(alert_id="a1", account_id="acct", symbol="BTCUSD", side="buy", size=10, leverage=5,
                strategy="ema_21_55", trigger_time=now, received_time=now)
    base.update(kw)
    return Alert(**base)


def make_account(**kw) -> AccountState:
    base = dict(account_id="acct", equity_usd=10_000.0, risk_pct=2.0)
    base.update(kw)
    return AccountState(**base)
