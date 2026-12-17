"""Stable, human-readable reason codes. Never rename a code once shipped; add new ones."""
from __future__ import annotations

REASONS: dict[str, str] = {
    # regime edge
    "REGIME_EDGE_POSITIVE": "Strategy has a positive expected edge in the current market regime.",
    "REGIME_EDGE_WEAK": "Strategy edge in this regime is within one standard error of zero.",
    "REGIME_EDGE_NEGATIVE": "Strategy has lost money in markets like this one.",
    "REGIME_WARMUP": "Not enough closed trades yet to trust the regime edge estimate.",
    "REGIME_UNDEFINED": "Not enough market history to classify the regime.",
    # drift
    "DRIFT_OK": "Live results are in line with the backtest contract.",
    "DRIFT_WARNING": "Live results are drifting below the backtest; strategy runs at reduced size.",
    "DRIFT_ALARM": "Live results breached the drift limit; strategy is paper-only.",
    # risk budget
    "RISK_BUDGET_OK": "A normal adverse move fits the account risk budget.",
    "RISK_BUDGET_EXCEEDED": "A normal adverse move would exceed the account risk budget.",
    # liquidation
    "LIQ_DISTANCE_OK": "Liquidation price is far enough away for today's volatility.",
    "LIQ_DISTANCE_TOO_SMALL": "At this leverage an ordinary day could liquidate the position.",
    "MARGIN_INSUFFICIENT": "Order needs more margin than the account has at a safe leverage.",
    # slippage
    "SLIPPAGE_OK": "Live order book is deep enough for this size.",
    "SLIPPAGE_TOO_HIGH": "Live order book is too thin for this size within the slippage limit.",
    "BOOK_UNAVAILABLE": "Order book not available (replay); slippage not checked.",
    # funding
    "FUNDING_OK": "Funding cost for this side is acceptable.",
    "FUNDING_EXPENSIVE": "This side is paying heavy funding.",
    "FUNDING_UNAVAILABLE": "Funding rate not available (replay).",
    # hygiene
    "ALERT_OK": "Alert is fresh and unique.",
    "ALERT_DUPLICATE": "This alert id was already handled; a second order is never created.",
    "ALERT_STALE": "Alert is too old; the price it was based on has moved.",
    # system
    "DATA_UNAVAILABLE": "Live market data could not be fetched; failing closed.",
    "DATA_STALE": "Live market data is stale; failing closed.",
    "INPUT_INVALID": "The alert failed validation; failing closed.",
    "KILL_SWITCH_ACTIVE": "Global kill switch is on; no new orders are sent.",
    "GUARD_TIMEOUT": "The guard did not answer in time; failing closed.",
    "MODE_OBSERVE": "Observe mode: Sentinel logged its verdict but the original order is passed through.",
    "MODE_RESIZE_ONLY": "Resize-only mode: a would-be block was downgraded to a minimum-size resize.",
    "MODE_OFF": "Guard is switched off for this webhook.",
    # position awareness / order entry
    "POSITION_REDUCE": "Part of this order closes an existing opposite position; that part is reduce-only and always allowed.",
    "POSITION_STACKING": "You already hold a position on this side; it counts against the risk budget.",
    "PRICE_FAT_FINGER": "Limit price is too far from the mark price.",
    "BRACKET_INVALID": "Stop-loss / take-profit are on the wrong side of the entry price.",
    # protector
    "VAR_WITHIN_BUDGET": "One-day 95% VaR is within the risk budget.",
    "VAR_EXCEEDS_BUDGET": "One-day 95% VaR exceeds the risk budget; reduce-only hedge proposed.",
    "NO_POSITION": "There is no open position to protect.",
}


def describe(code: str) -> str:
    return REASONS.get(code, code)
