"""Sentinel: AI pre-trade guard for Delta Exchange Trading Bot + Algo Builder.

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .delta import DeltaClient, DeltaError
from .engine import contract as C
from .engine import guard as G
from .engine import market as M
from .engine import value as V

app = FastAPI(title="Sentinel for Delta Exchange", version="1.0")
client = DeltaClient()
STATIC = Path(__file__).parent / "static"
WEBHOOK_TOKEN = os.getenv("WEBHOOK_TOKEN", "demo-sentinel")
AUTO_EXECUTE = os.getenv("AUTO_EXECUTE", "1") == "1"
MAX_ORDER_CONTRACTS = int(os.getenv("MAX_ORDER_CONTRACTS", "500"))   # safety cap on any order this app sends

LOG: deque = deque(maxlen=300)
DECISIONS: dict[str, dict] = {}
_ticker_cache: dict[str, tuple[float, dict]] = {}


def _ticker(symbol: str) -> dict:
    hit = _ticker_cache.get(symbol)
    if hit and time.time() - hit[0] < 3:
        return hit[1]
    t = client.ticker(symbol)
    _ticker_cache[symbol] = (time.time(), t)
    return t


def _check_symbol(symbol: str, strategy: str | None = None):
    if symbol not in M.SYMBOLS:
        raise HTTPException(400, f"symbol must be one of {list(M.SYMBOLS)}")
    if strategy is not None and strategy not in C.STRATEGIES:
        raise HTTPException(400, f"strategy must be one of {list(C.STRATEGIES)}")


def _contract(symbol: str, strategy: str) -> C.Contract:
    return C.get_contract(symbol, strategy, M.candles(client, symbol))


def _warm():
    for s in M.SYMBOLS:
        try:
            df = M.candles(client, s)
            for st in C.STRATEGIES:
                C.get_contract(s, st, df)
        except Exception as e:  # noqa: BLE001
            print("warm-up failed", s, e)


@app.on_event("startup")
def startup():
    threading.Thread(target=_warm, daemon=True).start()


@app.exception_handler(DeltaError)
def delta_error(_: Request, e: DeltaError):
    return JSONResponse(status_code=502, content={"error": str(e), "delta_response": e.payload})


# ------------------------------------------------------------------------------ static
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


# ------------------------------------------------------------------------------ info
@app.get("/api/status")
def status():
    return {**client.status(), "symbols": M.SYMBOLS,
            "strategies": {k: v[0] for k, v in C.STRATEGIES.items()},
            "webhook_path": f"/webhook/{WEBHOOK_TOKEN}", "auto_execute": AUTO_EXECUTE,
            "max_order_contracts": MAX_ORDER_CONTRACTS}


@app.get("/api/market/{symbol}")
def market(symbol: str):
    _check_symbol(symbol)
    t = _ticker(symbol)
    df = M.candles(client, symbol)
    reg = M.regime_at(M.regimes(df))
    tail = df.iloc[-24 * 7:]
    return {"symbol": symbol, "mark_price": float(t["mark_price"]), "spot": float(t.get("spot_price") or 0),
            "change_24h_pct": float(t.get("mark_change_24h") or 0),
            "funding_rate_pct_8h": float(t.get("funding_rate") or 0),
            "open_interest_usd": float(t.get("oi_value_usd") or 0), "volume_24h_usd": float(t.get("turnover_usd") or 0),
            "best_bid": float(t["quotes"]["best_bid"]), "best_ask": float(t["quotes"]["best_ask"]),
            "contract_value": float(t["contract_value"]), "regime": reg, "time": t.get("time"),
            "candles": [{"time": int(ix.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
                        for ix, r in tail.iterrows()]}


@app.get("/api/contract/{symbol}/{strategy}")
def contract_report(symbol: str, strategy: str):
    _check_symbol(symbol, strategy)
    return _contract(symbol, strategy).report()


@app.get("/api/scenarios/{symbol}/{strategy}")
def scenarios(symbol: str, strategy: str):
    """For each regime cell, the most recent hour the market was in it, with the strategy's edge there.
    Lets a judge replay the guard in a calm trend, a volatile chop, etc."""
    _check_symbol(symbol, strategy)
    c = _contract(symbol, strategy)
    reg = c.reg[c.reg.ok]
    out = []
    for cell in range(9):
        hits = reg.index[reg.cell == cell]
        if not len(hits):
            continue
        ts = hits[-1]
        r = M.regime_at(c.reg, ts)
        e = c.expectancy_now(cell, ts)
        out.append({"time": ts.isoformat(), "label": r["label"], "edge_pct": round(e["edge"] * 100, 2),
                    "action": C.regime_action(e["edge"], e["se"])[0]})
    events = [{"time": "2025-04-09T21:00:00+00:00", "label": "US tariff pause whipsaw (9 Apr 2025)"},
              {"time": "2025-10-10T21:00:00+00:00", "label": "Crypto liquidation cascade (10 Oct 2025)"}]
    return {"cells": sorted(out, key=lambda x: x["time"], reverse=True), "events": events}


# ------------------------------------------------------------------------------ guard
class CheckIn(BaseModel):
    symbol: str = "BTCUSD"
    strategy: str = "ema_21_55"
    side: str = Field("buy", pattern="^(buy|sell)$")
    size: int = Field(50, ge=1, le=100000)
    leverage: int = Field(20, ge=1, le=200)
    equity_usd: float = Field(1000, gt=0)
    risk_pct: float = Field(1.0, gt=0, le=100)
    max_slippage_bps: float = Field(10, gt=0, le=500)
    scenario: str = "live"
    alert_id: str | None = None
    alert_age_sec: float = Field(0, ge=0)


def _run_check(inp: CheckIn, source: str) -> dict:
    _check_symbol(inp.symbol, inp.strategy)
    c = _contract(inp.symbol, inp.strategy)
    live = inp.scenario == "live"
    t = _ticker(inp.symbol) if live else None
    b = client.orderbook(inp.symbol) if live else None
    cv = float(t["contract_value"]) if t else float(client.product(inp.symbol, base="https://api.india.delta.exchange")["contract_value"])
    alert = G.Alert(**inp.model_dump(), source=source)
    res = G.evaluate(alert, c, t, b, cv)
    did = uuid.uuid4().hex[:10]
    res.update(id=did, source=source, created=time.time(), symbol=inp.symbol, strategy=inp.strategy,
               strategy_name=c.name, executed=None, input=inp.model_dump())
    DECISIONS[did] = res
    LOG.appendleft({"kind": "decision", "id": did, "time": time.time(), "source": source, "symbol": inp.symbol,
                    "strategy": c.name, "side": inp.side, "requested": res["requested"], "approved": res["approved"],
                    "decision": res["decision"], "price": res["price"], "scenario": res["scenario"],
                    "regime": res["regime"]["label"], "explanation": res["explanation"]})
    return res


@app.post("/api/check")
def check(inp: CheckIn):
    return _run_check(inp, "web")


class ExecIn(BaseModel):
    decision_id: str
    override: bool = False   # trader overrides Sentinel and sends the original order


def _execute(dec: dict, override: bool = False) -> dict:
    if dec["scenario"] != "live":
        raise HTTPException(400, "Replay scenarios are paper only; switch the scenario to Live to send orders.")
    if dec.get("executed"):
        raise HTTPException(409, "This decision was already sent to Delta.")
    leg = dec["requested"] if override else dec["approved"]
    if leg["size"] < 1:
        raise HTTPException(400, "Sentinel blocked this trade. Use override to send the original order anyway.")
    size = min(int(leg["size"]), MAX_ORDER_CONTRACTS)
    steps = []
    lev = client.set_leverage(dec["symbol"], int(leg["leverage"]))
    steps.append({"step": "set_leverage", "leverage": leg["leverage"], "delta_response": lev})
    order = client.place_order(dec["symbol"], leg["side"], size, client_order_id=f"sentinel-{dec['id']}")
    steps.append({"step": "place_order", "delta_response": order})
    dec["executed"] = {"time": time.time(), "override": override, "size": size, "leverage": leg["leverage"],
                       "order_id": order.get("id"), "state": order.get("state"),
                       "avg_fill_price": order.get("average_fill_price"), "env": client.status()["order_env"]}
    LOG.appendleft({"kind": "order", "id": dec["id"], "time": time.time(), "symbol": dec["symbol"], "side": leg["side"],
                    "size": size, "leverage": leg["leverage"], "override": override, "order_id": order.get("id"),
                    "state": order.get("state"), "avg_fill_price": order.get("average_fill_price")})
    return {"executed": dec["executed"], "steps": steps}


@app.post("/api/execute")
def execute(inp: ExecIn):
    dec = DECISIONS.get(inp.decision_id)
    if not dec:
        raise HTTPException(404, "Unknown decision id")
    return _execute(dec, inp.override)


# ------------------------------------------------------------------------------ positions & hedging
@app.get("/api/account")
def account():
    if not client.has_keys:
        return {"api_key_configured": False, "positions": [], "balances": []}
    pos = client.positions()
    bal = client.wallet()
    return {"api_key_configured": True, "env": client.status()["order_env"],
            "positions": [{"symbol": p.get("product_symbol"), "size": int(p.get("size", 0)),
                           "entry_price": float(p["entry_price"]) if p.get("entry_price") else None,
                           "liquidation_price": float(p["liquidation_price"]) if p.get("liquidation_price") else None,
                           "margin": p.get("margin"), "unrealized_pnl": p.get("unrealized_pnl")}
                          for p in pos if int(p.get("size", 0)) != 0],
            "balances": [{"asset": b.get("asset_symbol"), "balance": b.get("balance"),
                          "available": b.get("available_balance")} for b in bal if float(b.get("balance") or 0) != 0]}


class ProtectIn(BaseModel):
    symbol: str = "BTCUSD"
    size: int = 200
    entry_price: float | None = None
    liquidation_price: float | None = None
    horizon_hours: float = Field(12, gt=0, le=168)
    risk_limit_usd: float = Field(100, gt=0)
    scenario: str = "live"
    strategy: str = "ema_21_55"


@app.post("/api/protect")
def protect(inp: ProtectIn):
    _check_symbol(inp.symbol, inp.strategy)
    c = _contract(inp.symbol, inp.strategy)
    t = _ticker(inp.symbol) if inp.scenario == "live" else None
    cv = float(t["contract_value"]) if t else float(client.product(inp.symbol, base="https://api.india.delta.exchange")["contract_value"])
    res = G.protect(G.Position(symbol=inp.symbol, size=inp.size, entry_price=inp.entry_price,
                               horizon_hours=inp.horizon_hours, risk_limit_usd=inp.risk_limit_usd, scenario=inp.scenario),
                    c, t, cv, inp.liquidation_price)
    pid = uuid.uuid4().hex[:10]
    res.update(id=pid, symbol=inp.symbol, scenario=inp.scenario, executed=None)
    DECISIONS[pid] = res
    LOG.appendleft({"kind": "protect", "id": pid, "time": time.time(), "symbol": inp.symbol, "decision": res["decision"],
                    "var95_usd": res["var95_usd"], "hedge": res.get("hedge"), "explanation": res["explanation"]})
    return res


class HedgeIn(BaseModel):
    protect_id: str


@app.post("/api/hedge")
def hedge(inp: HedgeIn):
    dec = DECISIONS.get(inp.protect_id)
    if not dec or not dec.get("hedge"):
        raise HTTPException(404, "No hedge prepared for this id")
    if dec["scenario"] != "live":
        raise HTTPException(400, "Replay scenarios are paper only.")
    if dec.get("executed"):
        raise HTTPException(409, "Hedge already sent.")
    h = dec["hedge"]
    order = client.place_order(dec["symbol"], h["side"], min(h["size"], MAX_ORDER_CONTRACTS), reduce_only=True,
                               client_order_id=f"sentinel-h-{dec['id']}")
    dec["executed"] = {"order_id": order.get("id"), "state": order.get("state"), "time": time.time()}
    LOG.appendleft({"kind": "order", "id": dec["id"], "time": time.time(), "symbol": dec["symbol"], "side": h["side"],
                    "size": h["size"], "reduce_only": True, "order_id": order.get("id"), "state": order.get("state"),
                    "avg_fill_price": order.get("average_fill_price")})
    return {"executed": dec["executed"], "delta_response": order}


# ------------------------------------------------------------------------------ TradingView webhook
@app.post("/webhook/{token}")
async def webhook(token: str, request: Request):
    """TradingView alert -> Sentinel check -> (auto) order on Delta.
    Body JSON: {"symbol":"BTCUSD","side":"buy","size":10,"leverage":10,"strategy":"ema_21_55",
                "alert_id":"{{timenow}}","equity_usd":1000,"risk_pct":1}"""
    if token != WEBHOOK_TOKEN:
        raise HTTPException(403, "bad webhook token")
    body = await request.json()
    body.setdefault("alert_id", f"tv-{int(time.time())}")
    if "qty" in body and "size" not in body:
        body["size"] = body.pop("qty")
    inp = CheckIn(**{k: v for k, v in body.items() if k in CheckIn.model_fields})
    res = _run_check(inp, "tradingview")
    out = {"decision": res["decision"], "approved": res["approved"], "explanation": res["explanation"], "id": res["id"]}
    if AUTO_EXECUTE and res["decision"] != "BLOCK" and client.has_keys:
        try:
            out["execution"] = _execute(res)["executed"]
        except (DeltaError, HTTPException) as e:
            out["execution_error"] = str(getattr(e, "detail", e))
    return out


# ------------------------------------------------------------------------------ log & value
@app.get("/api/log")
def log():
    out = []
    marks: dict[str, float] = {}
    for e in list(LOG)[:100]:
        e = dict(e)
        if e["kind"] == "decision" and e["decision"] == "BLOCK" and e.get("scenario") == "live":
            # paper-track the blocked trade: what would it have made so far?
            if e["symbol"] not in marks:
                try:
                    marks[e["symbol"]] = float(_ticker(e["symbol"])["mark_price"])
                except Exception:  # noqa: BLE001
                    marks[e["symbol"]] = e["price"]
            sgn = 1 if e["side"] == "buy" else -1
            e["paper_pnl_usd"] = round(sgn * (marks[e["symbol"]] / e["price"] - 1) * e["requested"]["notional_usd"], 2)
        out.append(e)
    return out


class ValueIn(BaseModel):
    symbol: str = "ALL"
    bot_users: int = Field(10000, ge=1, le=10_000_000)
    start_capital: float = Field(1000, gt=0)
    exposure: float = Field(3.0, gt=0, le=50)
    churn_loss_pct: float = Field(50, gt=0, lt=100)
    fee_rate_pct: float = Field(0.05, ge=0, le=1)


@app.post("/api/value")
def value(inp: ValueIn):
    syms = list(M.SYMBOLS) if inp.symbol == "ALL" else [inp.symbol]
    cs = [_contract(s, st) for s in syms for st in C.STRATEGIES]
    sim = V.simulate(cs, start_capital=inp.start_capital, exposure=inp.exposure,
                     churn_loss_pct=inp.churn_loss_pct, fee_rate_pct=inp.fee_rate_pct)
    return {"per_trader": sim, "platform": V.scale(sim, inp.bot_users)}


@app.get("/healthz")
def healthz():
    return {"ok": True}
