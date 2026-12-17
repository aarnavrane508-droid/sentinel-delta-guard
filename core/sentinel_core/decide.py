"""``decide()``: combine the seven checks into ALLOW / RESIZE / BLOCK and apply the Trust Ladder.

HARD INVARIANTS (also re-checked in :mod:`sentinel_core.safety` at the order gateway):
  (a) approved size is never larger than requested;
  (b) hedges are always reduce-only (see protect.py);
  (c) a BLOCK carries approved size 0 and is never sent automatically (bots can never send it; only a person's
      explicit, logged override can, and never for safety blocks; see safety.approve_override);
  (d) a repeated alert id is a hard BLOCK (one alert -> at most one order).
"""
from __future__ import annotations

import dataclasses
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
                              "KILL_SWITCH_ACTIVE", "INPUT_INVALID", "GUARD_TIMEOUT", "PRICE_FAT_FINGER",
                              "BRACKET_INVALID"})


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
    if alert.order_type not in ("market_order", "limit_order"):
        return "order_type must be market_order or limit_order"
    if alert.order_type == "limit_order" and not (alert.limit_price and alert.limit_price > 0):
        return "limit_order needs a positive limit_price"
    for name in ("limit_price", "stop_loss", "take_profit"):
        v = getattr(alert, name)
        if v is not None and not (v > 0 and v == v):
            return f"{name} must be positive"
    return None


def _price_checks(alert: Alert, market: MarketSnapshot, cfg: SentinelConfig) -> tuple[str, str] | None:
    """Fat-finger limit price and bracket sanity against the live mark. Returns (code, message) or None."""
    ref = alert.limit_price if alert.order_type == "limit_order" and alert.limit_price else market.price
    if alert.order_type == "limit_order" and alert.limit_price:
        dev = abs(alert.limit_price / market.price - 1) * 100
        if dev > cfg.max_limit_deviation_pct:
            return "PRICE_FAT_FINGER", (f"Limit {alert.limit_price:,.1f} is {dev:.1f}% from the mark {market.price:,.1f} "
                                        f"(limit {cfg.max_limit_deviation_pct:g}%).")
    buy = alert.side == "buy"
    if alert.stop_loss is not None and (alert.stop_loss >= ref if buy else alert.stop_loss <= ref):
        return "BRACKET_INVALID", f"A {'buy' if buy else 'sell'} stop-loss must be {'below' if buy else 'above'} {ref:,.1f}."
    if alert.take_profit is not None and (alert.take_profit <= ref if buy else alert.take_profit >= ref):
        return "BRACKET_INVALID", f"A {'buy' if buy else 'sell'} take-profit must be {'above' if buy else 'below'} {ref:,.1f}."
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
    """Pure pre-trade decision from in-memory inputs. No I/O, no clock (time comes from ``alert``).

    Position-aware: if the account holds an opposite position on this instrument, the part of the
    order that closes it is reduce-only and always allowed (it lowers risk, also under the kill
    switch); only the part that opens new exposure goes through the seven checks."""
    t0 = time.perf_counter()
    cfg = config
    err = _validate(alert, cfg)
    if err:
        return blocked(alert, "INPUT_INVALID", err, cfg, market, mode)
    if not market.is_replay and market.data_time and alert.received_time - market.data_time > cfg.max_data_age_seconds:
        age = alert.received_time - market.data_time
        return blocked(alert, "DATA_STALE", f"Live market data is {age:.0f}s old (limit {cfg.max_data_age_seconds:g}s).",
                       cfg, market, mode)
    if not (market.price > 0 and market.contract_value > 0):
        return blocked(alert, "DATA_UNAVAILABLE", "Market price or contract value missing.", cfg, market, mode)
    bad_price = _price_checks(alert, market, cfg)
    if bad_price:
        return blocked(alert, bad_price[0], bad_price[1], cfg, market, mode)

    size_req = alert.size
    pos = int(account.open_position_contracts or 0)
    sign = 1 if alert.side == "buy" else -1
    reduce = min(size_req, abs(pos)) if pos * sign < 0 else 0
    open_req = size_req - reduce

    hygiene = C.check_hygiene(alert, account, cfg)
    if hygiene.reason_code in HARD_BLOCK_CODES:          # duplicates / stale alerts never close or open anything
        return _finish(alert, market, cfg, mode, [hygiene], Action.BLOCK, Action.BLOCK, 0, alert.leverage, 0, pos,
                       [hygiene.reason_code], hygiene.name, t0)
    if kill_switch:
        if reduce == 0:
            return blocked(alert, "KILL_SWITCH_ACTIVE", "Global kill switch is on; no new orders are sent.", cfg, market, mode)
        ks = CheckResult("system", "Kill switch", "warn", "KILL_SWITCH_ACTIVE", "kill switch on",
                         "new exposure blocked, risk-reducing orders allowed", f"open {open_req} → 0",
                         "The kill switch blocks new exposure; closing your existing position is still allowed.")
        act = Action.ALLOW if open_req == 0 else Action.RESIZE
        return _finish(alert, market, cfg, mode, [ks, hygiene], act, act, reduce, alert.leverage, reduce, pos,
                       ["POSITION_REDUCE", "KILL_SWITCH_ACTIVE"], "Kill switch", t0)
    if open_req == 0:                                     # pure reduce: always allowed
        note = CheckResult("position", "Closes existing position", "pass", "POSITION_REDUCE",
                           f"closes {reduce} of your {abs(pos)}-contract {'long' if pos > 0 else 'short'}",
                           "risk-reducing orders are always allowed", "reduce-only",
                           "This order only reduces an existing position, so it is sent as reduce-only.")
        return _finish(alert, market, cfg, mode, [note, hygiene], Action.ALLOW, Action.ALLOW, reduce, alert.leverage,
                       reduce, pos, ["POSITION_REDUCE"], "", t0)

    a_open = dataclasses.replace(alert, size=open_req)
    results: list[CheckResult] = [
        C.check_regime_edge(a_open, market, track, cfg),
        C.check_drift(track, cfg),
        C.check_risk_budget(a_open, market, account, cfg),
    ]
    liq, lev_final = C.check_liquidation(a_open, market, account, cfg)
    results += [liq, C.check_slippage(a_open, market, account), C.check_funding(a_open, market, cfg), hygiene]
    if reduce:
        results.insert(0, CheckResult("position", "Closes existing position", "pass", "POSITION_REDUCE",
                                      f"first {reduce} contracts close your {abs(pos)}-contract "
                                      f"{'long' if pos > 0 else 'short'}; {open_req} open new exposure",
                                      "closing is always allowed; only the new exposure is checked", "reduce-only",
                                      "The closing part is sent reduce-only; the checks below apply to the "
                                      f"{open_req} contracts of new exposure."))

    hard = [c for c in results if c.reason_code in HARD_BLOCK_CODES]
    mult = math.prod(c.multiplier for c in results)
    size = int(math.floor(open_req * mult + 1e-9))
    for c in results:
        if c.cap is not None:
            size = min(size, c.cap)
    size = max(0, min(size, open_req, cfg.max_order_contracts))   # invariant (a)
    if hard:
        size = 0
    lev_final = min(lev_final, alert.leverage, cfg.max_leverage)
    total = reduce + size
    if total < 1:
        computed = Action.BLOCK
    elif size < open_req or (size > 0 and lev_final < alert.leverage):
        computed = Action.RESIZE
    else:
        computed = Action.ALLOW

    binding = _binding(results, open_req)
    codes = [c.reason_code for c in results if c.status in ("warn", "fail")] or ["REGIME_EDGE_POSITIVE"]
    if reduce:
        codes.insert(0, "POSITION_REDUCE")

    # ---- Trust Ladder (applies to the new-exposure part only)
    action, final_open, final_lev = computed, size, lev_final if size > 0 else alert.leverage
    if not hard and mode in (GuardMode.OBSERVE, GuardMode.OFF):
        action, final_open, final_lev = Action.ALLOW, open_req, alert.leverage
        codes.append("MODE_OBSERVE" if mode == GuardMode.OBSERVE else "MODE_OFF")
    elif not hard and mode == GuardMode.RESIZE_ONLY and size == 0:
        floor = max(1, int(open_req * cfg.resize_only_floor_pct / 100))
        caps = [c.cap for c in results if c.cap is not None and c.cap >= 1]
        final_open, final_lev, action = min([floor, open_req] + caps), lev_final, Action.RESIZE
        codes.append("MODE_RESIZE_ONLY")

    final_open = max(0, min(final_open, open_req))                 # invariant (a), again after mode
    if hard:
        reduce = 0 if any(c.reason_code in ("ALERT_DUPLICATE", "ALERT_STALE") for c in hard) else reduce
    final_total = reduce + final_open
    if final_total == 0:
        action = Action.BLOCK                                       # invariant (c)
    elif action == Action.BLOCK:
        action = Action.RESIZE                                      # opening blocked, closing still goes
    return _finish(alert, market, cfg, mode, results, computed, action, final_total, final_lev, reduce, pos, codes,
                   binding, t0)


def _finish(alert: Alert, market: MarketSnapshot, cfg: SentinelConfig, mode: GuardMode, results: list[CheckResult],
            computed: Action, action: Action, total: int, lev: int, reduce: int, pos: int, codes: list[str],
            binding: str, t0: float) -> Decision:
    total = max(0, min(total, alert.size))                          # invariant (a)
    if action == Action.BLOCK:
        total, reduce = 0, 0                                        # invariant (c)
    d = Decision(
        decision_id=decision_id_for(alert), alert_id=alert.alert_id, account_id=alert.account_id, symbol=alert.symbol,
        strategy=alert.strategy, computed_action=computed.value, action=action.value, mode=mode.value,
        requested=_leg(alert.side, alert.size, alert.leverage, market),
        approved=_leg(alert.side, total, lev, market),
        checks=results, reason_codes=codes, binding_check=binding, receipt="", regime=market.regime,
        price=market.price, config_version=cfg.fingerprint, fail_closed=False, reduce_size=min(reduce, total),
        existing_position=pos,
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
