"""Application service: orchestrates sentinel_core with the adapters. No HTTP concerns here,
no decision logic either (that lives in sentinel_core)."""
from __future__ import annotations

import datetime as dt
import hashlib
import random
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any

from sentinel_core import (
    STRATEGIES, Alert, GuardMode, InvariantViolation, OrderExecutor, OrderIntent, Position, PreTradeGuard,
    approve_close, approve_hedge, approve_legs, approve_override, assess_position, receipt, replay, to_dict,
)
from sentinel_core import cohort as cohort_mod
from sentinel_core.config import SentinelConfig
from sentinel_core.decide import intent_id_for
from sentinel_core.explain import protection_receipt, structured
from sentinel_core.market import find_scenarios
from sentinel_core.radar import risk_radar
from sentinel_core.replay import edge_calibration, guard_multipliers
from sentinel_core.stats import cell_expectancy, edge_verdict
from sentinel_core.types import CheckResult, Decision, OrderLeg, RegimeState

from ..adapters.delta_adapters import CandleStore, ContractRegistry, DeltaAccounts, DeltaMarketData, DeltaOrderGateway
from ..adapters.delta_http import DeltaError, DeltaHTTP
from ..adapters.llm import AnthropicExplainer, RuleBasedExplainer
from ..adapters.sqlite_store import SQLiteStore
from ..observability import LogEventSink, Metrics, log
from ..settings import SYMBOLS, Settings

MODE_STRICTNESS = {"off": 0, "observe": 1, "resize_only": 2, "full": 3}
DECISION_MAX_AGE_S = 180


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, detail: Any = None):
        super().__init__(message)
        self.code, self.message, self.status, self.detail = code, message, status, detail


class WallClock:
    def now(self) -> float:
        return time.time()


def decision_from_dict(d: dict[str, Any]) -> Decision:
    reg = dict(d["regime"])
    reg["vol_cutoffs"] = tuple(reg["vol_cutoffs"])
    reg["eff_cutoffs"] = tuple(reg["eff_cutoffs"])
    for k in ("vol_hourly", "vol_daily"):
        if reg.get(k) is None:
            reg[k] = float("nan")
    return Decision(**{**d, "requested": OrderLeg(**d["requested"]), "approved": OrderLeg(**d["approved"]),
                       "checks": [CheckResult(**c) for c in d["checks"]], "regime": RegimeState(**reg)})


class SentinelService:
    def __init__(self, settings: Settings, http: DeltaHTTP | None = None, config: SentinelConfig | None = None) -> None:
        self.s = settings
        self.cfg = config or SentinelConfig(max_order_contracts=settings.max_order_contracts)
        self.http = http or DeltaHTTP(settings.trade_url, settings.delta_api_key, settings.delta_api_secret)
        self.metrics = Metrics()
        self.sink = LogEventSink(self.metrics)
        self.store = SQLiteStore(settings.db_path)
        self.candles = CandleStore(self.http, settings.history_days, settings.data_cache_dir)
        self.registry = ContractRegistry(self.candles, self.cfg)
        self.market = DeltaMarketData(self.http, self.registry)
        self.accounts = DeltaAccounts(self.http)
        self.gateway = DeltaOrderGateway(self.http, settings.max_order_contracts)
        self.guard = PreTradeGuard(self.market, self.registry, self.accounts, self.store, WallClock(), self.cfg, self.sink)
        self.executor = OrderExecutor(self.gateway, self.store, self.sink)
        from .nightwatch import NightWatch
        self.watch = NightWatch(self)
        self.explainer = AnthropicExplainer(settings.llm_api_key, settings.llm_model) if settings.llm_api_key \
            else RuleBasedExplainer()
        self._recent: OrderedDict[str, Decision] = OrderedDict()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self.ready = False
        self.warm_error: str | None = None

    # ------------------------------------------------------------------ lifecycle
    def prewarm_studies(self) -> None:
        """Night Watch history study takes ~15 s per symbol: the server pre-computes it after warm-up."""
        for sym in SYMBOLS:
            try:
                self.watch.study(sym)
            except Exception as e:  # noqa: BLE001 - optional; the endpoint computes on demand
                log.warning(f"night watch study pre-compute failed for {sym}: {e}")

    def warm(self) -> None:
        try:
            for sym in SYMBOLS:
                for st in STRATEGIES:
                    self.registry.bundle(sym, st)
            self.ready = True
            self.warm_error = None
        except Exception as e:  # noqa: BLE001
            self.warm_error = f"{type(e).__name__}: {e}"
            log.error(f"warm-up failed: {self.warm_error}")

    def _cached(self, key: str, ttl: float, fn: Any) -> Any:
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        v = fn()
        with self._lock:
            self._cache[key] = (time.time(), v)
        return v

    # ------------------------------------------------------------------ settings: kill switch, mode
    def controls(self) -> dict[str, Any]:
        return {"kill_switch": bool(self.store.get_setting("kill_switch", False)),
                "webhook_mode": self.store.get_setting("webhook_mode", "full"),
                "auto_execute": self.s.auto_execute}

    def set_controls(self, kill_switch: bool | None, webhook_mode: str | None) -> dict[str, Any]:
        if kill_switch is not None:
            self.store.set_setting("kill_switch", bool(kill_switch))
            self.sink.emit("control.kill_switch", {"on": bool(kill_switch)})
        if webhook_mode is not None:
            if webhook_mode not in MODE_STRICTNESS:
                raise ServiceError("INPUT_INVALID", "mode must be off|observe|resize_only|full")
            self.store.set_setting("webhook_mode", webhook_mode)
            self.sink.emit("control.webhook_mode", {"mode": webhook_mode})
        return self.controls()

    # ------------------------------------------------------------------ market / status
    _access_cache: tuple[float, dict[str, Any]] | None = None

    def account_access(self, max_age: float = 60.0) -> dict[str, Any]:
        """Can this server reach the trading account right now? Delta accepts a trading key only from
        whitelisted IPs, so on a new network the account calls fail while all market data still works.
        Returns the IP Delta sees, so the user can whitelist it in a minute. Cached for ``max_age`` s."""
        hit = self._access_cache
        if hit and time.time() - hit[0] < max_age:
            return hit[1]
        if not self.s.has_keys:
            res: dict[str, Any] = {"ok": False, "code": "no_api_key", "client_ip": None,
                                   "message": "No Delta API key on this server: market data and every analysis work; "
                                              "account features and orders are off."}
        else:
            try:
                self.http.wallet()
                res = {"ok": True, "code": None, "client_ip": None, "message": "Trading account connected."}
            except DeltaError as e:
                ctx = ((e.payload or {}).get("error") or {}).get("context") if isinstance(e.payload, dict) else None
                ip = (ctx or {}).get("client_ip") if isinstance(ctx, dict) else None
                if e.code == "ip_not_whitelisted_for_api_key":
                    msg = (f"This network's IP ({ip or 'unknown'}) is not on your Delta key's whitelist. Market data, charts, "
                           "checks, replays and the scanner keep working; to use the account and send orders, add this IP on "
                           "demo.delta.exchange → API Keys → Edit → IP whitelist (or move the server to a fixed Indian IP).")
                else:
                    msg = e.friendly
                res = {"ok": False, "code": e.code, "client_ip": ip, "message": msg}
        self._access_cache = (time.time(), res)
        return res

    def status(self) -> dict[str, Any]:
        fresh = {s: round(time.time() - t, 1) for s, t in self.market.last_snapshot.items()}
        return {**self.s.public_view(), "ready": self.ready, "warm_error": self.warm_error,
                "symbols": SYMBOLS, "strategies": {k: v[0] for k, v in STRATEGIES.items()},
                "config_version": self.cfg.fingerprint, "controls": self.controls(),
                "data_age_s": fresh, "candle_source": self.candles.source,
                "breakers": {k: b.state for k, b in self.http.breakers.items()},
                "webhook_path_hint": "/webhook/<WEBHOOK_TOKEN>", "metrics": self.metrics.snapshot(),
                "account_access": self.account_access()}

    def tickers(self) -> dict[str, Any]:
        """Live marks for every Delta India perpetual, largest 24h volume first (real data, ~5 s fresh)."""
        rows = []
        newest = 0.0
        for t in self.http.all_tickers():
            if t.get("contract_type") != "perpetual_futures" or not t.get("mark_price"):
                continue
            ts = float(t.get("timestamp") or 0) / 1e6
            newest = max(newest, ts)
            rows.append({"symbol": t["symbol"], "name": (t.get("description") or "").replace(" Perpetual", ""),
                         "price": float(t["mark_price"]), "change_24h_pct": float(t.get("mark_change_24h") or 0),
                         "volume_24h_usd": float(t.get("turnover_usd") or 0)})
        rows.sort(key=lambda r: -r["volume_24h_usd"])
        return {"count": len(rows), "data_time": newest, "data_age_s": round(time.time() - newest, 1) if newest else None,
                "tickers": rows}

    def quote(self, symbol: str) -> dict[str, Any]:
        """Per-second live quote: mark price plus the still-forming 1h candle from Delta (real OHLC)."""
        self._sym(symbol)
        t = self.http.public(f"/v2/tickers/{symbol}", ttl=0.8)
        now = int(time.time())
        hs = now // 3600 * 3600
        forming = None
        try:
            rows = self.http.public("/v2/history/candles", {"resolution": "1h", "symbol": symbol, "start": hs, "end": now + 60}, ttl=3.0)
            cur = next((r for r in rows if int(r["time"]) == hs), None)
            if cur:
                forming = {"time": hs, "open": float(cur["open"]), "high": float(cur["high"]), "low": float(cur["low"]),
                           "close": float(cur["close"])}
        except DeltaError:
            forming = None
        ts = float(t.get("timestamp") or 0) / 1e6
        return {"symbol": symbol, "mark_price": float(t["mark_price"]), "change_24h_pct": float(t.get("mark_change_24h") or 0),
                "funding_rate_pct_8h": float(t["funding_rate"]) if t.get("funding_rate") is not None else None,
                "high_24h": float(t["mark_high_24h"]) if t.get("mark_high_24h") else None,
                "low_24h": float(t["mark_low_24h"]) if t.get("mark_low_24h") else None,
                "volume_24h_usd": float(t.get("turnover_usd") or 0), "oi_usd": float(t.get("oi_value_usd") or 0),
                "data_time": ts, "data_age_s": round(time.time() - ts, 2) if ts else None, "forming": forming}

    def scanner(self) -> dict[str, Any]:
        """Beta: live risk scanner across every Delta India perpetual (see sentinel_core.scanner)."""
        from sentinel_core.scanner import scan
        out = scan(self.http.all_tickers(), self.cfg)
        out["as_of"] = time.time()
        return out

    def market_view(self, symbol: str) -> dict[str, Any]:
        self._sym(symbol)
        t = self.http.ticker(symbol)
        b = self.registry.any_bundle(symbol)
        snap = self.market.snapshot(symbol, time.time())
        tail = b.candles.iloc[-24 * 7:]
        book = snap.book
        return {
            "symbol": symbol, "mark_price": float(t["mark_price"]), "spot": float(t.get("spot_price") or 0),
            "change_24h_pct": float(t.get("mark_change_24h") or 0), "funding_rate_pct_8h": snap.funding_rate_pct_8h,
            "open_interest_usd": float(t.get("oi_value_usd") or 0), "volume_24h_usd": float(t.get("turnover_usd") or 0),
            "contract_value": snap.contract_value, "regime": to_dict(snap.regime), "data_time": snap.data_time,
            "data_age_s": round(time.time() - snap.data_time, 1),
            "candles": [{"time": int(ix.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
                        for ix, r in tail.iterrows()],
            "book": {"bids": [[lv.price, lv.size] for lv in (book.bids[:25] if book else [])],
                     "asks": [[lv.price, lv.size] for lv in (book.asks[:25] if book else [])]},
        }

    # ------------------------------------------------------------------ contract
    def contract(self, symbol: str, strategy: str) -> dict[str, Any]:
        self._sym(symbol, strategy)
        b = self.registry.bundle(symbol, strategy)
        c = to_dict(b.contract)
        key = f"saved:{symbol}:{strategy}:{c['history_to']}"
        if not self._cache.get(key):
            self.store.save_contract(c)
            self._cache[key] = (time.time(), True)
        now = b.candles.index[-1].timestamp()
        reg_now = to_dict(self.market.snapshot(symbol, time.time(), 1.0, b.candles.index[-1].isoformat()).regime)
        c["current_regime"] = reg_now
        c["current_signal"] = b.track_record_as_of(now).current_signal
        c["candle_source"] = self.candles.source.get(symbol)
        c["calibration"] = edge_calibration(b.trades, b.contract.contract_mean, b.contract.contract_std, self.cfg)
        return c

    def bench(self) -> dict[str, Any]:
        """Strategy Bench: every strategy x coin with grade, drift ladder and today's regime verdict.
        A strategy is auto-paused when drift reaches paper-only or its regime edge says block, and
        resumes automatically when CUSUM recovers or the regime changes (no manual step)."""
        rows = []
        now = time.time()
        for sym in SYMBOLS:
            reg = self.market.snapshot(sym, now, 1.0, self.registry.any_bundle(sym).candles.index[-1].isoformat()).regime
            for st in STRATEGIES:
                b = self.registry.bundle(sym, st)
                tr = b.track_record_as_of(b.candles.index[-1].timestamp())
                known = [t for t in tr.trades if t.ok]
                est = cell_expectancy([t.ret for t in known], [t.cell for t in known], reg.cell, self.cfg.eb_prior_strength)
                verdict = edge_verdict(est.shrunk_mean, est.std_error) if len(known) >= self.cfg.min_history_trades else "resize"
                drift_mode = b.contract.drift["mode"]
                if drift_mode == 0.0 or verdict == "block":
                    status, why = "PAUSED", ("drift alarm: paper-only until live results recover" if drift_mode == 0.0
                                             else f"negative edge in {reg.label}; resumes when the regime changes")
                elif drift_mode == 0.5 or verdict == "resize":
                    status, why = "HALF", ("drifting below backtest" if drift_mode == 0.5 else f"weak edge in {reg.label}")
                else:
                    status, why = "ACTIVE", f"positive edge in {reg.label}"
                rows.append({"symbol": sym, "strategy": st, "strategy_name": b.contract.strategy_name,
                             "grade": b.contract.grade, "drift": b.contract.drift["status"], "drift_level": b.contract.drift["level"],
                             "regime": reg.label, "edge_bps": round(est.shrunk_mean * 1e4, 1),
                             "se_bps": round(est.std_error * 1e4, 1), "n_cell": est.n_cell, "status": status, "why": why,
                             "signal": tr.current_signal})
        return {"rows": rows, "rule": "Auto-pause on drift alarm or negative regime edge; auto-resume when CUSUM returns "
                                      "to zero or the regime moves to a cell with positive edge.", "as_of": now}

    def scenarios(self, symbol: str, strategy: str) -> dict[str, Any]:
        self._sym(symbol, strategy)
        b = self.registry.bundle(symbol, strategy)
        return {"scenarios": find_scenarios(b.candles, b.regimes)}

    # ------------------------------------------------------------------ check / execute
    def live_position(self, symbol: str) -> int | None:
        """Signed live position on the trading account (None if no key or it cannot be read)."""
        if not self.s.has_keys:
            return None
        try:
            return sum(p.size for p in self.accounts.positions(self.s.default_account_id) if p.symbol == symbol)
        except DeltaError as e:
            log.warning(f"position read failed: {e.code}")
            return None

    def check(self, *, symbol: str, strategy: str, side: str, size: int, leverage: int, equity_usd: float,
              risk_pct: float, max_slippage_bps: float, mode: str = "full", vol_multiplier: float = 1.0,
              scenario: str = "live", alert_id: str | None = None, alert_age_s: float = 0.0,
              account_id: str | None = None, source: str = "web", trigger_time: float | None = None,
              order_type: str = "market_order", limit_price: float | None = None, stop_loss: float | None = None,
              take_profit: float | None = None, position: int | None = None) -> dict[str, Any]:
        self._sym(symbol, strategy)
        now = time.time()
        replay_time = None
        if scenario != "live":
            try:
                replay_time = dt.datetime.fromisoformat(scenario).isoformat()
            except ValueError as e:
                raise ServiceError("INPUT_INVALID", "scenario must be 'live' or an ISO timestamp") from e
        alert = Alert(alert_id or f"web-{uuid.uuid4().hex[:12]}", account_id or self.s.default_account_id, symbol, side,
                      int(size), int(leverage), strategy, trigger_time if trigger_time is not None else now - alert_age_s,
                      now, source, order_type, limit_price, stop_loss, take_profit)
        pos_source = "none"
        if position is None and replay_time is None:
            position = self.live_position(symbol)
            pos_source = f"live {self.s.delta_env} account" if position is not None else "unknown (no key): treated as flat"
        elif position is not None:
            pos_source = "given"
        intent = OrderIntent(alert, GuardMode(mode), vol_multiplier, replay_time, equity_usd, risk_pct, max_slippage_bps,
                             position or 0)
        t0 = time.perf_counter()
        verdict = self.guard.evaluate(intent, kill_switch=self.controls()["kill_switch"])
        self.metrics.observe("check", (time.perf_counter() - t0) * 1000)
        d = verdict.decision
        self.metrics.inc(f"decision.{d.action}")
        if d.fail_closed:
            self.metrics.inc("decision.fail_closed")
        with self._lock:
            self._recent[d.decision_id] = d
            while len(self._recent) > 500:
                self._recent.popitem(last=False)
        out = to_dict(d)
        out["receipts"] = {lang: receipt(d, lang) for lang in ("en", "hi", "hinglish")}
        out["explanation"] = structured(d)
        out["is_replay"] = replay_time is not None
        out["vol_multiplier"] = vol_multiplier
        out["source"] = source
        out["position_source"] = pos_source
        out["order"] = {"order_type": order_type, "limit_price": limit_price, "stop_loss": stop_loss, "take_profit": take_profit}
        out["market"] = {k: verdict.inputs.get("market", {}).get(k) for k in ("price_source", "funding_rate_pct_8h",
                                                                               "data_time", "contract_value")}
        return out

    def _decision(self, decision_id: str) -> tuple[Decision, dict[str, Any]]:
        row = self.store.get_decision(decision_id)
        if not row:
            raise ServiceError("NOT_FOUND", "unknown decision id", 404)
        with self._lock:
            d = self._recent.get(decision_id)
        return (d or decision_from_dict(row["decision"])), row

    def execute(self, decision_id: str) -> dict[str, Any]:
        """Send an approved decision to Delta: reduce-only close leg first (if any), then the guarded
        opening leg with the exact order type / limit / bracket that was checked. Never more than approved."""
        d, row = self._decision(decision_id)
        inputs = row.get("inputs", {})
        if inputs.get("replay_time"):
            raise ServiceError("REPLAY_PAPER_ONLY", "Replay scenarios are paper-only. Switch the scenario to Live to send orders.")
        if time.time() - row["created_at"] > DECISION_MAX_AGE_S:
            raise ServiceError("DECISION_EXPIRED", "This decision is older than 3 minutes; run the check again on fresh data.")
        if d.action == "BLOCK":
            raise ServiceError("BLOCKED", "Sentinel blocked this order, so it is not sent automatically. You can override it from the app with an explicit acknowledgement.", 409)
        if not self.s.has_keys:
            raise ServiceError("NO_API_KEY", "No Delta API key configured. Set DELTA_API_KEY and DELTA_API_SECRET "
                                             "(testnet Demo-account key) and restart.", 400)
        a = inputs.get("alert", {})
        try:
            legs = approve_legs(d, self.s.max_order_contracts, a.get("order_type", "market_order"), a.get("limit_price"),
                                a.get("stop_loss"), a.get("take_profit"))
        except InvariantViolation as e:
            raise ServiceError("INVARIANT", str(e), 409) from e
        if self.controls()["kill_switch"]:
            legs = [o for o in legs if o.reduce_only]
            if not legs:
                raise ServiceError("KILL_SWITCH_ACTIVE", "Global kill switch is on; no new exposure is sent.", 409)
        return self._send_legs(d, legs)

    def _send_legs(self, d: Decision, legs: list[Any]) -> dict[str, Any]:
        """Send approved legs in order (reduce-only close first). Delta allows one bracket per position, so
        with an existing position the SL/TP is attached to the position after the entry."""
        pending_bracket = None
        if d.existing_position != 0:
            import dataclasses as _dc
            for i, o in enumerate(legs):
                if o.kind in ("entry", "override") and (o.stop_loss or o.take_profit):
                    pending_bracket = (o.stop_loss, o.take_profit)
                    legs[i] = _dc.replace(o, stop_loss=None, take_profit=None)
        results: list[dict[str, Any]] = []
        for order in legs:
            res = self.executor.execute(order)
            if res.get("status") == "duplicate":
                results.append({"kind": order.kind, "idempotent": True, "previous": res.get("previous"),
                                "client_order_id": order.client_order_id})
                continue
            if res.get("status") == "error":
                err = str(res.get("error", ""))
                code = next((k for k in ("ip_not_whitelisted_for_api_key", "invalid_api_key", "Signature Mismatch",
                                         "SignatureExpired", "UnauthorizedApiAccess") if k in err), None)
                friendly = DeltaError("", code=code).friendly if code else err
                raise ServiceError("EXCHANGE_ERROR", friendly, 502, {"raw": err[:300], "intent_id": order.intent_id,
                                                                     "legs_sent": results})
            results.append({"kind": order.kind, "order": res.get("order"), "status": res.get("status"),
                            "sent": to_dict(order), "client_order_id": order.client_order_id})
        if results and all(r.get("idempotent") for r in results):
            return {"idempotent": True, "message": "This alert already produced its orders; nothing new was sent.",
                    "legs": results}
        if pending_bracket:
            try:
                br = self.http.set_position_bracket(d.symbol, *pending_bracket)
                results.append({"kind": "position_bracket", "status": "placed",
                                "stop_loss": (br.get("stop_loss_order") or {}).get("stop_price"),
                                "take_profit": (br.get("take_profit_order") or {}).get("stop_price")})
            except DeltaError as e:
                results.append({"kind": "position_bracket", "status": "error", "error": e.friendly})
        order_legs = [r for r in results if r.get("client_order_id")]
        last = order_legs[-1] if order_legs else {}
        return {"legs": results, "order": {"order": last.get("order")} if last.get("order") else None,
                "client_order_id": last.get("client_order_id")}

    OVERRIDE_LIMIT_PER_HOUR = 5

    def override(self, decision_id: str, acknowledgement: str, reason: str = "") -> dict[str, Any]:
        """Trader overrides a BLOCK/RESIZE and sends the original order. Explicit (typed OVERRIDE), logged,
        rate-limited, still one order per alert, and never for safety blocks."""
        d, row = self._decision(decision_id)
        inputs = row.get("inputs", {})
        if inputs.get("replay_time"):
            raise ServiceError("REPLAY_PAPER_ONLY", "Replay scenarios are paper-only.")
        if time.time() - row["created_at"] > DECISION_MAX_AGE_S:
            raise ServiceError("DECISION_EXPIRED", "This decision is older than 3 minutes; check the order again first.")
        if inputs.get("alert", {}).get("source") not in ("web", "chaos"):
            raise ServiceError("OVERRIDE_NOT_ALLOWED", "Only a person in the app can override; bot alerts never can.", 403)
        if self.controls()["kill_switch"]:
            raise ServiceError("KILL_SWITCH_ACTIVE", "The kill switch is on; overrides are disabled.", 409)
        if not self.s.has_keys:
            raise ServiceError("NO_API_KEY", "No Delta API key configured.")
        recent = self.store.count_overrides(d.account_id, time.time() - 3600)
        if recent >= self.OVERRIDE_LIMIT_PER_HOUR:
            raise ServiceError("OVERRIDE_LIMIT", f"Override limit reached ({self.OVERRIDE_LIMIT_PER_HOUR} per hour). "
                                                 "Take a break; this limit protects you on bad days.", 429)
        a = inputs.get("alert", {})
        try:
            legs = approve_override(d, self.s.max_order_contracts, acknowledgement, a.get("order_type", "market_order"),
                                    a.get("limit_price"), a.get("stop_loss"), a.get("take_profit"))
        except InvariantViolation as e:
            raise ServiceError("OVERRIDE_REFUSED", str(e), 409) from e
        info = structured(d)
        res = self._send_legs(d, legs)
        self.store.save_override({"decision_id": d.decision_id, "account_id": d.account_id, "alert_id": d.alert_id,
                                  "symbol": d.symbol, "side": d.requested.side, "requested_size": d.requested.size,
                                  "sentinel_size": d.approved.size if d.action != "BLOCK" else 0,
                                  "acknowledgement": acknowledgement.strip().upper(), "reason": reason[:300],
                                  "risks": info["override_risks"], "result": res})
        self.sink.emit("order.overridden", {"decision_id": d.decision_id, "from": d.approved.size, "to": d.requested.size,
                                            "verdict": d.action})
        res["override"] = {"accepted_risks": info["override_risks"], "overrides_last_hour": recent + 1,
                           "limit_per_hour": self.OVERRIDE_LIMIT_PER_HOUR}
        return res

    def journal(self, limit: int = 60) -> dict[str, Any]:
        """Every live trade decision on OUR platform: verdict, structured reason, orders sent (Delta ids),
        fill price and mark-to-market P&L; blocked trades get paper P&L; overrides are tracked."""
        decs = [r for r in self.store.journal_decisions(400) if not (r.get("inputs") or {}).get("replay_time")
                and (r.get("source") or "") not in ("radar",)]
        latest: dict[str, dict[str, Any]] = {}
        for r in decs:                                     # newest first: keep the latest decision per alert
            key = f"{r['account_id']}|{r['alert_id']}"
            if key not in latest and not r["decision"].get("fail_closed"):
                latest[key] = r
        rows = list(latest.values())[:limit * 4]
        ids = []
        for r in rows:
            base = intent_id_for(r["account_id"], r["alert_id"])
            ids += [base, base + "r"]
        intents = self.store.intents(ids)
        overrides = self.store.overridden_alerts()
        marks: dict[str, float] = {}
        for sym in SYMBOLS:
            try:
                marks[sym] = float(self.http.ticker(sym)["mark_price"])
            except DeltaError:
                pass
        out, summ = [], {"allowed": 0, "resized": 0, "blocked": 0, "overridden": 0, "override_pnl": 0.0,
                         "blocked_paper_pnl": 0.0, "executed_pnl": 0.0}
        for r in rows:
            d = r["decision"]
            cv = (r.get("inputs") or {}).get("market", {}).get("contract_value") or 0.0
            sgn = 1 if d["requested"]["side"] == "buy" else -1
            base = intent_id_for(r["account_id"], r["alert_id"])
            legs = []
            pnl = 0.0
            filled = False
            for iid in (base + "r", base):
                it = intents.get(iid)
                if not it:
                    continue
                o = ((it.get("result") or {}).get("order") or {})
                avg = float(o["average_fill_price"]) if o.get("average_fill_price") else None
                kind = ((it.get("payload") or {}).get("order") or {}).get("kind")
                legs.append({"kind": kind, "delta_order_id": o.get("id"), "state": o.get("state") or it.get("status"),
                             "size": o.get("size") or it.get("size"), "avg_fill": avg, "reduce_only": bool(it.get("reduce_only"))})
                if avg and kind != "reduce" and d["symbol"] in marks:
                    pnl += sgn * (marks[d["symbol"]] - avg) * int(o.get("size") or 0) * cv
                    filled = True
            ov = overrides.get(f"{r['account_id']}|{r['alert_id']}")
            if not legs and not ov and (r.get("source") or "web") == "web":
                continue                    # an unsent ticket preview is not a trade
            status = "overridden" if ov else ("sent" if legs else ("blocked" if d["action"] == "BLOCK" else "not sent"))
            paper = None
            if d["action"] == "BLOCK" and not legs and d["symbol"] in marks and d["price"]:
                paper = sgn * (marks[d["symbol"]] - d["price"]) * d["requested"]["size"] * cv
                summ["blocked_paper_pnl"] += paper
            summ[{"ALLOW": "allowed", "RESIZE": "resized", "BLOCK": "blocked"}[d["action"]]] += 1
            if ov:
                summ["overridden"] += 1
                summ["override_pnl"] += pnl
            elif filled:
                summ["executed_pnl"] += pnl
            out.append({"time": r["created_at"], "decision_id": r["decision_id"], "symbol": d["symbol"],
                        "side": d["requested"]["side"], "requested": d["requested"]["size"],
                        "sentinel_size": d["approved"]["size"], "verdict": d["action"], "mode": d["mode"],
                        "source": r.get("source"), "status": status, "headline": structured(decision_from_dict(d))["headline"],
                        "reason_codes": d["reason_codes"], "legs": legs, "entry_price": d["price"],
                        "mtm_pnl_usd": round(pnl, 2) if filled else None,
                        "paper_pnl_usd": round(paper, 2) if paper is not None else None,
                        "override": ov})
        out = out[:limit]
        for k in ("override_pnl", "blocked_paper_pnl", "executed_pnl"):
            summ[k] = round(summ[k], 2)
        return {"entries": out, "summary": summ, "marks": marks,
                "label": "Trades sent or overridden, plus every bot / TradingView alert. P&L is mark-to-market at the "
                         "current mark (testnet); blocked alerts show what they would have made or lost so far (paper)."}

    def close_position(self, symbol: str) -> dict[str, Any]:
        """Flatten one instrument with a reduce-only market order (allowed under the kill switch)."""
        self._sym(symbol)
        if not self.s.has_keys:
            raise ServiceError("NO_API_KEY", "No Delta API key configured.")
        pos = self.live_position(symbol)
        if not pos:
            raise ServiceError("NO_POSITION", f"No open {symbol} position on the {self.s.delta_env} account.")
        order = approve_close(self.s.default_account_id, symbol, pos, "c_" + uuid.uuid4().hex[:16], self.s.max_order_contracts)
        res = self.executor.execute(order)
        if res.get("status") == "error":
            raise ServiceError("EXCHANGE_ERROR", str(res.get("error")), 502)
        return {"closed": pos, "order": res.get("order"), "sent": to_dict(order)}

    def protect_position(self, symbol: str, stop_loss: float | None, take_profit: float | None) -> dict[str, Any]:
        """Stop-loss / take-profit on an existing position (reduce-only, Delta position bracket)."""
        self._sym(symbol)
        if not (stop_loss or take_profit):
            raise ServiceError("INPUT_INVALID", "give a stop_loss and/or take_profit")
        pos = self.live_position(symbol)
        if not pos:
            raise ServiceError("NO_POSITION", f"No open {symbol} position on the {self.s.delta_env} account.")
        mark = float(self.http.ticker(symbol)["mark_price"])
        long = pos > 0
        if stop_loss and (stop_loss >= mark if long else stop_loss <= mark):
            raise ServiceError("BRACKET_INVALID", f"For a {'long' if long else 'short'} the stop-loss must be "
                                                  f"{'below' if long else 'above'} the mark {mark:,.2f}.")
        if take_profit and (take_profit <= mark if long else take_profit >= mark):
            raise ServiceError("BRACKET_INVALID", f"For a {'long' if long else 'short'} the take-profit must be "
                                                  f"{'above' if long else 'below'} the mark {mark:,.2f}.")
        br = self.http.set_position_bracket(symbol, stop_loss, take_profit)
        self.sink.emit("position.bracket", {"symbol": symbol, "stop_loss": stop_loss, "take_profit": take_profit})
        return {"position": pos, "mark": mark, "stop_loss": (br.get("stop_loss_order") or {}).get("stop_price"),
                "take_profit": (br.get("take_profit_order") or {}).get("stop_price")}

    def open_orders(self) -> list[dict[str, Any]]:
        if not self.s.has_keys or not self.account_access(max_age=15.0)["ok"]:
            return []
        from ..adapters.delta_adapters import _order_view
        return [_order_view(o) for o in self.http.open_orders(list(SYMBOLS))]

    def cancel_order(self, symbol: str, order_id: int) -> dict[str, Any]:
        self._sym(symbol)
        if not self.s.has_keys:
            raise ServiceError("NO_API_KEY", "No Delta API key configured.")
        from ..adapters.delta_adapters import _order_view
        res = self.http.cancel_order(symbol, order_id)
        self.sink.emit("order.cancelled", {"order_id": order_id, "symbol": symbol})
        return {"cancelled": _order_view(res)}

    def trade_history(self) -> dict[str, Any]:
        """Orders and fills straight from Delta: the same ids the Delta portal shows."""
        if not self.s.has_keys:
            return {"orders": [], "fills": [], "api_key_configured": False}
        acc = self.account_access(max_age=15.0)
        if not acc["ok"]:
            return {"orders": [], "fills": [], "api_key_configured": True, "error": acc["message"], "client_ip": acc["client_ip"]}
        from ..adapters.delta_adapters import _order_view
        orders = [_order_view(o) for o in self.http.order_history(list(SYMBOLS))]
        fills = [{k: f.get(k) for k in ("id", "order_id", "side", "size", "price", "role", "commission", "created_at",
                                        "product_symbol")} for f in self.http.fills(list(SYMBOLS))]
        return {"orders": orders, "fills": fills, "env": self.s.delta_env,
                "portal": "https://demo.delta.exchange" if self.s.delta_env == "testnet" else "https://www.delta.exchange"}

    # ------------------------------------------------------------------ account / protect / hedge
    def account(self) -> dict[str, Any]:
        acc = self.account_access(max_age=15.0)
        if self.s.has_keys and not acc["ok"]:
            return {"api_key_configured": True, "positions": [], "equity_usd": None, "env": self.s.delta_env,
                    "error": acc["message"], "error_code": acc["code"], "client_ip": acc["client_ip"]}
        if not self.s.has_keys:
            return {"api_key_configured": False, "positions": [], "equity_usd": None, "env": self.s.delta_env}
        try:
            pos = self.accounts.positions(self.s.default_account_id)
            eq = self.accounts.wallet_equity()
            bal = self.http.wallet()
        except DeltaError as e:
            return {"api_key_configured": True, "error": e.friendly, "error_code": e.code, "positions": [],
                    "env": self.s.delta_env}
        return {"api_key_configured": True, "env": self.s.delta_env, "equity_usd": eq, "positions": to_dict(pos),
                "balances": [{"asset": b.get("asset_symbol"), "balance": b.get("balance"),
                              "available": b.get("available_balance")} for b in bal if float(b.get("balance") or 0)]}

    def protect(self, *, symbol: str, size: int, horizon_hours: float, risk_budget_usd: float,
                liquidation_price: float | None = None, entry_price: float | None = None, scenario: str = "live",
                vol_multiplier: float = 1.0, use_live_position: bool = False) -> dict[str, Any]:
        self._sym(symbol)
        source = "manual input"
        if use_live_position:
            live = [p for p in self.accounts.positions(self.s.default_account_id) if p.symbol == symbol]
            if not live:
                raise ServiceError("NO_POSITION", f"No open {symbol} position on the {self.s.delta_env} account.")
            size, liquidation_price, entry_price = live[0].size, live[0].liquidation_price, live[0].entry_price
            source = f"live {self.s.delta_env} position"
        replay_time = None if scenario == "live" else dt.datetime.fromisoformat(scenario).isoformat()
        try:
            snap = self.market.snapshot(symbol, time.time(), vol_multiplier, replay_time)
            rets = self.market.hourly_returns(symbol, replay_time)
        except Exception as e:  # noqa: BLE001 - fail closed: no plan without data
            raise ServiceError("DATA_UNAVAILABLE", f"Live data failed; cannot assess risk: {type(e).__name__}", 503) from e
        pos = Position(self.s.default_account_id, symbol, int(size), entry_price, liquidation_price, horizon_hours,
                       risk_budget_usd)
        plan = assess_position(pos, snap, rets, self.cfg)
        pid = "p_" + uuid.uuid4().hex[:16]
        out = to_dict(plan)
        out.update(plan_id=pid, position_source=source, is_replay=replay_time is not None, price=snap.price,
                   regime=to_dict(snap.regime), receipts={lg: protection_receipt(plan, lg) for lg in ("en", "hi", "hinglish")})
        self.store.save_protection(pid, out, {"position": to_dict(pos), "market": to_dict(snap),
                                              "config": self.cfg.to_dict(), "returns_n": len(rets)})
        if plan.action == "HEDGE":
            self.sink.emit("hedge.proposed", {"plan_id": pid, "size": plan.hedge.size if plan.hedge else 0})
        return out

    def hedge(self, plan_id: str) -> dict[str, Any]:
        row = self.store.get_protection(plan_id)
        if not row:
            raise ServiceError("NOT_FOUND", "unknown plan id", 404)
        p = row["plan"]
        if p.get("is_replay"):
            raise ServiceError("REPLAY_PAPER_ONLY", "Replay scenarios are paper-only.")
        if p["action"] != "HEDGE":
            raise ServiceError("NO_HEDGE", "No hedge was proposed for this plan.")
        if not self.s.has_keys:
            raise ServiceError("NO_API_KEY", "No Delta API key configured.")
        from sentinel_core.types import ProtectionPlan
        plan = ProtectionPlan(**{k: v for k, v in p.items() if k in ProtectionPlan.__dataclass_fields__})
        plan.hedge = OrderLeg(**p["hedge"])
        order = approve_hedge(plan, plan_id, self.s.max_order_contracts)   # always reduce_only=True
        res = self.executor.execute(order)
        if res.get("status") == "error":
            raise ServiceError("EXCHANGE_ERROR", str(res.get("error")), 502)
        return {"order": res, "sent": to_dict(order)}

    # ------------------------------------------------------------------ value / replay / radar
    def replay(self, symbol: str, strategy: str, notional_usd: float) -> dict[str, Any]:
        self._sym(symbol, strategy)
        b = self.registry.bundle(symbol, strategy)
        r = replay(b.trades, b.contract.contract_mean, b.contract.contract_std, self.cfg, notional_usd)
        r["strategy_name"] = b.contract.strategy_name
        r["grade"] = b.contract.grade
        return r

    def _paths(self) -> list[cohort_mod.StrategyPath]:
        def build() -> list[cohort_mod.StrategyPath]:
            out = []
            for sym in SYMBOLS:
                for st in STRATEGIES:
                    b = self.registry.bundle(sym, st)
                    out.append(cohort_mod.StrategyPath(f"{sym}:{st}", b.trades,
                                                       guard_multipliers(b.trades, b.contract.contract_mean,
                                                                         b.contract.contract_std, self.cfg)))
            return out
        return self._cached("paths", 600, build)

    def value(self, *, n_users: int, start_capital: float, exposure: float, churn_loss_pct: float,
              harsh_churn_pct: float, fee_rate_pct: float, bot_users: int, seed: int) -> dict[str, Any]:
        paths = self._paths()
        base = cohort_mod.simulate(paths, n_users, start_capital, exposure, churn_loss_pct, 10.0, 90, fee_rate_pct, seed)
        harsh = cohort_mod.simulate(paths, n_users, start_capital, exposure, harsh_churn_pct, 10.0, 90, fee_rate_pct, seed)
        if "error" in base or "error" in harsh:
            raise ServiceError("INSUFFICIENT_HISTORY", "Not enough Delta history to run the cohort model.", 503)
        return {"base": base, "harsh": harsh, "platform": cohort_mod.platform_scale(base, bot_users),
                "label": "Simulated on real Delta price history; user behaviour is modelled (see ASSUMPTIONS.md)."}

    def radar(self, seed: int | None = None) -> dict[str, Any]:
        seed = seed if seed is not None else int(time.strftime("%Y%m%d"))

        def build() -> dict[str, Any]:
            now = time.time()
            snaps = {s: self.market.snapshot(s, now) for s in SYMBOLS}
            tracks = {(s, st): self.registry.track_record(s, st, now) for s in SYMBOLS for st in STRATEGIES}
            r = risk_radar(snaps, tracks, now, 750, seed, self.cfg)
            r["regimes"] = {s: snaps[s].regime.label for s in SYMBOLS}
            r["generated_at"] = now
            return r
        return self._cached(f"radar:{seed}", 60, build)

    # ------------------------------------------------------------------ explain
    def explain(self, decision_id: str, lang: str, question: str | None) -> dict[str, Any]:
        d, _ = self._decision(decision_id)
        facts = {"action": d.action, "computed_action": d.computed_action, "mode": d.mode, "symbol": d.symbol,
                 "strategy": d.strategy, "requested": to_dict(d.requested), "approved": to_dict(d.approved),
                 "regime": d.regime.label, "binding_check": d.binding_check, "reason_codes": d.reason_codes,
                 "checks": [{"id": c.id, "name": c.name, "status": c.status, "summary": c.summary, "detail": c.detail,
                             "numbers": c.numbers} for c in d.checks],
                 "receipt": d.receipt, "receipts": {lg: receipt(d, lg) for lg in ("en", "hi", "hinglish")}}
        text, src = self.explainer.explain(to_dict(facts), lang, question)
        return {"text": text, "source": src, "lang": lang}

    # ------------------------------------------------------------------ chaos / webhook
    def chaos(self, scenario: str = "live") -> dict[str, Any]:
        """A random risky alert (server-side randomness: proves nothing is scripted)."""
        r = random.Random()
        kind = r.choice(["huge_size", "max_leverage", "stale", "against_regime", "duplicate", "thin_book"])
        sym = r.choice(list(SYMBOLS))
        params: dict[str, Any] = dict(symbol=sym, strategy=r.choice(list(STRATEGIES)), side=r.choice(["buy", "sell"]),
                                      size=r.randint(20, 400), leverage=r.choice([20, 25, 50, 100]),
                                      equity_usd=r.choice([300, 500, 1000, 2500]), risk_pct=r.choice([0.5, 1, 2]),
                                      max_slippage_bps=r.choice([2, 5, 10]), scenario=scenario, source="chaos")
        if kind == "huge_size":
            params["size"] = r.randint(800, 3000)
        if kind == "stale":
            params["alert_age_s"] = r.randint(120, 900)
        if kind == "thin_book":
            params["max_slippage_bps"] = 0.5
        if kind == "duplicate":
            aid = f"chaos-dup-{uuid.uuid4().hex[:8]}"
            self.check(**{**params, "alert_id": aid})
            params["alert_id"] = aid
        out = self.check(**params)
        out["chaos_kind"] = kind
        return out

    def webhook(self, payload: dict[str, Any], force_execute: bool = False) -> dict[str, Any]:
        """TradingView JSON -> guard -> (optional) testnet order. Bad input fails closed."""
        sym = str(payload.get("symbol", "")).upper().replace(".P", "").replace("PERP", "")
        strategy = payload.get("strategy") or payload.get("strategy_id")
        side = str(payload.get("side", "")).lower()
        try:
            size = int(float(payload.get("qty", payload.get("size", 0))))
            lev = int(float(payload.get("leverage", 10)))
        except (TypeError, ValueError) as e:
            raise ServiceError("INPUT_INVALID", "qty and leverage must be numbers") from e
        trig = _parse_time(payload.get("trigger_time"))
        stored = self.controls()["webhook_mode"]
        req_mode = str(payload.get("mode", stored))
        if req_mode not in MODE_STRICTNESS:
            req_mode = stored
        mode = max((stored, req_mode), key=lambda m: MODE_STRICTNESS[m])   # an alert can tighten, never loosen
        if sym not in SYMBOLS or strategy not in STRATEGIES or side not in ("buy", "sell") or not 1 <= size <= 100000 \
                or not 1 <= lev <= 200:
            raise ServiceError("INPUT_INVALID", f"symbol must be {list(SYMBOLS)}, strategy one of {list(STRATEGIES)}, "
                                                "side buy|sell, qty 1..100000, leverage 1..200")
        alert_id = str(payload.get("alert_id") or "tv-" + hashlib.sha256(
            f"{sym}|{side}|{size}|{payload.get('trigger_time')}|{strategy}".encode()).hexdigest()[:20])[:64]
        def _f(k: str) -> float | None:
            v = payload.get(k)
            try:
                return float(v) if v not in (None, "") else None
            except (TypeError, ValueError) as e:
                raise ServiceError("INPUT_INVALID", f"{k} must be a number") from e
        otype = "limit_order" if str(payload.get("order_type", "market")).startswith("limit") else "market_order"
        res = self.check(order_type=otype, limit_price=_f("limit_price") or _f("price") if otype == "limit_order" else None,
                         stop_loss=_f("stop_loss"), take_profit=_f("take_profit"),
                         symbol=sym, strategy=strategy, side=side, size=size, leverage=lev,
                         equity_usd=float(payload.get("equity_usd", 1000)), risk_pct=float(payload.get("risk_pct", 1)),
                         max_slippage_bps=float(payload.get("max_slippage_bps", 10)), mode=mode, alert_id=alert_id,
                         source="tradingview", trigger_time=trig if trig is not None else time.time())
        out = {"decision_id": res["decision_id"], "action": res["action"], "computed_action": res["computed_action"],
               "mode": mode, "approved": res["approved"], "reason_codes": res["reason_codes"], "receipt": res["receipt"]}
        if (self.s.auto_execute or force_execute) and res["action"] != "BLOCK" and self.s.has_keys:
            try:
                out["execution"] = self.execute(res["decision_id"])
            except ServiceError as e:
                out["execution_error"] = {"code": e.code, "message": e.message}
        return out

    def _sym(self, symbol: str, strategy: str | None = None) -> None:
        if symbol not in SYMBOLS:
            raise ServiceError("INPUT_INVALID", f"symbol must be one of {list(SYMBOLS)}")
        if strategy is not None and strategy not in STRATEGIES:
            raise ServiceError("INPUT_INVALID", f"strategy must be one of {list(STRATEGIES)}")


def _parse_time(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        f = float(v)
        return f / 1000 if f > 1e11 else f
    except (TypeError, ValueError):
        pass
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError as e:
        raise ServiceError("INPUT_INVALID", "trigger_time must be ISO-8601 or unix time") from e
