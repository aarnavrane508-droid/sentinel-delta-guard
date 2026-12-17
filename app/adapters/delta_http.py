"""Delta Exchange India REST client (v2) with HMAC signing, timeouts, retries with backoff,
429 handling (X-RATE-LIMIT-RESET), a circuit breaker and short TTL caching.

Verified against https://docs.delta.exchange (2026-12-17):
- headers: api-key, timestamp (unix SECONDS), signature (hex HMAC-SHA256), User-Agent (required by CDN)
- prehash: method + timestamp + path + query_string(with leading '?', or '') + body
- signatures older than 5 s are rejected (SignatureExpired)
- trading keys work only from whitelisted (Indian) IPs: ip_not_whitelisted_for_api_key
"""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from ..settings import PROD_URL

UA = "sentinel-guard/1.0 (+python-httpx)"

FRIENDLY_ERRORS = {
    "invalid_api_key": "Delta rejected the API key. Testnet (Demo) keys only work on testnet and production keys only "
                       "on production; check DELTA_ENV and that the key was copied correctly.",
    "ip_not_whitelisted_for_api_key": "This machine's IP is not whitelisted for the API key. Delta allows only Indian IPs; "
                                      "add this server's public IP to the key's whitelist on Delta.",
    "Signature Mismatch": "Signature mismatch: check DELTA_API_SECRET and that the system clock is correct.",
    "SignatureExpired": "Signature expired: the system clock is more than 5 seconds off. Sync the clock (NTP).",
    "UnauthorizedApiAccess": "The API key lacks the Trading permission.",
}


class DeltaError(Exception):
    def __init__(self, message: str, code: str | None = None, status: int | None = None, payload: Any = None):
        super().__init__(message)
        self.code, self.status, self.payload = code, status, payload

    @property
    def friendly(self) -> str:
        return FRIENDLY_ERRORS.get(self.code or "", str(self))


def sign(secret: str, method: str, timestamp: str, path: str, query: str = "", body: str = "") -> str:
    """HMAC-SHA256 hex over method + timestamp + path + query + body (query includes '?')."""
    return hmac.new(secret.encode(), (method + timestamp + path + query + body).encode(), hashlib.sha256).hexdigest()


def query_string(params: dict[str, Any] | None) -> str:
    return ("?" + urlencode(params)) if params else ""


class CircuitBreaker:
    def __init__(self, threshold: int = 5, cooldown_s: float = 20.0) -> None:
        self.threshold, self.cooldown, self.fails, self.opened_at = threshold, cooldown_s, 0, 0.0
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            return self.fails < self.threshold or time.time() - self.opened_at > self.cooldown

    def success(self) -> None:
        with self._lock:
            self.fails = 0

    def failure(self) -> None:
        with self._lock:
            self.fails += 1
            if self.fails >= self.threshold:
                self.opened_at = time.time()

    @property
    def state(self) -> str:
        return "open" if not self.allow() else ("half-open" if self.fails >= self.threshold else "closed")


class DeltaHTTP:
    def __init__(self, trade_url: str, api_key: str = "", api_secret: str = "", timeout: float = 8.0,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.trade_url = trade_url
        self._key, self._secret = api_key, api_secret
        self.http = httpx.Client(timeout=timeout, headers={"User-Agent": UA, "Accept": "application/json"},
                                 transport=transport)
        self.breakers = {"public": CircuitBreaker(), "private": CircuitBreaker()}
        self._cache: dict[str, tuple[float, Any]] = {}
        self._cache_lock = threading.Lock()
        self.last_error: str | None = None

    @property
    def has_keys(self) -> bool:
        return bool(self._key and self._secret)

    # ------------------------------------------------------------------ core
    def _parse(self, r: httpx.Response, path: str) -> Any:
        try:
            data = r.json()
        except ValueError as e:
            raise DeltaError(f"Non-JSON response from Delta ({r.status_code}) on {path}", status=r.status_code) from e
        if isinstance(data, dict) and data.get("success") is False or (isinstance(data, dict) and "error" in data and "result" not in data):
            err = data.get("error")
            code = err.get("code") if isinstance(err, dict) else (err if isinstance(err, str) else None)
            raise DeltaError(f"Delta rejected the request: {code}", code=code, status=r.status_code, payload=data)
        if r.status_code >= 400:
            raise DeltaError(f"Delta HTTP {r.status_code} on {path}", status=r.status_code, payload=data)
        return data.get("result") if isinstance(data, dict) else data

    def public(self, path: str, params: dict[str, Any] | None = None, ttl: float = 0.0, base: str = PROD_URL,
               retries: int = 2) -> Any:
        key = f"{base}{path}{query_string(params)}"
        if ttl > 0:
            with self._cache_lock:
                hit = self._cache.get(key)
                if hit and time.time() - hit[0] < ttl:
                    return hit[1]
        br = self.breakers["public"]
        if not br.allow():
            raise DeltaError("Delta market-data circuit breaker is open (repeated failures); retrying shortly.",
                             code="circuit_open")
        delay = 0.4
        for attempt in range(retries + 1):
            try:
                r = self.http.get(base + path, params=params)
                if r.status_code == 429:
                    wait = min(float(r.headers.get("X-RATE-LIMIT-RESET", "1000")) / 1000, 5.0)
                    time.sleep(wait)
                    continue
                if r.status_code >= 500 and attempt < retries:
                    time.sleep(delay); delay *= 2
                    continue
                res = self._parse(r, path)
                br.success()
                if ttl > 0:
                    with self._cache_lock:
                        self._cache[key] = (time.time(), res)
                return res
            except (httpx.TransportError, httpx.TimeoutException) as e:
                if attempt >= retries:
                    br.failure()
                    self.last_error = f"{type(e).__name__}"
                    raise DeltaError(f"Network error reaching Delta: {type(e).__name__}", code="network") from e
                time.sleep(delay); delay *= 2
        br.failure()
        raise DeltaError("Delta rate limit persisted", code="rate_limited")

    def private(self, method: str, path: str, params: dict[str, Any] | None = None,
                body: dict[str, Any] | None = None) -> Any:
        """Signed request. Never retried automatically (orders are not idempotent at HTTP level);
        callers reconcile by client_order_id instead."""
        if not self.has_keys:
            raise DeltaError("No Delta API key configured (set DELTA_API_KEY and DELTA_API_SECRET).", code="no_api_key")
        br = self.breakers["private"]
        if not br.allow():
            raise DeltaError("Delta trading circuit breaker is open (repeated failures).", code="circuit_open")
        q = query_string(params)
        payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
        ts = str(int(time.time()))
        headers = {"api-key": self._key, "timestamp": ts, "signature": sign(self._secret, method, ts, path, q, payload),
                   "Content-Type": "application/json"}
        try:
            r = self.http.request(method, self.trade_url + path + q, headers=headers, content=payload or None)
        except (httpx.TransportError, httpx.TimeoutException) as e:
            br.failure()
            raise DeltaError(f"Network error reaching Delta trading API: {type(e).__name__}", code="network") from e
        try:
            res = self._parse(r, path)
        except DeltaError as e:
            if e.status is None or e.status >= 500:
                br.failure()
            self.last_error = e.code
            raise
        br.success()
        return res

    # ------------------------------------------------------------------ market data (production, public)
    def candles(self, symbol: str, resolution: str, start: int, end: int) -> list[dict[str, Any]]:
        return self.public("/v2/history/candles", {"resolution": resolution, "symbol": symbol, "start": start, "end": end})

    def all_tickers(self) -> list[dict[str, Any]]:
        """Every Delta India ticker in one call (weight 3), cached 4 s."""
        return self.public("/v2/tickers", ttl=4.0)

    def ticker(self, symbol: str) -> dict[str, Any]:
        return self.public(f"/v2/tickers/{symbol}", ttl=2.0)

    def orderbook(self, symbol: str, depth: int = 50) -> dict[str, Any]:
        return self.public(f"/v2/l2orderbook/{symbol}", {"depth": depth}, ttl=1.0)

    def product(self, symbol: str, base: str = PROD_URL) -> dict[str, Any]:
        return self.public(f"/v2/products/{symbol}", ttl=3600.0, base=base)

    # ------------------------------------------------------------------ trading (testnet by default)
    def trade_product_id(self, symbol: str) -> int:
        """Product ids differ between testnet and production: always resolve on the trading host."""
        return int(self.product(symbol, base=self.trade_url)["id"])

    def wallet(self) -> list[dict[str, Any]]:
        return self.private("GET", "/v2/wallet/balances")

    def positions(self) -> list[dict[str, Any]]:
        return self.private("GET", "/v2/positions/margined")

    def set_leverage(self, symbol: str, leverage: int) -> dict[str, Any]:
        pid = self.trade_product_id(symbol)
        return self.private("POST", f"/v2/products/{pid}/orders/leverage", body={"leverage": int(leverage)})

    def tick_size(self, symbol: str) -> float:
        return float(self.product(symbol, base=self.trade_url).get("tick_size") or 0.5)

    @staticmethod
    def round_tick(price: float, tick: float) -> str:
        """Delta rejects prices off the tick grid; send as a string, as the docs show."""
        steps = round(price / tick)
        decimals = max(0, len(f"{tick:.10f}".rstrip("0").split(".")[1]) if "." in f"{tick:.10f}".rstrip("0") else 0)
        return f"{steps * tick:.{decimals}f}"

    def place_order(self, symbol: str, side: str, size: int, reduce_only: bool, client_order_id: str,
                    order_type: str = "market_order", limit_price: float | None = None,
                    stop_loss: float | None = None, take_profit: float | None = None) -> dict[str, Any]:
        """POST /v2/orders. Limit orders are GTC; optional bracket stop-loss / take-profit are attached
        with Delta's bracket_* fields (strings, rounded to the product tick on the trading host)."""
        pid = self.trade_product_id(symbol)
        body: dict[str, Any] = {"product_id": pid, "size": int(size), "side": side, "order_type": order_type,
                                "reduce_only": bool(reduce_only), "client_order_id": client_order_id[:32]}
        if order_type == "limit_order" or stop_loss or take_profit:
            tick = self.tick_size(symbol)
            if order_type == "limit_order":
                body["limit_price"] = self.round_tick(float(limit_price or 0), tick)
                body["time_in_force"] = "gtc"
            if stop_loss:
                body["bracket_stop_loss_price"] = self.round_tick(stop_loss, tick)
                body["bracket_stop_trigger_method"] = "mark_price"
            if take_profit:
                body["bracket_take_profit_price"] = self.round_tick(take_profit, tick)
        return self.private("POST", "/v2/orders", body=body)

    def set_position_bracket(self, symbol: str, stop_loss: float | None, take_profit: float | None) -> dict[str, Any]:
        """POST /v2/orders/bracket: stop-loss (market) / take-profit (limit) on the WHOLE open position.
        Delta allows one bracket per position; verified live on testnet 2026-12-17."""
        tick = self.tick_size(symbol)
        body: dict[str, Any] = {"product_id": self.trade_product_id(symbol), "bracket_stop_trigger_method": "mark_price"}
        if stop_loss:
            body["stop_loss_order"] = {"order_type": "market_order", "stop_price": self.round_tick(stop_loss, tick)}
        if take_profit:
            tp = self.round_tick(take_profit, tick)
            body["take_profit_order"] = {"order_type": "limit_order", "stop_price": tp, "limit_price": tp}
        return self.private("POST", "/v2/orders/bracket", body=body)

    def cancel_order(self, symbol: str, order_id: int) -> dict[str, Any]:
        return self.private("DELETE", "/v2/orders", body={"id": int(order_id), "product_id": self.trade_product_id(symbol)})

    def open_orders(self, symbols: list[str]) -> list[dict[str, Any]]:
        ids = ",".join(str(self.trade_product_id(s)) for s in symbols)
        return self.private("GET", "/v2/orders", params={"product_ids": ids, "states": "open,pending", "page_size": 50})

    def order_history(self, symbols: list[str], page_size: int = 25) -> list[dict[str, Any]]:
        ids = ",".join(str(self.trade_product_id(s)) for s in symbols)
        return self.private("GET", "/v2/orders/history", params={"product_ids": ids, "page_size": page_size})

    def fills(self, symbols: list[str], page_size: int = 25) -> list[dict[str, Any]]:
        ids = ",".join(str(self.trade_product_id(s)) for s in symbols)
        return self.private("GET", "/v2/fills", params={"product_ids": ids, "page_size": page_size})

    def order_by_client_id(self, client_order_id: str) -> dict[str, Any] | None:
        try:
            return self.private("GET", f"/v2/orders/client_order_id/{client_order_id}")
        except DeltaError as e:
            if e.status == 404:
                return None
            raise
