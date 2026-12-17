"""HTTP routes. Thin: validate -> call service -> return JSON. No business logic here."""
from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from ..services.sentinel import SentinelService, ServiceError
from .schemas import (
    CancelIn, ChaosIn, CheckIn, ClosePositionIn, OverrideIn, WatchActIn, WatchConfigIn, WatchReplayIn, PositionBracketIn, SimulateWebhookIn, ContractIn, ControlsIn, ExecuteIn, ExplainIn, HedgeIn, ProtectIn, ReplayIn, StrategyKey, Symbol,
    ValueIn,
)
from .security import MAX_WEBHOOK_BYTES, RateLimiter, hmac_ok, token_ok


def build_router(svc: SentinelService) -> tuple[APIRouter, APIRouter]:
    v1 = APIRouter(prefix="/api/v1", tags=["sentinel v1"])
    hook = APIRouter(tags=["webhook"])
    limiter = RateLimiter(svc.s.webhook_rate_per_min)

    @v1.get("/status")
    def status() -> dict[str, Any]:
        return svc.status()

    @v1.get("/quote/{symbol}")
    def quote(symbol: Symbol) -> dict[str, Any]:
        return svc.quote(symbol)

    @v1.get("/beta/scanner")
    def beta_scanner() -> dict[str, Any]:
        return svc.scanner()

    @v1.get("/tickers")
    def tickers() -> dict[str, Any]:
        return svc.tickers()

    @v1.get("/market/{symbol}")
    def market(symbol: Symbol) -> dict[str, Any]:
        return svc.market_view(symbol)

    @v1.get("/scenarios")
    def scenarios(symbol: Symbol = "BTCUSD", strategy: StrategyKey = "ema_21_55") -> dict[str, Any]:
        return svc.scenarios(symbol, strategy)

    @v1.post("/contract")
    def contract(body: ContractIn) -> dict[str, Any]:
        return svc.contract(body.symbol, body.strategy)

    @v1.get("/bench")
    def bench() -> dict[str, Any]:
        return svc.bench()

    @v1.post("/check")
    def check(body: CheckIn) -> dict[str, Any]:
        return svc.check(**body.model_dump())

    @v1.post("/chaos")
    def chaos(body: ChaosIn) -> dict[str, Any]:
        return svc.chaos(body.scenario)

    @v1.post("/execute")
    def execute(body: ExecuteIn) -> dict[str, Any]:
        return svc.execute(body.decision_id)

    @v1.post("/override")
    def override(body: OverrideIn) -> dict[str, Any]:
        """Send the original order despite a BLOCK/RESIZE: typed acknowledgement, logged, rate-limited, never
        for safety blocks, never from bots."""
        return svc.override(body.decision_id, body.acknowledgement, body.reason)

    @v1.get("/journal")
    def journal() -> dict[str, Any]:
        return svc.journal()

    # ---- Night Watch
    @v1.get("/watch")
    def watch_status() -> dict[str, Any]:
        return svc.watch.status()

    @v1.post("/watch/config")
    def watch_config(body: WatchConfigIn) -> dict[str, Any]:
        try:
            return svc.watch.set_config(**body.model_dump())
        except ValueError as e:
            raise ServiceError("INPUT_INVALID", str(e)) from e

    @v1.post("/watch/tick")
    def watch_tick() -> dict[str, Any]:
        """Check now (also what the background loop runs every 30 s)."""
        try:
            return svc.watch.tick()
        except ValueError as e:
            raise ServiceError("NO_API_KEY", str(e)) from e

    @v1.post("/watch/act")
    def watch_act(body: WatchActIn) -> dict[str, Any]:
        try:
            return svc.watch.act(body.action_id)
        except KeyError as e:
            raise ServiceError("NOT_FOUND", str(e.args[0]), 404) from e
        except ValueError as e:
            raise ServiceError("POSITION_CHANGED", str(e), 409) from e

    @v1.get("/watch/brief")
    def watch_brief(hours: float = 12.0, lang: str = "en") -> dict[str, Any]:
        return svc.watch.brief(max(1.0, min(hours, 168.0)), lang)

    @v1.get("/watch/nights/{symbol}")
    def watch_nights(symbol: Symbol) -> list[dict[str, Any]]:
        return svc.watch.nights(symbol)

    @v1.post("/watch/replay")
    def watch_replay(body: WatchReplayIn) -> dict[str, Any]:
        try:
            return svc.watch.replay(**body.model_dump())
        except ValueError as e:
            raise ServiceError("INPUT_INVALID", str(e)) from e

    @v1.get("/watch/study/{symbol}")
    def watch_study(symbol: Symbol) -> dict[str, Any]:
        return svc.watch.study(symbol)

    @v1.get("/account")
    def account() -> dict[str, Any]:
        return svc.account()

    @v1.get("/orders/open")
    def open_orders() -> list[dict[str, Any]]:
        return svc.open_orders()

    @v1.post("/orders/cancel")
    def cancel(body: CancelIn) -> dict[str, Any]:
        return svc.cancel_order(body.symbol, body.order_id)

    @v1.post("/position/close")
    def close_position(body: ClosePositionIn) -> dict[str, Any]:
        return svc.close_position(body.symbol)

    @v1.post("/position/bracket")
    def position_bracket(body: PositionBracketIn) -> dict[str, Any]:
        return svc.protect_position(body.symbol, body.stop_loss, body.take_profit)

    @v1.get("/trades")
    def trades() -> dict[str, Any]:
        return svc.trade_history()

    @v1.post("/webhook/simulate")
    def simulate_webhook(body: SimulateWebhookIn) -> dict[str, Any]:
        """Runs the same handler as POST /webhook/{token}; `execute` sends approved orders to testnet."""
        payload = body.model_dump(exclude={"execute"}, exclude_none=True)
        payload["trigger_time"] = str(int(time.time()))
        return svc.webhook(payload, force_execute=body.execute)

    @v1.post("/protect")
    def protect(body: ProtectIn) -> dict[str, Any]:
        return svc.protect(**body.model_dump())

    @v1.post("/hedge")
    def hedge(body: HedgeIn) -> dict[str, Any]:
        return svc.hedge(body.plan_id)

    @v1.post("/value")
    def value(body: ValueIn) -> dict[str, Any]:
        return svc.value(**body.model_dump())

    @v1.post("/replay")
    def replay(body: ReplayIn) -> dict[str, Any]:
        return svc.replay(body.symbol, body.strategy, body.notional_usd)

    @v1.post("/explain")
    def explain(body: ExplainIn) -> dict[str, Any]:
        return svc.explain(body.decision_id, body.lang, body.question)

    @v1.get("/log")
    def log_(limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
        return svc.store.activity(limit)

    @v1.get("/decisions/{decision_id}")
    def decision(decision_id: str) -> dict[str, Any]:
        row = svc.store.get_decision(decision_id)
        if not row:
            raise ServiceError("NOT_FOUND", "unknown decision id", 404)
        return row

    @v1.get("/radar")
    def radar(seed: int | None = Query(None, ge=0, le=99_999_999)) -> dict[str, Any]:
        return svc.radar(seed)

    @v1.get("/controls")
    def controls() -> dict[str, Any]:
        return svc.controls()

    @v1.post("/controls")
    def set_controls(body: ControlsIn) -> dict[str, Any]:
        return svc.set_controls(body.kill_switch, body.webhook_mode)

    @v1.get("/metrics")
    def metrics() -> dict[str, Any]:
        return {**svc.metrics.snapshot(), "decisions_by_action": svc.store.counts(), "events": list(svc.sink.tail)[:30]}

    @hook.post("/webhook/{token}")
    async def webhook(token: str, request: Request) -> dict[str, Any]:
        """TradingView alert receiver. Auth: secret token in path (constant-time compare) plus optional
        HMAC header; body <= 8 KB; per-IP rate limit. Body example:
        {"symbol":"BTCUSD","side":"buy","qty":"10","trigger_time":"{{timenow}}","strategy":"ema_21_55","leverage":10}"""
        ip = request.client.host if request.client else "?"
        if not token_ok(token, svc.s.webhook_token):
            svc.metrics.inc("webhook.bad_token")
            raise HTTPException(403, detail={"code": "BAD_TOKEN", "message": "invalid webhook token"})
        if not limiter.allow(ip):
            raise HTTPException(429, detail={"code": "RATE_LIMITED", "message": "too many alerts"})
        if int(request.headers.get("content-length") or 0) > MAX_WEBHOOK_BYTES:
            raise HTTPException(413, detail={"code": "TOO_LARGE", "message": "alert body too large"})
        body = await request.body()
        if len(body) > MAX_WEBHOOK_BYTES:
            raise HTTPException(413, detail={"code": "TOO_LARGE", "message": "alert body too large"})
        ok, why = hmac_ok(svc.s.webhook_hmac_secret, body, request.headers.get("x-sentinel-signature"),
                          request.headers.get("x-sentinel-timestamp"), time.time())
        if not ok:
            raise HTTPException(401, detail={"code": "BAD_SIGNATURE", "message": why})
        try:
            payload = json.loads(body or b"{}")
            if not isinstance(payload, dict):
                raise ValueError
        except ValueError as e:
            raise HTTPException(400, detail={"code": "INPUT_INVALID", "message": "body must be a JSON object"}) from e
        svc.metrics.inc("webhook.received")
        return await run_in_threadpool(svc.webhook, payload)

    return v1, hook
