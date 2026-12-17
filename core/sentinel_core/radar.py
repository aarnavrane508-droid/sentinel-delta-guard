"""Delta Risk Radar (separable, exchange-side view, SIMULATED).

Draws a synthetic population of bot orders (strategy, side, equity, leverage, size) from stated
distributions, runs every one through :func:`decide` against TODAY's live market snapshot and
each strategy's real track record, and aggregates how many Sentinel would shrink or block and
how much leveraged exposure / near-liquidation risk it removes. The population is simulated;
the market data and the decision engine are real.
"""
from __future__ import annotations

import math
import random
from collections.abc import Mapping
from typing import Any

from .config import DEFAULT_CONFIG, SentinelConfig
from .decide import decide
from .types import AccountState, Alert, GuardMode, MarketSnapshot, TrackRecord


def risk_radar(snapshots: Mapping[str, MarketSnapshot], tracks: Mapping[tuple[str, str], TrackRecord], now: float,
               n_orders: int = 750, seed: int = 11, cfg: SentinelConfig = DEFAULT_CONFIG) -> dict[str, Any]:
    rng = random.Random(seed)
    keys = list(tracks)
    counts = {"ALLOW": 0, "RESIZE": 0, "BLOCK": 0}
    req_notional = appr_notional = req_lev_notional = appr_lev_notional = 0.0
    near_liq_before = near_liq_after = 0
    codes: dict[str, int] = {}
    for i in range(n_orders):
        sym, strat = keys[rng.randrange(len(keys))]
        m = snapshots[sym]
        track = tracks[(sym, strat)]
        equity = math.exp(rng.uniform(math.log(200), math.log(20000)))
        lev = rng.choice([2, 3, 5, 5, 10, 10, 10, 20, 20, 25, 50, 100])
        frac = rng.uniform(0.2, 1.0)
        per = m.contract_value * m.price
        size = max(1, int(equity * lev * frac / per))
        side = "buy" if (track.current_signal > 0 if rng.random() < 0.7 else rng.random() < 0.5) else "sell"
        alert = Alert(f"radar-{seed}-{i}", f"sim-{i}", sym, side, min(size, cfg.max_order_contracts), lev, strat, now, now, "radar")
        acct = AccountState(f"sim-{i}", equity, risk_pct=rng.choice([1, 2, 2, 5]), max_slippage_bps=10)
        d = decide(alert, m, track, acct, cfg, GuardMode.FULL)
        counts[d.action] = counts.get(d.action, 0) + 1
        for c in d.reason_codes:
            codes[c] = codes.get(c, 0) + 1
        req_notional += d.requested.notional_usd
        appr_notional += d.approved.notional_usd
        req_lev_notional += d.requested.notional_usd * d.requested.leverage
        appr_lev_notional += d.approved.notional_usd * d.approved.leverage
        sig = m.regime.vol_daily if m.regime.vol_daily == m.regime.vol_daily else 0.03
        mm = m.maintenance_margin
        if (1 / lev - mm) < sig:
            near_liq_before += 1
            if d.approved.size > 0 and (1 / d.approved.leverage - mm) < sig:
                near_liq_after += 1
    n = max(n_orders, 1)
    return {
        "simulated": True, "n_orders": n_orders, "seed": seed,
        "actions": counts, "actions_pct": {k: round(v / n * 100, 1) for k, v in counts.items()},
        "notional_requested_usd": round(req_notional, 0), "notional_approved_usd": round(appr_notional, 0),
        "exposure_removed_pct": round((1 - appr_notional / req_notional) * 100, 1) if req_notional else 0.0,
        "near_liquidation_orders_before": near_liq_before, "near_liquidation_orders_after": near_liq_after,
        "top_reason_codes": sorted(codes.items(), key=lambda kv: -kv[1])[:6],
        "assumptions": {"equity_usd": "log-uniform 200..20,000", "leverage": "2x..100x, skewed to 10-20x",
                        "size": "20-100% of equity x leverage", "side": "70% follow strategy signal",
                        "near_liquidation": "liquidation distance < one daily sigma"},
    }
