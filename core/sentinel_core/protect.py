"""Position protector: EWMA volatility -> one-day (or horizon) 95% VaR -> reduce-only HEDGE.

VaR95 ≈ z * sigma_hourly * sqrt(horizon_hours) * |position value|, z = 1.65 (one-sided normal).
If VaR exceeds the risk budget, the hedge closes just enough contracts (reduce-only, opposite side)
to bring VaR inside budget. The hedge can never flip or enlarge the position (invariant b).
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from . import stats
from .config import DEFAULT_CONFIG, SentinelConfig
from .explain import protection_receipt
from .types import MarketSnapshot, OrderLeg, Position, ProtectionPlan


def assess_position(position: Position, market: MarketSnapshot, hourly_returns: Sequence[float],
                    config: SentinelConfig = DEFAULT_CONFIG) -> ProtectionPlan:
    cfg = config
    ewma = stats.ewma_sigma(list(hourly_returns), cfg.ewma_lambda)
    reg_sig = market.regime.vol_hourly if market.regime.vol_hourly == market.regime.vol_hourly else 0.0
    sig_h = max(ewma, reg_sig)
    if market.regime.vol_tercile == 2:
        sig_h *= cfg.high_vol_tail_multiplier
    size = int(position.size)
    notional = abs(size) * market.contract_value * market.price
    v = stats.var95(notional, sig_h, position.horizon_hours, cfg.var_z)
    liq_sig = None
    if position.liquidation_price and market.price > 0 and sig_h > 0:
        d = abs(market.price - position.liquidation_price) / market.price
        liq_sig = round(d / (sig_h * math.sqrt(position.horizon_hours)), 2)

    base: dict[str, Any] = dict(account_id=position.account_id, symbol=position.symbol, position_size=size,
                notional_usd=round(notional, 2), sigma_hourly=sig_h, sigma_daily=sig_h * math.sqrt(24),
                var95_usd=round(v, 2), horizon_hours=position.horizon_hours,
                risk_budget_usd=position.risk_budget_usd, liq_distance_sigmas=liq_sig)
    if size == 0:
        plan = ProtectionPlan(action="NONE", hedge=None, remaining_size=0, reason_codes=["NO_POSITION"], receipt="", **base)
    elif v <= position.risk_budget_usd:
        plan = ProtectionPlan(action="HOLD", hedge=None, remaining_size=size, reason_codes=["VAR_WITHIN_BUDGET"],
                              receipt="", **base)
    else:
        keep = int(math.floor(abs(size) * position.risk_budget_usd / v))
        hedge_size = abs(size) - keep
        hedge_size = max(0, min(hedge_size, abs(size)))            # never larger than the position
        side = "sell" if size > 0 else "buy"
        per = market.contract_value * market.price
        hedge = OrderLeg(side, hedge_size, 1, round(hedge_size * per, 2), reduce_only=True)  # invariant (b)
        plan = ProtectionPlan(action="HEDGE", hedge=hedge, remaining_size=keep if size > 0 else -keep,
                              reason_codes=["VAR_EXCEEDS_BUDGET"], receipt="", **base)
    plan.receipt = protection_receipt(plan)
    return plan
