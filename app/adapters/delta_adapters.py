"""Delta implementations of the sentinel_core ports.

- DeltaMarketData   -> MarketDataProvider  (production public market data)
- ContractRegistry  -> TradeHistoryStore   (backtest track records built from Delta candles)
- DeltaAccounts     -> AccountProvider     (testnet wallet + positions; falls back to UI inputs)
- DeltaOrderGateway -> OrderGateway        (testnet orders; re-checks invariants before the wire)
"""
from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from sentinel_core import STRATEGIES, ApprovedOrder, assert_sendable, build_contract
from sentinel_core.config import SentinelConfig
from sentinel_core.contract import ContractBundle
from sentinel_core.market import candles_frame, regime_state
from sentinel_core.types import AccountState, BookLevel, MarketSnapshot, OrderBook, Position, TrackRecord

from ..observability import log
from ..settings import SYMBOLS
from .delta_http import DeltaError, DeltaHTTP

CANDLE_TTL = 600.0


class CandleStore:
    """Fetches ~history_days of 1h candles per symbol from Delta (2000 per request), keeps them in
    memory for 10 min and writes a disk copy of the REAL fetched data so a restart can warm up
    quickly. Only fully closed bars are used."""

    def __init__(self, http: DeltaHTTP, days: int, cache_dir: str) -> None:
        self.http, self.days, self.dir = http, days, Path(cache_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._mem: dict[str, tuple[float, pd.DataFrame]] = {}
        self._lock = threading.Lock()
        self.source: dict[str, str] = {}

    def get(self, symbol: str, now: float | None = None) -> pd.DataFrame:
        now = now or time.time()
        with self._lock:
            hit = self._mem.get(symbol)
            if hit and now - hit[0] < CANDLE_TTL:
                return hit[1]
        try:
            df = self._fetch(symbol, now)
            df.to_csv(self.dir / f"{symbol}_1h.csv")
            self.source[symbol] = "live Delta API"
        except DeltaError as e:
            disk = self.dir / f"{symbol}_1h.csv"
            if hit:
                log.warning(f"candle refresh failed for {symbol}: {e}; keeping in-memory copy")
                return hit[1]
            if not disk.exists():
                raise
            log.warning(f"candle fetch failed for {symbol}: {e}; using disk cache of earlier live fetch")
            df = pd.read_csv(disk, index_col=0, parse_dates=True)
            self.source[symbol] = "disk cache of earlier Delta fetch"
        with self._lock:
            self._mem[symbol] = (now, df)
        return df

    def _fetch(self, symbol: str, now: float) -> pd.DataFrame:
        end = int(now // 3600 * 3600)            # last fully closed hour
        start = end - self.days * 86400
        rows: list[dict[str, Any]] = []
        t, step = start, 1990 * 3600
        while t < end:
            t2 = min(t + step, end)
            rows += self.http.candles(symbol, "1h", t, t2)
            t = t2
        df = candles_frame(rows)
        df = df[df.index.map(lambda x: x.timestamp()) + 3600 <= now]   # drop the still-forming bar
        return df[df["volume"] >= 0]


class ContractRegistry:
    """Builds and caches a ContractBundle per (symbol, strategy); rebuilds when new bars arrive."""

    def __init__(self, candles: CandleStore, cfg: SentinelConfig) -> None:
        self.candles, self.cfg = candles, cfg
        self._b: dict[tuple[str, str], ContractBundle] = {}
        self._lock = threading.Lock()

    def bundle(self, symbol: str, strategy: str) -> ContractBundle:
        if symbol not in SYMBOLS or strategy not in STRATEGIES:
            raise ValueError("unknown symbol or strategy")
        df = self.candles.get(symbol)
        with self._lock:
            b = self._b.get((symbol, strategy))
            if b is not None and b.candles.index[-1] == df.index[-1]:
                return b
        b = build_contract(df, strategy, symbol, self.cfg)
        with self._lock:
            self._b[(symbol, strategy)] = b
        return b

    def track_record(self, symbol: str, strategy: str, as_of: float) -> TrackRecord:
        return self.bundle(symbol, strategy).track_record_as_of(as_of)

    def any_bundle(self, symbol: str) -> ContractBundle:
        return self.bundle(symbol, next(iter(STRATEGIES)))


def _book(raw: dict[str, Any]) -> OrderBook:
    return OrderBook([BookLevel(float(x["price"]), int(x["size"])) for x in raw.get("buy", [])],
                     [BookLevel(float(x["price"]), int(x["size"])) for x in raw.get("sell", [])],
                     float(raw.get("last_updated_at") or 0) / 1e6)


class DeltaMarketData:
    def __init__(self, http: DeltaHTTP, registry: ContractRegistry) -> None:
        self.http, self.registry = http, registry
        self.last_snapshot: dict[str, float] = {}

    def product_specs(self, symbol: str) -> tuple[float, float]:
        p = self.http.product(symbol)
        # Delta reports margins in PERCENT (e.g. "0.25" = 0.25%)
        mm = float(p.get("maintenance_margin") or 0.5) / 100
        return float(p["contract_value"]), mm

    def snapshot(self, symbol: str, now: float, vol_multiplier: float = 1.0, replay_time: str | None = None) -> MarketSnapshot:
        b = self.registry.any_bundle(symbol)
        cv, mm = self.product_specs(symbol)
        if replay_time:
            ts = pd.Timestamp(replay_time)
            reg = regime_state(b.regimes, ts, vol_multiplier)
            px = float(b.candles["close"].loc[:ts].iloc[-1])
            return MarketSnapshot(symbol, px, f"1h close at {reg.time[:16]} UTC (replay)", cv, reg, None, None,
                                  data_time=now, is_replay=True, maintenance_margin=mm)
        t = self.http.ticker(symbol)
        book = _book(self.http.orderbook(symbol))
        reg = regime_state(b.regimes, None, vol_multiplier)
        ts_us = float(t.get("timestamp") or 0)
        data_time = ts_us / 1e6 if ts_us > 1e12 else (ts_us or now)
        self.last_snapshot[symbol] = data_time
        fr = t.get("funding_rate")
        return MarketSnapshot(symbol, float(t["mark_price"]), "live mark price (Delta India)", cv, reg, book,
                              float(fr) if fr is not None else None, data_time=data_time, is_replay=False,
                              maintenance_margin=mm)

    def hourly_returns(self, symbol: str, replay_time: str | None = None, n: int = 720) -> Sequence[float]:
        c = self.registry.any_bundle(symbol).candles["close"]
        if replay_time:
            c = c.loc[: pd.Timestamp(replay_time)]
        return [float(x) for x in np.log(c).diff().dropna().to_numpy()[-n:]]


class DeltaAccounts:
    """Reads the testnet wallet. If no key is configured, equity comes from the request (UI input)."""

    def __init__(self, http: DeltaHTTP, default_equity: float = 1000.0) -> None:
        self.http, self.default_equity = http, default_equity

    def account_state(self, account_id: str) -> AccountState:
        return AccountState(account_id, self.default_equity)

    def wallet_equity(self) -> float | None:
        bal = self.http.wallet()
        usd = [b for b in bal if str(b.get("asset_symbol", "")).upper() in ("USD", "USDT")]
        if not usd:
            return None
        return float(usd[0].get("balance") or 0)

    def positions(self, account_id: str) -> list[Position]:
        out = []
        for p in self.http.positions():
            size = int(float(p.get("size") or 0))
            if size == 0:
                continue
            out.append(Position(account_id, str(p.get("product_symbol")), size,
                                float(p["entry_price"]) if p.get("entry_price") else None,
                                float(p["liquidation_price"]) if p.get("liquidation_price") else None))
        return out


class DeltaOrderGateway:
    """The lowest layer that can send an order. Accepts ONLY ApprovedOrder and re-asserts the
    invariants immediately before signing the request."""

    def __init__(self, http: DeltaHTTP, max_contracts: int) -> None:
        self.http, self.max_contracts = http, max_contracts

    def send(self, order: ApprovedOrder) -> dict[str, Any]:
        assert_sendable(order)
        if order.size > self.max_contracts:
            raise ValueError("order above MAX_ORDER_CONTRACTS")
        steps: list[dict[str, Any]] = []
        if order.kind == "entry":
            lev = self.http.set_leverage(order.symbol, order.leverage)
            steps.append({"step": "set_leverage", "leverage": order.leverage, "result": lev})
        res = self.http.place_order(order.symbol, order.side, order.size, order.reduce_only, order.client_order_id,
                                    order.order_type, order.limit_price, order.stop_loss, order.take_profit)
        steps.append({"step": "place_order", "result": _order_view(res)})
        return {"status": res.get("state", "submitted"), "order": _order_view(res), "steps": steps,
                "client_order_id": order.client_order_id, "env": self.http.trade_url}

    def lookup(self, order: ApprovedOrder) -> dict[str, Any] | None:
        r = self.http.order_by_client_id(order.client_order_id)
        return _order_view(r) if r else None


def _order_view(o: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "client_order_id", "state", "side", "size", "unfilled_size", "average_fill_price", "reduce_only",
            "product_symbol", "order_type", "limit_price", "created_at", "bracket_stop_loss_price",
            "bracket_take_profit_price", "stop_order_type", "stop_price")
    return {k: o.get(k) for k in keys if k in o}
