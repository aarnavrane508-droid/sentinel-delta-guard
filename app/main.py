"""Sentinel: AI pre-trade risk guard for Delta Exchange Trading Bot + Algo Builder.

Run:   uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from sentinel_core import __version__ as core_version

from .adapters.delta_http import DeltaError
from .api.routes import build_router
from .api.security import SECURITY_HEADERS
from .observability import log, redact, setup_logging
from .services.sentinel import SentinelService, ServiceError
from .settings import load_settings

STATIC = Path(__file__).parent / "static"


def create_app(service: SentinelService | None = None, warm: bool = True) -> FastAPI:
    setup_logging()
    svc = service or SentinelService(load_settings())     # fails fast on bad config

    @asynccontextmanager
    async def lifespan(_: FastAPI):  # type: ignore[no-untyped-def]
        if warm:
            def _boot() -> None:
                svc.warm()
                if svc.ready:
                    svc.prewarm_studies()
            threading.Thread(target=_boot, daemon=True, name="warmup").start()
            if svc.watch.config().get("enabled"):
                svc.watch.start()
        log.info("sentinel started", extra={"event": "startup"})
        yield

    app = FastAPI(title="Sentinel for Delta Exchange", version="1.0.0", lifespan=lifespan,
                  description="Pre-trade risk guard: ALLOW / RESIZE / BLOCK / HEDGE with decision receipts.")
    app.state.svc = svc
    if svc.s.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(svc.s.cors_origins), allow_methods=["GET", "POST"],
                           allow_headers=["Content-Type"])

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        rid = request.headers.get("x-request-id", uuid.uuid4().hex[:12])[:32]
        t0 = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - t0) * 1000
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        response.headers["X-Request-ID"] = rid
        path = request.url.path
        if path.startswith("/webhook/"):
            path = "/webhook/***"
        svc.metrics.observe("http", ms)
        if not path.startswith("/static"):
            log.info("request", extra={"request_id": rid, "path": path, "status": response.status_code,
                                       "latency_ms": round(ms, 1)})
        return response

    def err(status: int, code: str, message: str, detail: Any = None) -> JSONResponse:
        body: dict[str, Any] = {"error": {"code": code, "message": message}}
        if detail is not None:
            body["error"]["detail"] = detail
        return JSONResponse(status_code=status, content=body)

    @app.exception_handler(ServiceError)
    async def _svc(_: Request, e: ServiceError) -> JSONResponse:
        return err(e.status, e.code, e.message, e.detail)

    @app.exception_handler(DeltaError)
    async def _delta(_: Request, e: DeltaError) -> JSONResponse:
        svc.metrics.inc("exchange.error")
        return err(502, "EXCHANGE_ERROR", e.friendly, {"delta_code": e.code})

    @app.exception_handler(RequestValidationError)
    async def _val(_: Request, e: RequestValidationError) -> JSONResponse:
        return err(422, "INPUT_INVALID", "request failed validation",
                   [{"field": ".".join(str(x) for x in d["loc"][1:]), "msg": d["msg"]} for d in e.errors()][:10])

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, e: StarletteHTTPException) -> JSONResponse:
        if isinstance(e.detail, dict):
            return err(e.status_code, e.detail.get("code", "HTTP_ERROR"), e.detail.get("message", ""))
        return err(e.status_code, "HTTP_ERROR", str(e.detail))

    @app.exception_handler(Exception)
    async def _any(_: Request, e: Exception) -> JSONResponse:
        log.error(f"unhandled {type(e).__name__}: {redact(str(e))[:300]}")
        return err(500, "INTERNAL", "Internal error. Sentinel does not retry automatically: check open orders and "
                                    "the activity log before acting again.")

    v1, hook = build_router(svc)
    app.include_router(v1)
    app.include_router(hook)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "core_version": core_version}

    @app.get("/ready")
    def ready() -> JSONResponse:
        ok = svc.ready
        return JSONResponse(status_code=200 if ok else 503,
                            content={"ready": ok, "warm_error": svc.warm_error, "breakers": {k: b.state for k, b in svc.http.breakers.items()}})

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def __getattr__(name: str) -> Any:   # lazy `app` so importing the module in tests doesn't need env config
    if name == "app":
        a = create_app()
        globals()["app"] = a
        return a
    raise AttributeError(name)
