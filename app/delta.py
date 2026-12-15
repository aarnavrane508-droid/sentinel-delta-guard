"""Thin client for Delta Exchange India REST API v2.

Market data always comes from PRODUCTION (live, real prices).
Orders go to the environment set by DELTA_ENV (default: testnet = Delta's Demo account),
signed with the team's own API key (DELTA_API_KEY / DELTA_API_SECRET).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any

import httpx

PROD_URL = "https://api.india.delta.exchange"
TESTNET_URL = "https://cdn-ind.testnet.deltaex.org"
UA = "sentinel-guard/1.0 (python-httpx)"


class DeltaError(Exception):
    def __init__(self, message: str, payload: Any = None, status: int | None = None):
        super().__init__(message)
        self.payload = payload
        self.status = status


def sign(secret: str, method: str, timestamp: str, path: str, query: str = "", body: str = "") -> str:
    """HMAC-SHA256 over method + timestamp + path + query + body (Delta's documented prehash)."""
    msg = method + timestamp + path + query + body
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


class DeltaClient:
    def __init__(self):
        self.env = os.getenv("DELTA_ENV", "testnet").lower()
        self.trade_url = PROD_URL if self.env in ("prod", "production") else TESTNET_URL
        self.api_key = os.getenv("DELTA_API_KEY", "")
        self.api_secret = os.getenv("DELTA_API_SECRET", "")
        self.http = httpx.Client(timeout=20, headers={"User-Agent": UA, "Accept": "application/json"})
        self._product_cache: dict[tuple[str, str], dict] = {}

    # ------------------------------------------------------------------ public market data (prod)
    def _public(self, path: str, params: dict | None = None, base: str = PROD_URL) -> Any:
        r = self.http.get(base + path, params=params)
        data = r.json()
        if not data.get("success", False):
            raise DeltaError(f"Delta public API error on {path}", data, r.status_code)
        return data["result"]

    def candles(self, symbol: str, resolution: str, start: int, end: int) -> list[dict]:
        return self._public("/v2/history/candles", {"resolution": resolution, "symbol": symbol, "start": start, "end": end})

    def ticker(self, symbol: str) -> dict:
        return self._public(f"/v2/tickers/{symbol}")

    def orderbook(self, symbol: str, depth: int = 50) -> dict:
        return self._public(f"/v2/l2orderbook/{symbol}", {"depth": depth})

    def product(self, symbol: str, base: str | None = None) -> dict:
        base = base or self.trade_url
        key = (base, symbol)
        if key not in self._product_cache:
            self._product_cache[key] = self._public(f"/v2/products/{symbol}", base=base)
        return self._product_cache[key]

    # ------------------------------------------------------------------ authenticated trading
    @property
    def has_keys(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def _private(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> Any:
        if not self.has_keys:
            raise DeltaError("No Delta API key configured (set DELTA_API_KEY and DELTA_API_SECRET).")
        query = ""
        if params:
            query = "?" + "&".join(f"{k}={v}" for k, v in params.items())
        payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
        ts = str(int(time.time()))
        headers = {
            "api-key": self.api_key,
            "timestamp": ts,
            "signature": sign(self.api_secret, method, ts, path, query, payload),
            "Content-Type": "application/json",
        }
        r = self.http.request(method, self.trade_url + path + query, headers=headers, content=payload or None)
        try:
            data = r.json()
        except ValueError:
            raise DeltaError(f"Non-JSON response from Delta ({r.status_code})", r.text[:300], r.status_code)
        if not data.get("success", False):
            err = data.get("error", {})
            code = err.get("code") if isinstance(err, dict) else err
            raise DeltaError(f"Delta rejected the request: {code}", data, r.status_code)
        return data["result"]

    def wallet(self) -> list[dict]:
        return self._private("GET", "/v2/wallet/balances")

    def positions(self) -> list[dict]:
        return self._private("GET", "/v2/positions/margined")

    def set_leverage(self, symbol: str, leverage: int) -> dict:
        pid = self.product(symbol)["id"]
        return self._private("POST", f"/v2/products/{pid}/orders/leverage", body={"leverage": str(leverage)})

    def place_order(self, symbol: str, side: str, size: int, reduce_only: bool = False, client_order_id: str | None = None) -> dict:
        pid = self.product(symbol)["id"]
        body = {"product_id": pid, "product_symbol": symbol, "size": int(size), "side": side,
                "order_type": "market_order", "reduce_only": reduce_only}
        if client_order_id:
            body["client_order_id"] = client_order_id[:32]
        return self._private("POST", "/v2/orders", body=body)

    def status(self) -> dict:
        return {"order_env": "testnet (Delta Demo account)" if self.trade_url == TESTNET_URL else "production",
                "order_url": self.trade_url, "market_data_url": PROD_URL, "api_key_configured": self.has_keys}
