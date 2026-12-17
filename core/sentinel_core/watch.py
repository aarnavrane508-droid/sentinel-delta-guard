"""Night Watch: a guard for positions that are already open.

Every tick (live: every 30 s; replay: every closed hourly bar) it measures two risks with
information available at that moment only:

* **Loss risk:** one-sided 95% VaR over the next ``horizon_h`` hours,
  VaR = z * sigma_h * sqrt(H) * notional, sigma_h = EWMA(lambda) of hourly log returns.
* **Liquidation risk:** distance from mark to liquidation price, in units of an ordinary
  H-hour move: d = |mark - liq| / mark / (sigma_h * sqrt(H)).

and decides HOLD / ALERT / HEDGE / STOP:

* STOP  - liquidation is closer than ``min_liq_moves`` ordinary moves: place a reduce-only
          protective stop half-way between mark and liquidation, so the position exits before
          the exchange liquidates it (loss capped, remaining margin kept).
* HEDGE - VaR above the loss budget: close (reduce-only) just enough contracts to bring VaR
          back inside the budget.
* ALERT - VaR above ``alert_frac`` of the budget.
* HOLD  - otherwise.

Every action can only shrink the position (invariant b). Pure functions, no I/O.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .config import DEFAULT_CONFIG, SentinelConfig


@dataclass(frozen=True)
class WatchLimits:
    loss_budget_usd: float = 50.0     # max acceptable 95% loss over the horizon
    min_liq_moves: float = 2.0        # liquidation must stay >= this many ordinary H-hour moves away
    horizon_h: float = 8.0            # "overnight"
    alert_frac: float = 0.8

    def __post_init__(self) -> None:
        if not (self.loss_budget_usd > 0 and 0.5 <= self.min_liq_moves <= 10 and 1 <= self.horizon_h <= 48
                and 0 < self.alert_frac < 1):
            raise ValueError("invalid watch limits")


@dataclass
class WatchDecision:
    action: str                       # HOLD | ALERT | HEDGE | STOP | NONE
    size: int                         # signed position size seen
    mark: float
    sigma_h: float
    var95_usd: float
    liq_price: float | None
    liq_moves: float | None
    reduce_size: int = 0              # contracts to close (HEDGE)
    stop_price: float | None = None   # protective stop (STOP)
    reason: str = ""
    codes: list[str] = field(default_factory=list)


def liquidation_price(entry: float, leverage: float, side: int, mm: float) -> float:
    """Isolated-margin approximation: long liq = entry * (1 - 1/L + mm); short = entry * (1 + 1/L - mm)."""
    return entry * (1 - 1 / leverage + mm) if side > 0 else entry * (1 + 1 / leverage - mm)


def watch_step(size: int, mark: float, sigma_h: float, contract_value: float, liq_price: float | None,
               limits: WatchLimits, cfg: SentinelConfig = DEFAULT_CONFIG, stop_active: bool = False) -> WatchDecision:
    if size == 0 or mark <= 0:
        return WatchDecision("NONE", 0, mark, sigma_h, 0.0, liq_price, None, reason="No open position.", codes=["NO_POSITION"])
    side = 1 if size > 0 else -1
    move = max(sigma_h, 1e-6) * math.sqrt(limits.horizon_h)          # ordinary H-hour move (fraction)
    notional = abs(size) * contract_value * mark
    var = cfg.var_z * move * notional
    liq_moves = None
    if liq_price and liq_price > 0:
        dist = (mark - liq_price) / mark * side                         # >0 while liquidation is still ahead
        liq_moves = dist / move
    d = WatchDecision("HOLD", size, mark, sigma_h, round(var, 2), liq_price,
                      round(liq_moves, 2) if liq_moves is not None else None)
    h = f"{limits.horizon_h:g}h"
    if liq_moves is not None and liq_moves < limits.min_liq_moves and not stop_active:
        d.action, d.codes = "STOP", ["LIQ_TOO_CLOSE"]
        d.stop_price = round(mark + (liq_price - mark) * 0.5, 8) if liq_price else None
        d.reason = (f"Liquidation at {liq_price:,.2f} is only {max(liq_moves, 0):.1f} ordinary {h} moves away "
                    f"(limit {limits.min_liq_moves:g}). A reduce-only stop at {d.stop_price:,.2f} exits first, "
                    f"so the position is closed with a capped loss instead of being liquidated.")
        return d
    if var > limits.loss_budget_usd:
        keep = int(math.floor(abs(size) * limits.loss_budget_usd / var))
        d.action, d.codes = "HEDGE", ["VAR_EXCEEDS_BUDGET"]
        d.reduce_size = max(1, abs(size) - keep)
        d.reason = (f"A 1-in-20 move over the next {h} could cost ${var:,.2f}, more than your ${limits.loss_budget_usd:,.2f} "
                    f"limit. Closing {d.reduce_size} of {abs(size)} contracts (reduce-only) brings it back inside.")
        return d
    if var > limits.alert_frac * limits.loss_budget_usd:
        d.action, d.codes = "ALERT", ["VAR_NEAR_BUDGET"]
        d.reason = f"Risk is at {var / limits.loss_budget_usd * 100:.0f}% of your limit (${var:,.2f} of ${limits.loss_budget_usd:,.2f})."
        return d
    d.reason = (f"Within limits: 95% {h} risk ${var:,.2f} of ${limits.loss_budget_usd:,.2f}"
                + (f", liquidation {liq_moves:.1f} moves away." if liq_moves is not None else "."))
    d.codes = ["WITHIN_LIMITS"]
    return d


def ewma_sigma_series(close: pd.Series, lam: float) -> pd.Series:
    """Hourly EWMA volatility known at each bar's close (uses returns up to and including that bar)."""
    r = np.log(close).diff().fillna(0.0).to_numpy()
    var = np.empty_like(r)
    v = float(np.mean(r[1:25] ** 2)) if len(r) > 25 else 1e-4
    for i, x in enumerate(r):
        v = lam * v + (1 - lam) * x * x
        var[i] = v
    return pd.Series(np.sqrt(var), index=close.index)


def replay_night(candles: pd.DataFrame, start: pd.Timestamp, side: int, size: int, leverage: float,
                 contract_value: float, limits: WatchLimits, hours: int = 24, cfg: SentinelConfig = DEFAULT_CONFIG,
                 sigma: pd.Series | None = None, fee: float | None = None) -> dict[str, Any]:
    """Replay a real night hour by hour, with and without Night Watch.

    Entry at the open of the start bar. Without: the position is held; if a bar's low (long) / high (short)
    touches the liquidation price it is liquidated and the margin is lost. With: at each bar close Night
    Watch decides on information up to that close; hedges fill at that close, stops apply from the next bar
    and fill at the stop price. Taker fee on every fill."""
    fee = cfg.taker_fee if fee is None else fee
    sig = sigma if sigma is not None else ewma_sigma_series(candles["close"], cfg.ewma_lambda)
    win = candles.loc[start:].iloc[:hours]
    if len(win) < 2:
        raise ValueError("not enough candles after start")
    entry = float(win["open"].iloc[0])
    mm = cfg.maintenance_margin
    liq = liquidation_price(entry, leverage, side, mm)
    cv = contract_value
    margin = abs(size) * cv * entry / leverage
    open_fee = abs(size) * cv * entry * fee

    def pnl(qty: int, exit_px: float) -> float:
        return side * (exit_px - entry) * qty * cv

    # ---- without
    base: dict[str, Any] = {"liquidated": False, "liquidated_at": None}
    base_pnl = None
    for ts, row in win.iterrows():
        hit = row["low"] <= liq if side > 0 else row["high"] >= liq
        if hit:
            base.update(liquidated=True, liquidated_at=ts.isoformat())
            base_pnl = -margin - open_fee
            break
    if base_pnl is None:
        last = float(win["close"].iloc[-1])
        base_pnl = pnl(abs(size), last) - open_fee - abs(size) * cv * last * fee
    base["pnl_usd"] = round(base_pnl, 2)

    # ---- with Night Watch
    held, realised, fees, stop = abs(size), 0.0, open_fee, None
    timeline: list[dict[str, Any]] = []
    guarded_liq = False
    exit_note = None
    for ts, row in win.iterrows():
        if held and stop is not None:                                    # protective stop from a previous bar
            if (row["low"] <= stop) if side > 0 else (row["high"] >= stop):
                realised += pnl(held, stop); fees += held * cv * stop * fee
                timeline.append({"time": ts.isoformat(), "action": "STOPPED", "price": round(stop, 4), "closed": held,
                                 "reason": f"Protective stop filled at {stop:,.2f} before liquidation at {liq:,.2f}."})
                held, exit_note = 0, "stopped"
        if held:
            hit = row["low"] <= liq if side > 0 else row["high"] >= liq
            if hit:                                                      # only possible if no stop was set in time
                realised += -margin * held / abs(size); held, guarded_liq = 0, True
                timeline.append({"time": ts.isoformat(), "action": "LIQUIDATED", "price": round(liq, 4), "closed": 0,
                                 "reason": "Liquidated before Night Watch could act."})
                break
        if not held:
            break
        mark = float(row["close"])
        d = watch_step(side * held, mark, float(sig.loc[ts]), cv, liq, limits, cfg, stop_active=stop is not None)
        ev = {"time": ts.isoformat(), "action": d.action, "price": round(mark, 4), "var95_usd": d.var95_usd,
              "liq_moves": d.liq_moves, "held": held, "reason": d.reason}
        if d.action == "HEDGE":
            q = min(d.reduce_size, held)
            realised += pnl(q, mark); fees += q * cv * mark * fee; held -= q
            ev["closed"] = q
        elif d.action == "STOP" and d.stop_price:
            stop = d.stop_price
            ev["stop_price"] = round(stop, 4)
        timeline.append(ev)
    if held:
        last = float(win["close"].iloc[-1])
        realised += pnl(held, last); fees += held * cv * last * fee
    with_pnl = realised - fees
    acted = [e for e in timeline if e["action"] in ("HEDGE", "STOP", "STOPPED")]
    return {
        "start": win.index[0].isoformat(), "end": win.index[-1].isoformat(), "hours": len(win),
        "side": "long" if side > 0 else "short", "size": abs(size), "leverage": leverage, "entry": entry,
        "liquidation_price": round(liq, 4), "margin_usd": round(margin, 2), "limits": asdict(limits),
        "without": base,
        "with": {"pnl_usd": round(with_pnl, 2), "liquidated": guarded_liq, "exit": exit_note,
                 "actions": len(acted), "orders": sum(1 for e in acted if e["action"] in ("HEDGE", "STOP"))},
        "saved_usd": round(with_pnl - base_pnl, 2),
        "prices": [{"time": int(t.timestamp()), "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
                    "close": float(r["close"])} for t, r in win.iterrows()],
        "timeline": timeline,
    }


def liquidation_study(candles: pd.DataFrame, contract_value: float, leverages: Sequence[float] = (5, 10, 20),
                      night_start_utc: int = 17, hours: int = 12, budget_frac_of_margin: float = 0.25,
                      cfg: SentinelConfig = DEFAULT_CONFIG, min_history_days: int = 30) -> dict[str, Any]:
    """Every night in the history (17:00 UTC = 22:30 IST, 12 h), long and short, at each leverage:
    how many positions would have been liquidated without vs with Night Watch, and margin kept.
    Loss budget = ``budget_frac_of_margin`` of the position's margin, so results scale with size."""
    sig = ewma_sigma_series(candles["close"], cfg.ewma_lambda)
    starts = [t for t in candles.index if t.hour == night_start_utc][min_history_days:]
    rows = []
    for lev in leverages:
        agg = {"leverage": lev, "nights": 0, "liquidated_without": 0, "liquidated_with": 0,
               "margin_lost_without_usd": 0.0, "pnl_without_usd": 0.0, "pnl_with_usd": 0.0, "orders": 0}
        for t in starts:
            for side in (1, -1):
                size = 100
                entry = float(candles.loc[t, "open"])
                margin = size * contract_value * entry / lev
                lim = WatchLimits(loss_budget_usd=max(1.0, budget_frac_of_margin * margin))
                try:
                    r = replay_night(candles, t, side, size, lev, contract_value, lim, hours, cfg, sigma=sig)
                except ValueError:
                    continue
                agg["nights"] += 1
                agg["liquidated_without"] += int(r["without"]["liquidated"])
                agg["liquidated_with"] += int(r["with"]["liquidated"])
                if r["without"]["liquidated"]:
                    agg["margin_lost_without_usd"] += margin
                agg["pnl_without_usd"] += r["without"]["pnl_usd"]
                agg["pnl_with_usd"] += r["with"]["pnl_usd"]
                agg["orders"] += r["with"]["orders"]
        for k in ("margin_lost_without_usd", "pnl_without_usd", "pnl_with_usd"):
            agg[k] = round(agg[k], 2)
        agg["prevented"] = agg["liquidated_without"] - agg["liquidated_with"]
        rows.append(agg)
    return {"symbol_contract_value": contract_value, "rows": rows,
            "method": f"every night {night_start_utc}:00 UTC for {hours}h, long and short, 100 contracts, entry at open; "
                      f"loss budget {budget_frac_of_margin * 100:g}% of margin; liquidation approximated as isolated margin "
                      f"with {cfg.maintenance_margin * 100:g}% maintenance; fills at bar close / stop price, taker fee."}
