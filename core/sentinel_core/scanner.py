"""Beta: Live Risk Scanner. Exchange-wide pre-trade risk, one row per perpetual.

For every instrument Sentinel estimates today's volatility from the 24h high/low range with the
Parkinson (1980) estimator, then applies the same liquidation-distance rule as the pre-trade guard:
the liquidation price should sit at least ``liq_min_sigmas`` daily moves away, so

    safe leverage = floor( 1 / (liq_min_sigmas * sigma_daily + maintenance_margin) )

Parkinson, M. (1980). "The Extreme Value Method for Estimating the Variance of the Rate of Return",
Journal of Business 53(1): sigma^2 = (ln(H/L))^2 / (4 ln 2). A single-day range estimate is noisy and
ignores overnight gaps (crypto trades 24/7, so gaps are small); results are labelled as estimates.
Pure function: input is Delta's ticker JSON, output is plain dicts.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from .config import DEFAULT_CONFIG, SentinelConfig

PARKINSON_K = math.sqrt(4 * math.log(2))      # 1.6651


def parkinson_sigma(high: float, low: float) -> float | None:
    """Daily volatility (fraction) from one day's high/low range."""
    if not (high > 0 and low > 0) or high < low:
        return None
    return math.log(high / low) / PARKINSON_K


def safe_leverage(sigma: float | None, mm: float, min_sigmas: float, max_lev: int) -> int | None:
    if sigma is None:
        return None
    return max(1, min(max_lev, int(1 / (min_sigmas * sigma + mm))))


def tier(sigma: float | None, spread_bps: float | None, turnover: float) -> str:
    """calm / elevated / extreme by daily volatility; 'thin' if the book is too thin to trust."""
    if spread_bps is not None and spread_bps > 25 or turnover < 50_000:
        return "thin"
    if sigma is None:
        return "unknown"
    return "calm" if sigma < 0.02 else ("elevated" if sigma < 0.05 else "extreme")


def _f(x: Any) -> float | None:
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def scan(tickers: Iterable[Mapping[str, Any]], cfg: SentinelConfig = DEFAULT_CONFIG) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for t in tickers:
        if t.get("contract_type") != "perpetual_futures":
            continue
        price = _f(t.get("mark_price"))
        if not price:
            continue
        hi, lo = _f(t.get("mark_high_24h")), _f(t.get("mark_low_24h"))
        sigma = parkinson_sigma(hi, lo) if hi and lo else None
        q = t.get("quotes") or {}
        bid, ask = _f(q.get("best_bid")), _f(q.get("best_ask"))
        spread = (ask - bid) / ((ask + bid) / 2) * 1e4 if bid and ask and ask >= bid else None
        fr = _f(t.get("funding_rate"))          # % per 8h (Delta)
        turnover = _f(t.get("turnover_usd")) or 0.0
        lev = safe_leverage(sigma, cfg.maintenance_margin, cfg.liq_min_sigmas, cfg.max_leverage)
        rows.append({
            "symbol": t["symbol"], "name": (t.get("description") or "").replace(" Perpetual", ""),
            "price": price, "change_24h_pct": _f(t.get("mark_change_24h")) or 0.0,
            "range_24h_pct": (hi / lo - 1) * 100 if hi and lo else None,
            "sigma_daily_pct": sigma * 100 if sigma is not None else None,
            "safe_leverage": lev,
            "funding_8h_pct": fr, "funding_annual_pct": fr * 3 * 365 if fr is not None else None,
            "spread_bps": spread, "volume_24h_usd": turnover, "oi_usd": _f(t.get("oi_value_usd")),
            "tier": tier(sigma, spread, turnover),
        })
    rows.sort(key=lambda r: -r["volume_24h_usd"])
    tiers: dict[str, int] = {}
    for r in rows:
        tiers[r["tier"]] = tiers.get(r["tier"], 0) + 1
    levs = sorted(r["safe_leverage"] for r in rows if r["safe_leverage"])
    return {
        "count": len(rows), "tiers": tiers,
        "median_safe_leverage": levs[len(levs) // 2] if levs else None,
        "rows": rows,
        "method": {"volatility": "Parkinson (1980) range estimator on Delta's 24h mark high/low",
                   "safe_leverage": f"liquidation ≥ {cfg.liq_min_sigmas:g} daily σ away, maintenance margin "
                                    f"{cfg.maintenance_margin * 100:g}% (assumed; per-product margins vary)",
                   "tiers": "calm σ<2% · elevated σ<5% · extreme σ≥5% · thin: spread>25 bps or volume<$50k",
                   "caveat": "single-day estimate; not investment advice"},
    }
