"""HTTP routes. Thin: validate -> call service -> return JSON. No business logic here."""
from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from ..services.sentinel import SentinelService, ServiceError
from .schemas import (
    ChaosIn, CheckIn, ContractIn, ControlsIn, ExecuteIn, ExplainIn, HedgeIn, ProtectIn, ReplayIn, StrategyKey, Symbol,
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

    @v1.get("/account")
    def account() -> dict[str, Any]:
        return svc.account()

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
