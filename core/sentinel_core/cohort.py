"""Value for Delta (separable): cohort simulation of Trading Bot users replayed on real Delta
history, with and without Sentinel.

Each simulated user starts on a random date, runs one strategy for one quarter (90 days) at a
fixed exposure, and QUITS when their cumulative loss crosses a personal pain threshold drawn
around ``churn_loss_pct``. Fees = volume x fee rate; lifetime = 1 / quarterly churn probability
(geometric); lifetime fees = quarterly fees / churn. Every assumption is an argument.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any

from .types import TradeRecord

DAY = 86400.0


@dataclass
class StrategyPath:
    key: str
    trades: list[TradeRecord]
    mults: list[float | None]


def _run_user(trades: list[tuple[TradeRecord, float]], capital: float, exposure: float, pain: float,
              start: float, window_days: int, use_guard: bool) -> tuple[bool, float, float, float]:
    eq, vol = capital, 0.0
    end = start + window_days * DAY
    quit_at = end
    for t, m in trades:
        mult = m if use_guard else 1.0
        if mult <= 0:
            continue
        notional = eq * exposure * mult
        vol += 2 * notional
        eq *= 1 + exposure * mult * t.ret
        if eq <= capital * (1 - pain):
            quit_at = t.exit_time
            return False, (quit_at - start) / DAY, vol, eq / capital - 1
    return True, window_days, vol, eq / capital - 1


def simulate(paths: list[StrategyPath], n_users: int = 750, start_capital: float = 1000.0, exposure: float = 3.0,
             churn_loss_pct: float = 50.0, pain_spread_pct: float = 10.0, window_days: int = 90,
             fee_rate_pct: float = 0.05, seed: int = 7) -> dict[str, Any]:
    rng = random.Random(seed)
    usable = [p for p in paths if sum(1 for m in p.mults if m is not None) >= 10]
    if not usable:
        return {"error": "not enough history"}
    users = []
    for _ in range(n_users):
        p = rng.choice(usable)
        ev = [(t, m) for t, m in zip(p.trades, p.mults) if m is not None]
        lo, hi = ev[0][0].entry_time, ev[-1][0].exit_time - window_days * DAY
        if hi <= lo:
            continue
        start = rng.uniform(lo, hi)
        pain = min(0.9, max(0.05, rng.gauss(churn_loss_pct, pain_spread_pct) / 100))
        window = [(t, m) for t, m in ev if t.entry_time >= start and t.exit_time <= start + window_days * DAY]
        users.append((p.key, start, pain, window))

    days_grid = list(range(0, window_days + 1, 5))
    out: dict[str, Any] = {}
    for mode in ("without", "with"):
        surv, active, vols, pnls, quit_days = 0, 0.0, 0.0, [], []
        for _, start, pain, window in users:
            s, d, v, pnl = _run_user(window, start_capital, exposure, pain, start, window_days, mode == "with")
            surv += s; active += d; vols += v; pnls.append(pnl); quit_days.append(window_days + 1 if s else d)
        n = max(len(users), 1)
        survival = surv / n
        churn = max(1 - survival, 1e-3)
        vol_q = vols / n
        fees_q = vol_q * fee_rate_pct / 100
        pnls.sort()
        out[mode] = {
            "survival_90d_pct": round(survival * 100, 1),
            "avg_active_days": round(active / n, 1),
            "expected_lifetime_quarters": round(1 / churn, 2),
            "volume_q1_usd": round(vol_q, 0),
            "fees_q1_usd": round(fees_q, 2),
            "lifetime_fees_usd": round(fees_q / churn, 2),
            "median_pnl_pct": round(pnls[len(pnls) // 2] * 100, 1) if pnls else 0.0,
            "survival_curve": [round(sum(1 for q in quit_days if q > g) / n * 100, 1) for g in days_grid],
        }
    w, g = out["without"], out["with"]
    out["change"] = {
        "survival_pts": round(g["survival_90d_pct"] - w["survival_90d_pct"], 1),
        "lifetime_quarters": round(g["expected_lifetime_quarters"] - w["expected_lifetime_quarters"], 2),
        "volume_q1_pct": _pct(g["volume_q1_usd"], w["volume_q1_usd"]),
        "lifetime_fees_pct": _pct(g["lifetime_fees_usd"], w["lifetime_fees_usd"]),
    }
    out["days_grid"] = days_grid
    out["assumptions"] = {"n_users": len(users), "start_capital_usd": start_capital, "exposure_x_equity": exposure,
                          "churn_loss_pct": churn_loss_pct, "pain_spread_pct": pain_spread_pct, "window_days": window_days,
                          "fee_rate_pct": fee_rate_pct, "seed": seed, "strategies": sorted({u[0] for u in users})}
    return out


def _pct(a: float, b: float) -> float | None:
    return round((a / b - 1) * 100, 1) if b else None


def platform_scale(sim: dict[str, Any], bot_users: int) -> dict[str, Any]:
    """Translate per-user results into platform totals for ``bot_users`` Trading Bot users."""
    res: dict[str, Any] = {}
    for mode in ("without", "with"):
        d = sim[mode]
        res[mode] = {"active_after_q1": int(bot_users * d["survival_90d_pct"] / 100),
                     "fees_q1_usd": bot_users * d["fees_q1_usd"], "lifetime_fees_usd": bot_users * d["lifetime_fees_usd"]}
    res["lifetime_fees_gain_usd"] = res["with"]["lifetime_fees_usd"] - res["without"]["lifetime_fees_usd"]
    res["bot_users"] = bot_users
    return res


def nan_safe(x: float) -> float | None:
    return None if x != x or math.isinf(x) else x
