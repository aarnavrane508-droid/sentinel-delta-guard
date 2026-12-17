"""``decide()``: combine the seven checks into ALLOW / RESIZE / BLOCK and apply the Trust Ladder.

HARD INVARIANTS (also re-checked in :mod:`sentinel_core.safety` at the order gateway):
  (a) approved size is never larger than requested;
  (b) hedges are always reduce-only (see protect.py);
  (c) a BLOCK carries approved size 0 and is never sent;
  (d) a repeated alert id is a hard BLOCK (one alert -> at most one order).
"""
from __future__ import annotations

import hashlib
import math
import time

from . import checks as C
from .config import DEFAULT_CONFIG, SentinelConfig
from .explain import receipt_en
from .types import (
    AccountState, Action, Alert, CheckResult, Decision, GuardMode, MarketSnapshot, OrderLeg, RegimeState, TrackRecord,
)

HARD_BLOCK_CODES = frozenset({"ALERT_DUPLICATE", "ALERT_STALE", "DATA_UNAVAILABLE", "DATA_STALE",
                              "KILL_SWITCH_ACTIVE", "INPUT_INVALID", "GUARD_TIMEOUT"})


def decision_id_for(alert: Alert) -> str:
    """Deterministic id of one evaluation attempt (tenant + alert id + receive time)."""
    return "d_" + hashlib.sha256(f"{alert.account_id}|{alert.alert_id}|{alert.received_time!r}".encode()).hexdigest()[:16]


def intent_id_for(account_id: str, alert_id: str) -> str:
    """Order-intent id: ONE per tenant + alert id, however many times the alert is retried.
    The order path claims this id atomically before sending (invariant d)."""
    return "i_" + hashlib.sha256(f"{account_id}|{alert_id}".encode()).hexdigest()[:16]


def _leg(side: str, size: int, lev: int, m: MarketSnapshot | None, reduce_only: bool = False) -> OrderLeg:
    px = (m.contract_value * m.price) if m else 0.0
    return OrderLeg(side, int(size), int(lev), round(size * px, 2), reduce_only)


def _validate(alert: Alert, cfg: SentinelConfig) -> str | None:
    if alert.side not in ("buy", "sell"):
        return "side must be buy or sell"
    if not isinstance(alert.size, int) or alert.size < 1:
        return "size must be a positive integer"
    if alert.size > cfg.max_order_contracts:
        return f"size above hard cap {cfg.max_order_contracts}"
    if not isinstance(alert.leverage, int) or not 1 <= alert.leverage <= 200:
        return "leverage must be 1..200"
    if not alert.alert_id:
        return "alert_id required"
    return None


def blocked(alert: Alert, code: str, message: str, cfg: SentinelConfig = DEFAULT_CONFIG,
            market: MarketSnapshot | None = None, mode: GuardMode = GuardMode.FULL) -> Decision:
    """A fail-closed BLOCK decision (data failure, kill switch, invalid input, timeout)."""
    regime = market.regime if market else RegimeState("", 1, 1, 4, "unknown", float("nan"), float("nan"), 0.0,
                                                      (0.0, 0.0), (0.0, 0.0), ok=False)
    chk = CheckResult("system", "System safety", "fail", code, message, "fail closed", "block", message, multiplier=0.0)
    req = _leg(alert.side, max(int(alert.size or 0), 0), max(int(alert.leverage or 1), 1), market)
    d = Decision(
        decision_id=decision_id_for(alert), alert_id=alert.alert_id, account_id=alert.account_id, symbol=alert.symbol,
        strategy=alert.strategy, computed_action=Action.BLOCK.value, action=Action.BLOCK.value, mode=mode.value,
        requested=req, approved=_leg(alert.side, 0, req.leverage, market), checks=[chk], reason_codes=[code],
        binding_check="System safety", receipt="", regime=regime, price=market.price if market else 0.0,
        config_version=cfg.fingerprint, fail_closed=True,
    )
    d.receipt = receipt_en(d)
    return d


def decide(alert: Alert, market: MarketSnapshot, track: TrackRecord, account: AccountState,
           config: SentinelConfig = DEFAULT_CONFIG, mode: GuardMode = GuardMode.FULL,
           kill_switch: bool = False) -> Decision:
    """Pure pre-trade decision from in-memory inputs. No I/O, no clock (time comes from ``alert``)."""
    t0 = time.perf_counter()
    cfg = config
    err = _validate(alert, cfg)
    if err:
        return blocked(alert, "INPUT_INVALID", err, cfg, market, mode)
    if kill_switch:
        return blocked(alert, "KILL_SWITCH_ACTIVE", "Global kill switch is on; no new orders are sent.", cfg, market, mode)
    if not market.is_replay and market.data_time and alert.received_time - market.data_time > cfg.max_data_age_seconds:
        age = alert.received_time - market.data_time
        return blocked(alert, "DATA_STALE", f"Live market data is {age:.0f}s old (limit {cfg.max_data_age_seconds:g}s).",
                       cfg, market, mode)
    if not (market.price > 0 and market.contract_value > 0):
        return blocked(alert, "DATA_UNAVAILABLE", "Market price or contract value missing.", cfg, market, mode)

    results: list[CheckResult] = [
        C.check_regime_edge(alert, market, track, cfg),
        C.check_drift(track, cfg),
        C.check_risk_budget(alert, market, account, cfg),
    ]
    liq, lev_final = C.check_liquidation(alert, market, account, cfg)
    results += [liq, C.check_slippage(alert, market, account), C.check_funding(alert, market, cfg),
                C.check_hygiene(alert, account, cfg)]

    size_req = alert.size
    hard = [c for c in results if c.reason_code in HARD_BLOCK_CODES]
    mult = math.prod(c.multiplier for c in results)
    size = int(math.floor(size_req * mult + 1e-9))
    for c in results:
        if c.cap is not None:
            size = min(size, c.cap)
    size = max(0, min(size, size_req, cfg.max_order_contracts))   # invariant (a)
    if hard:
        size = 0
    lev_final = min(lev_final, alert.leverage, cfg.max_leverage)
    if size < 1:
        computed = Action.BLOCK
    elif size < size_req or lev_final < alert.leverage:
        computed = Action.RESIZE
    else:
        computed = Action.ALLOW

    binding = _binding(results, size_req)
    codes = [c.reason_code for c in results if c.status in ("warn", "fail")] or ["REGIME_EDGE_POSITIVE"]

    # ---- Trust Ladder
    action, final_size, final_lev = computed, size, lev_final if size > 0 else alert.leverage
    if not hard and mode in (GuardMode.OBSERVE, GuardMode.OFF):
        action, final_size, final_lev = Action.ALLOW, size_req, alert.leverage
        codes.append("MODE_OBSERVE" if mode == GuardMode.OBSERVE else "MODE_OFF")
    elif not hard and mode == GuardMode.RESIZE_ONLY and computed == Action.BLOCK:
        floor = max(1, int(size_req * cfg.resize_only_floor_pct / 100))
        caps = [c.cap for c in results if c.cap is not None and c.cap >= 1]
        final_size = min([floor, size_req] + caps)
        final_lev = lev_final
        action = Action.RESIZE
        codes.append("MODE_RESIZE_ONLY")

    final_size = max(0, min(final_size, size_req))                # invariant (a), again after mode
    if action == Action.BLOCK:
        final_size = 0                                            # invariant (c)

    d = Decision(
        decision_id=decision_id_for(alert), alert_id=alert.alert_id, account_id=alert.account_id, symbol=alert.symbol,
        strategy=alert.strategy, computed_action=computed.value, action=action.value, mode=mode.value,
        requested=_leg(alert.side, size_req, alert.leverage, market),
        approved=_leg(alert.side, final_size, final_lev, market),
        checks=results, reason_codes=codes, binding_check=binding, receipt="", regime=market.regime,
        price=market.price, config_version=cfg.fingerprint, fail_closed=False,
    )
    d.receipt = receipt_en(d)
    d.latency_ms = round((time.perf_counter() - t0) * 1000, 3)
    return d


def _binding(results: list[CheckResult], size_req: int) -> str:
    """The check that most constrained the order (for the receipt headline)."""
    blockers = [c for c in results if c.multiplier == 0.0]
    if blockers:
        return blockers[0].name
    caps = [(c.cap, c.name) for c in results if c.cap is not None and c.cap < size_req]
    if caps:
        return min(caps)[1]
    shrink = sorted((c.multiplier, c.name) for c in results if c.multiplier < 1.0)
    if shrink:
        return shrink[0][1]
    lev = [c for c in results if c.id == "liq" and c.status == "warn"]
    return lev[0].name if lev else ""
