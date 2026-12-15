"""Pre-Trade Guard + Position Protector.

Every alert is checked against: the strategy's own regime edge (Health Contract), its drift status,
the trader's risk budget, liquidation distance vs current volatility, order-book depth (slippage),
funding cost, and alert hygiene. The guard can only SHRINK, DELAY or BLOCK; it never sizes up.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .contract import Contract, regime_action
from .market import regime_at

MAINT_MARGIN = 0.005     # approx maintenance margin for BTC/ETH perps
LIQ_SIGMAS = 3.0         # liquidation price must sit >= 3 daily sigmas away
STOP_SIGMAS = 2.0        # risk budget assumes a stop ~2 daily sigmas away
FUNDING_WARN = 0.05      # % per 8h paid by the position -> trim size
STALE_SEC = 60
DUP_WINDOW_SEC = 600

_seen_alerts: dict[str, float] = {}


@dataclass
class Alert:
    symbol: str = "BTCUSD"
    strategy: str = "ema_21_55"
    side: str = "buy"
    size: int = 50                  # contracts
    leverage: int = 20
    equity_usd: float = 1000.0
    risk_pct: float = 1.0           # % of equity the trader accepts losing per trade
    max_slippage_bps: float = 10.0
    scenario: str = "live"          # "live" or an ISO timestamp to replay
    alert_id: str | None = None
    alert_age_sec: float = 0.0
    source: str = "web"


@dataclass
class Check:
    id: str
    name: str
    status: str              # pass | warn | fail | info
    value: str
    rule: str
    effect: str = ""
    detail: str = ""


def _book_slippage(book: dict, side: str, size: int, mid: float) -> tuple[float, int]:
    """Average-fill slippage (bps) for `size` contracts, and the largest size within the book."""
    levels = book["sell"] if side == "buy" else book["buy"]
    filled, cost = 0, 0.0
    for lv in levels:
        take = min(int(lv["size"]), size - filled)
        cost += take * float(lv["price"])
        filled += take
        if filled >= size:
            break
    if filled == 0:
        return float("inf"), 0
    avg = cost / filled
    bps = abs(avg / mid - 1) * 1e4
    return (bps if filled >= size else float("inf")), sum(int(l["size"]) for l in levels)


def _max_size_for_slippage(book: dict, side: str, mid: float, max_bps: float, upto: int) -> int:
    lo, hi = 0, upto
    while lo < hi:
        m = (lo + hi + 1) // 2
        if _book_slippage(book, side, m, mid)[0] <= max_bps:
            lo = m
        else:
            hi = m - 1
    return lo


def evaluate(alert: Alert, contract: Contract, ticker: dict | None, book: dict | None, contract_value: float) -> dict:
    t0 = time.perf_counter()
    replay = alert.scenario != "live"
    ts = pd.Timestamp(alert.scenario) if replay else None
    if ts is not None and ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    reg = regime_at(contract.reg, ts)
    if replay:
        price = float(contract.df.close.loc[:ts].iloc[-1])
        price_src = f"1h close at {reg['time'][:16]} UTC (replay)"
    else:
        price = float(ticker["mark_price"])
        price_src = "live mark price"
    size_req, lev_req = max(int(alert.size), 0), max(int(alert.leverage), 1)
    notional = size_req * contract_value * price
    sig_d = reg["vol_daily_pct"] / 100
    checks: list[Check] = []
    mults: dict[str, float] = {}
    caps: dict[str, int] = {}

    # 1. alert hygiene ------------------------------------------------------------------
    hygiene_block = False
    now = time.time()
    for k in [k for k, v in _seen_alerts.items() if now - v > DUP_WINDOW_SEC]:
        _seen_alerts.pop(k, None)
    if alert.alert_id and alert.alert_id in _seen_alerts:
        hygiene_block = True
        checks.append(Check("dup", "Duplicate alert", "fail", f"id {alert.alert_id}", "same alert id within 10 min",
                            "block", "TradingView re-fired an alert that was already handled."))
    elif alert.alert_age_sec > STALE_SEC:
        hygiene_block = True
        checks.append(Check("stale", "Stale alert", "fail", f"{alert.alert_age_sec:.0f}s old", f"≤ {STALE_SEC}s",
                            "block", "The signal is too old; the price it was based on has moved."))
    else:
        checks.append(Check("hygiene", "Alert hygiene", "pass", "fresh, unique", f"≤ {STALE_SEC}s, no repeat id"))
    if alert.alert_id:
        _seen_alerts[alert.alert_id] = now

    # 2. regime edge (Health Contract memory) ---------------------------------------------
    exp = contract.expectancy_now(reg["cell"], ts)
    act, m = regime_action(exp["edge"], exp["se"])
    mults["regime"] = m
    st = {"allow": "pass", "resize": "warn", "block": "fail"}[act]
    cm = f"{exp['cell_mean']*100:+.2f}%" if exp["cell_mean"] is not None else "n/a"
    checks.append(Check("regime", "Strategy edge in this regime", st,
                        f"{exp['edge']*100:+.2f}% ± {exp['se']*100:.2f}% / trade",
                        "edge > 0 allow · > −1 SE half · else block",
                        {"allow": "×1", "resize": "×0.5", "block": "×0 (block)"}[act],
                        f"{exp['n_cell']} past trades of {contract.name} in '{reg['label']}' averaged {cm} "
                        f"(all regimes: {exp['global_mean']*100:+.2f}%)."))

    # 3. drift monitor ----------------------------------------------------------------------
    drift = contract.drift_now(ts)
    mults["drift"] = drift["mode"]
    checks.append(Check("drift", "Live vs contract (drift)", {1.0: "pass", 0.5: "warn", 0.0: "fail"}[drift["mode"]],
                        f"CUSUM {drift['cusum']*100:.0f}% of limit", "breach → 50% → paper",
                        f"×{drift['mode']:g}", drift["status"]))

    # 4. risk budget ------------------------------------------------------------------------
    stop_pct = STOP_SIGMAS * sig_d
    max_loss = alert.equity_usd * alert.risk_pct / 100
    loss_at_stop = notional * stop_pct
    cap = int(max_loss // (contract_value * price * stop_pct)) if stop_pct > 0 else size_req
    caps["risk"] = cap
    checks.append(Check("risk", "Risk budget", "pass" if size_req <= cap else "warn",
                        f"${loss_at_stop:,.0f} at a {stop_pct*100:.1f}% stop",
                        f"≤ {alert.risk_pct:g}% of ${alert.equity_usd:,.0f} = ${max_loss:,.0f}",
                        "" if size_req <= cap else f"cap {cap} contracts",
                        f"A normal adverse move today (2 × daily σ = {stop_pct*100:.1f}%) would cost ${loss_at_stop:,.0f}."))

    # 5. leverage / liquidation distance ----------------------------------------------------
    safe_lev = max(1, int(1 / (LIQ_SIGMAS * sig_d + MAINT_MARGIN))) if sig_d > 0 else lev_req
    lev_final = min(lev_req, safe_lev)
    liq_dist = max(1 / lev_req - MAINT_MARGIN, 0)
    z = liq_dist / sig_d if sig_d else 99
    margin_cap = int(alert.equity_usd * lev_final // (contract_value * price))
    caps["margin"] = margin_cap
    checks.append(Check("liq", "Liquidation distance", "pass" if lev_req <= safe_lev else "warn",
                        f"{liq_dist*100:.1f}% away = {z:.1f} daily σ at {lev_req}×",
                        f"≥ {LIQ_SIGMAS:g} σ → max {safe_lev}× today",
                        "" if lev_req <= safe_lev else f"leverage {lev_req}× → {lev_final}×",
                        f"Today's daily volatility is {sig_d*100:.2f}%. At {lev_req}× an ordinary "
                        f"{z:.1f}-sigma day would liquidate the position."))
    if size_req > margin_cap:
        checks.append(Check("margin", "Margin available", "warn", f"needs ${notional/lev_final:,.0f}",
                            f"≤ equity ${alert.equity_usd:,.0f}", f"cap {margin_cap} contracts"))

    # 6. order-book depth / slippage ---------------------------------------------------------
    if book is not None and not replay:
        mid = (float(book["buy"][0]["price"]) + float(book["sell"][0]["price"])) / 2
        bps, depth = _book_slippage(book, alert.side, size_req, mid)
        scap = _max_size_for_slippage(book, alert.side, mid, alert.max_slippage_bps, max(size_req, 1))
        caps["slippage"] = scap
        spread_bps = (float(book["sell"][0]["price"]) / float(book["buy"][0]["price"]) - 1) * 1e4
        checks.append(Check("slip", "Order-book depth", "pass" if bps <= alert.max_slippage_bps else "warn",
                            ("beyond visible book" if bps == float("inf") else f"{bps:.1f} bps slippage") + f" · spread {spread_bps:.1f} bps",
                            f"≤ {alert.max_slippage_bps:g} bps", "" if size_req <= scap else f"cap {scap} contracts",
                            f"Walked Delta's live L2 book: {depth:,} contracts visible on the {('ask' if alert.side=='buy' else 'bid')} side."))
    else:
        checks.append(Check("slip", "Order-book depth", "info", "not available in replay", "live only"))

    # 7. funding ------------------------------------------------------------------------------
    if ticker is not None and not replay:
        fr = float(ticker.get("funding_rate") or 0)    # % per 8h, positive = longs pay
        pays = (alert.side == "buy" and fr > 0) or (alert.side == "sell" and fr < 0)
        heavy = pays and abs(fr) > FUNDING_WARN
        mults["funding"] = 0.75 if heavy else 1.0
        checks.append(Check("funding", "Funding cost", "warn" if heavy else "pass",
                            f"{fr:+.4f}% / 8h ({fr*3*365:+.1f}% a year)",
                            f"paying ≤ {FUNDING_WARN}% / 8h", "×0.75" if heavy else "",
                            ("This side pays funding." if pays else "This side receives funding.")))

    # ---- combine --------------------------------------------------------------------------
    mult = float(np.prod(list(mults.values())))
    size_final = int(math.floor(size_req * mult))
    size_final = min([size_final] + list(caps.values()))
    if hygiene_block:
        size_final = 0
    size_final = max(size_final, 0)
    decision = "BLOCK" if size_final < 1 else ("RESIZE" if size_final < size_req or lev_final < lev_req else "ALLOW")
    if decision == "BLOCK":
        lev_final = lev_req

    binding = _binding_reason(checks, mults, caps, size_req, hygiene_block)
    explanation = _explain(decision, alert, contract, reg, exp, drift, size_req, size_final, lev_req, lev_final, binding)
    return {
        "decision": decision,
        "requested": {"size": size_req, "leverage": lev_req, "notional_usd": round(notional, 2), "side": alert.side},
        "approved": {"size": size_final, "leverage": lev_final,
                     "notional_usd": round(size_final * contract_value * price, 2), "side": alert.side},
        "price": price, "price_source": price_src, "contract_value": contract_value,
        "regime": reg, "expectancy": exp, "drift": drift,
        "checks": [c.__dict__ for c in checks],
        "multipliers": mults, "caps": caps,
        "explanation": explanation, "binding": binding,
        "strategy_signal": contract.current_signal(ts),
        "scenario": "live" if not replay else reg["time"],
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def _binding_reason(checks, mults, caps, size_req, hygiene_block) -> str:
    if hygiene_block:
        return next(c["name"] if isinstance(c, dict) else c.name for c in checks if c.status == "fail")
    if mults.get("regime") == 0:
        return "Strategy edge in this regime"
    if mults.get("drift") == 0:
        return "Live vs contract (drift)"
    names = {"risk": "Risk budget", "margin": "Margin available", "slippage": "Order-book depth"}
    tight = [(v, k) for k, v in caps.items() if v < size_req]
    if tight:
        return names[min(tight)[1]]
    if mults.get("regime") == 0.5:
        return "Strategy edge in this regime"
    if mults.get("drift") == 0.5:
        return "Live vs contract (drift)"
    if mults.get("funding", 1) < 1:
        return "Funding cost"
    return ""


def _explain(decision, a, c, reg, exp, drift, s0, s1, l0, l1, binding) -> str:
    side = "long" if a.side == "buy" else "short"
    cm = exp["cell_mean"]
    if decision == "BLOCK":
        if binding == "Strategy edge in this regime":
            return (f"Blocked. The market is in a '{reg['label']}' regime. Your {c.name} strategy has traded "
                    f"{exp['n_cell']} times in conditions like this and averaged {cm*100:+.2f}% a trade, worse than "
                    f"its {exp['global_mean']*100:+.2f}% overall. Expected edge now is {exp['edge']*100:+.2f}% per trade. "
                    f"Nothing was sent to Delta; the trade is paper-tracked so you can see later what blocking it saved or cost.")
        if binding == "Live vs contract (drift)":
            return (f"Blocked. Your strategy is out of contract: its live results have fallen far enough below its "
                    f"backtest that Sentinel has moved it to paper-only mode. It will resume automatically once shadow trades recover.")
        return f"Blocked by '{binding}'. No order was sent."
    if decision == "RESIZE":
        parts = []
        if s1 < s0:
            parts.append(f"size {s0} → {s1} contracts")
        if l1 < l0:
            parts.append(f"leverage {l0}× → {l1}×")
        why = {
            "Strategy edge in this regime": f"this strategy's edge in '{reg['label']}' markets is weak ({exp['edge']*100:+.2f}% expected per trade)",
            "Risk budget": f"at full size a normal adverse move would cost more than your {a.risk_pct:g}% risk limit",
            "Order-book depth": f"Delta's book is too thin for the full {s0} contracts without more than {a.max_slippage_bps:g} bps slippage",
            "Live vs contract (drift)": "live results are drifting below the backtest, so Sentinel runs it at half size",
            "Margin available": "the order needs more margin than your equity at a safe leverage",
            "Funding cost": "this side is paying heavy funding",
        }.get(binding, "today's volatility makes the requested leverage unsafe" if l1 < l0 else "of the checks below")
        lev_note = (f" Leverage was also cut because today's daily volatility ({reg['vol_daily_pct']:.2f}%) would put the "
                    f"liquidation price within {LIQ_SIGMAS:g} sigma at {l0}×." if l1 < l0 and binding else "")
        return f"Resized: {', '.join(parts)}, because {why}.{lev_note} The {side} trade still goes through."
    return (f"Allowed. {c.name} has a positive expected edge in '{reg['label']}' markets "
            f"({exp['edge']*100:+.2f}% a trade over {exp['n_cell']} comparable trades), and the order "
            f"fits your risk budget, leverage and Delta's live order-book depth.")


# --------------------------------------------------------------------------------- hedging
@dataclass
class Position:
    symbol: str = "BTCUSD"
    size: int = 200                 # signed contracts (+ long, − short)
    entry_price: float | None = None
    horizon_hours: float = 12.0     # e.g. overnight
    risk_limit_usd: float = 100.0
    scenario: str = "live"


def protect(pos: Position, contract: Contract, ticker: dict | None, contract_value: float,
            liquidation_price: float | None = None) -> dict:
    replay = pos.scenario != "live"
    ts = pd.Timestamp(pos.scenario) if replay else None
    if ts is not None and ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    reg = regime_at(contract.reg, ts)
    closes = contract.df.close if ts is None else contract.df.close.loc[:ts]
    price = float(ticker["mark_price"]) if (ticker and not replay) else float(closes.iloc[-1])
    r = np.log(closes).diff().dropna().values[-24 * 30:]
    ewma = float(np.sqrt(pd.Series(r ** 2).ewm(alpha=0.06).mean().iloc[-1]))   # RiskMetrics-style
    sig_h = max(ewma, reg["vol_hourly"])
    if reg["vol_t"] == 2:          # high-vol regime: fatten the tail
        sig_h *= 1.25
    notional = abs(pos.size) * contract_value * price
    var95 = 1.645 * sig_h * math.sqrt(pos.horizon_hours) * notional
    side = "long" if pos.size > 0 else "short"
    out = {"price": price, "regime": reg, "notional_usd": round(notional, 2), "var95_usd": round(var95, 2),
           "sigma_hourly_pct": round(sig_h * 100, 3), "horizon_hours": pos.horizon_hours,
           "risk_limit_usd": pos.risk_limit_usd, "side": side}
    if liquidation_price:
        d = abs(price - liquidation_price) / price
        out["liquidation_price"] = liquidation_price
        out["liq_distance_sigmas"] = round(d / (sig_h * math.sqrt(pos.horizon_hours)), 2)
    if pos.size == 0:
        out.update(decision="NO POSITION", hedge=None, explanation="There is no open position to protect.")
        return out
    if var95 <= pos.risk_limit_usd:
        out.update(decision="HOLD", hedge=None,
                   explanation=f"Hold. Over the next {pos.horizon_hours:g}h your {side} could lose up to "
                               f"${var95:,.0f} on a bad (1-in-20) move, within your ${pos.risk_limit_usd:,.0f} limit.")
        return out
    keep = int(math.floor(abs(pos.size) * pos.risk_limit_usd / var95))
    hedge_size = abs(pos.size) - keep
    hedge_side = "sell" if pos.size > 0 else "buy"
    out.update(decision="HEDGE",
               hedge={"side": hedge_side, "size": hedge_size, "reduce_only": True, "remaining": keep * (1 if pos.size > 0 else -1)},
               explanation=(f"Hedge. In a '{reg['label']}' market, a 1-in-20 move over the next {pos.horizon_hours:g}h could cost "
                            f"${var95:,.0f}, more than your ${pos.risk_limit_usd:,.0f} limit. Sentinel prepared a reduce-only "
                            f"{hedge_side} of {hedge_size} contracts, leaving {keep} contracts so the worst case fits your limit."))
    return out
