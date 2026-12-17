"""A fake Delta Exchange served through httpx.MockTransport, built from REAL recorded Delta candles.
It verifies the HMAC signature on every private call exactly as Delta documents it."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path

import httpx
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "sentinel" / "data"
KEY, SECRET = "test-key", "test-secret-not-real"


class FakeDelta:
    def __init__(self, reject_code: str | None = None) -> None:
        self.frames = {s: pd.read_csv(DATA / f"{s}_1h.csv", parse_dates=["time"]) for s in ("BTCUSD", "ETHUSD")}
        self.orders: list[dict] = []
        self.position = {"BTCUSD": 0, "ETHUSD": 0}
        self.brackets: dict[str, dict] = {}
        self.reject_code = reject_code
        self.fail_market = False
        self.calls: list[str] = []

    def _ok(self, result) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "result": result})

    def handler(self, req: httpx.Request) -> httpx.Response:
        p = req.url.path
        self.calls.append(f"{req.method} {p}")
        if req.headers.get("user-agent", "").startswith("python-httpx"):
            return httpx.Response(403, json={"error": "Forbidden", "message": "Request blocked by CDN"})
        if p.startswith("/v2/history/candles"):
            if self.fail_market:
                raise httpx.ConnectError("down")
            q = dict(req.url.params)
            df = self.frames[q["symbol"]]
            t = df["time"].map(lambda x: int(x.timestamp()))
            # shift recorded history so it ends "now" (keeps the real shape, current timestamps)
            t = t + (int(time.time()) // 3600 * 3600 - int(t.iloc[-1]))
            sel = df[(t >= int(q["start"])) & (t < int(q["end"]))].copy()
            sel["time"] = t[sel.index]
            return self._ok(sel[["time", "open", "high", "low", "close", "volume"]].to_dict("records")[:2000])
        if p == "/v2/tickers":
            return self._ok([{"symbol": s, "contract_type": "perpetual_futures", "description": f"{s} Perpetual",
                              "mark_price": str(float(self.frames[s]["close"].iloc[-1])), "mark_change_24h": "1.5",
                              "mark_high_24h": str(float(self.frames[s]["close"].iloc[-1]) * 1.02),
                              "mark_low_24h": str(float(self.frames[s]["close"].iloc[-1]) * 0.98), "funding_rate": "0.01",
                              "quotes": {"best_bid": "100", "best_ask": "100.01"},
                              "turnover_usd": str(1e6 * (i + 1)), "timestamp": int(time.time() * 1e6)}
                             for i, s in enumerate(("BTCUSD", "ETHUSD"))] +
                            [{"symbol": "C-BTC-50000-171226", "contract_type": "call_options", "mark_price": "10"}])
        sym = p.rsplit("/", 1)[-1]
        if p.startswith("/v2/tickers/"):
            if self.fail_market:
                raise httpx.ConnectError("down")
            last = float(self.frames[sym]["close"].iloc[-1])
            return self._ok({"symbol": sym, "mark_price": str(last), "spot_price": str(last), "funding_rate": "0.01",
                             "mark_high_24h": str(last * 1.02), "mark_low_24h": str(last * 0.98),
                             "timestamp": int(time.time() * 1e6), "contract_value": "0.001" if sym == "BTCUSD" else "0.01",
                             "mark_change_24h": "0.5", "oi_value_usd": "1", "turnover_usd": "1"})
        if p.startswith("/v2/l2orderbook/"):
            mid = float(self.frames[sym]["close"].iloc[-1])
            return self._ok({"symbol": sym, "buy": [{"price": str(mid - 0.5 * (i + 1)), "size": 3000} for i in range(30)],
                             "sell": [{"price": str(mid + 0.5 * (i + 1)), "size": 3000} for i in range(30)],
                             "last_updated_at": int(time.time() * 1e6)})
        if p.startswith("/v2/products/") and req.method == "GET":
            return self._ok({"id": 84 if sym == "BTCUSD" else 85, "symbol": sym, "maintenance_margin": "0.25", "tick_size": "0.5",
                             "contract_value": "0.001" if sym == "BTCUSD" else "0.01"})
        # ---- private: verify signature like Delta does
        ts, sig = req.headers.get("timestamp", ""), req.headers.get("signature", "")
        q = ("?" + req.url.query.decode()) if req.url.query else ""
        body = req.content.decode() if req.content else ""
        want = hmac.new(SECRET.encode(), (req.method + ts + p + q + body).encode(), hashlib.sha256).hexdigest()
        if req.headers.get("api-key") != KEY:
            return httpx.Response(401, json={"success": False, "error": {"code": "invalid_api_key"}})
        if not hmac.compare_digest(want, sig):
            return httpx.Response(401, json={"success": False, "error": {"code": "Signature Mismatch"}})
        if self.reject_code:
            return httpx.Response(401, json={"success": False, "error": {"code": self.reject_code,
                                                                          "context": {"client_ip": "203.0.113.7"}}})
        if p == "/v2/orders/bracket" and req.method == "POST":
            o = json.loads(body)
            sym = "BTCUSD" if o["product_id"] == 84 else "ETHUSD"
            if not self.position[sym]:
                return httpx.Response(400, json={"success": False, "error": {"code": "no_position_for_bracket"}})
            self.brackets[sym] = o
            return self._ok({"stop_loss_order": dict(o.get("stop_loss_order") or {}), "take_profit_order": dict(o.get("take_profit_order") or {})})
        if p == "/v2/orders" and req.method == "DELETE":
            o = json.loads(body)
            for rec in self.orders:
                if rec["id"] == o["id"] and rec["state"] == "open":
                    rec["state"] = "cancelled"
                    return self._ok(rec)
            return httpx.Response(404, json={"success": False, "error": {"code": "open_order_not_found"}})
        if p == "/v2/orders" and req.method == "GET":
            return self._ok([o for o in self.orders if o["state"] == "open"])
        if p == "/v2/orders/history":
            return self._ok(list(reversed(self.orders)))
        if p == "/v2/fills":
            return self._ok([{"id": str(o["id"]), "order_id": str(o["id"]), "side": o["side"], "size": str(o["size"]),
                              "price": "100", "role": "taker", "commission": "0.01", "created_at": "now",
                              "product_symbol": o["product_symbol"]} for o in reversed(self.orders) if o["state"] == "closed"])
        if p == "/v2/orders" and req.method == "POST":
            o = json.loads(body)
            sym = "BTCUSD" if o["product_id"] == 84 else "ETHUSD"
            if (o.get("bracket_stop_loss_price") or o.get("bracket_take_profit_price")) and self.position[sym]:
                return httpx.Response(400, json={"success": False, "error": {"code": "bracket_order_position_exists"}})
            if o["order_type"] == "limit_order":
                rec = {"id": len(self.orders) + 1000, "state": "open", "side": o["side"], "size": o["size"],
                       "reduce_only": o.get("reduce_only"), "client_order_id": o.get("client_order_id"),
                       "order_type": "limit_order", "limit_price": o["limit_price"], "product_symbol": sym,
                       "bracket_stop_loss_price": o.get("bracket_stop_loss_price"),
                       "bracket_take_profit_price": o.get("bracket_take_profit_price")}
                self.orders.append(rec)
                return self._ok(rec)
            pos = self.position[sym]
            delta = o["size"] if o["side"] == "buy" else -o["size"]
            if o.get("reduce_only") and (pos == 0 or abs(pos + delta) > abs(pos) or (pos > 0) != (pos + delta > 0) and pos + delta != 0):
                return httpx.Response(400, json={"success": False, "error": {"code": "reduce_only_order_rejected"}})
            self.position[sym] += delta
            rec = {"id": len(self.orders) + 1000, "state": "closed", "side": o["side"], "size": o["size"],
                   "reduce_only": o.get("reduce_only"), "client_order_id": o.get("client_order_id"),
                   "average_fill_price": "100", "product_symbol": sym, "order_type": "market_order"}
            self.orders.append(rec)
            return self._ok(rec)
        if p.endswith("/orders/leverage"):
            return self._ok({"leverage": json.loads(body)["leverage"]})
        if p == "/v2/wallet/balances":
            return self._ok([{"asset_symbol": "USD", "balance": "1000", "available_balance": "900"}])
        if p == "/v2/positions/margined":
            mk = {s: float(self.frames[s]["close"].iloc[-1]) for s in self.position}
            return self._ok([{"product_symbol": s, "size": v, "entry_price": str(mk[s]),
                              "liquidation_price": str(mk[s] * (0.5 if v > 0 else 1.5))}
                             for s, v in self.position.items() if v])
        if p.startswith("/v2/orders/client_order_id/"):
            cid = p.rsplit("/", 1)[-1]
            for o in self.orders:
                if o["client_order_id"] == cid:
                    return self._ok(o)
            return httpx.Response(404, json={"success": False, "error": {"code": "not_found"}})
        return httpx.Response(404, json={"success": False, "error": {"code": "unknown_path"}})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
