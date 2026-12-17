"""The seven pre-trade checks. Each returns a :class:`CheckResult` with status, numbers,
a stable reason code, a plain-English reason, and either a size multiplier (<= 1) or an
absolute size cap. Checks can only SHRINK an order; none can enlarge it."""
from __future__ import annotations

import math

from . import stats
from .config import SentinelConfig
from .types import AccountState, Alert, CheckResult, MarketSnapshot, TrackRecord


def check_regime_edge(alert: Alert, m: MarketSnapshot, track: TrackRecord, cfg: SentinelConfig) -> CheckResult:
    reg = m.regime
    known = [t for t in track.trades if t.ok]
    if not reg.ok:
        return CheckResult("regime", "Strategy edge in this regime", "warn", "REGIME_UNDEFINED",
                           "regime undefined", "need 30 days of history", "×0.5",
                           "Not enough market history to classify today's regime, so size is halved.",
                           {}, multiplier=0.5)
    if len(known) < cfg.min_history_trades:
        return CheckResult("regime", "Strategy edge in this regime", "warn", "REGIME_WARMUP",
                           f"{len(known)} closed trades", f"need ≥ {cfg.min_history_trades}", "×0.5",
                           f"Only {len(known)} closed trades so far: too few to trust a regime estimate, so size is halved.",
                           {"n_total": len(known)}, multiplier=0.5)
    est = stats.cell_expectancy([t.ret for t in known], [t.cell for t in known], reg.cell, cfg.eb_prior_strength)
    verdict = stats.edge_verdict(est.shrunk_mean, est.std_error)
    mult = {"allow": 1.0, "resize": cfg.edge_resize_multiplier, "block": 0.0}[verdict]
    status = {"allow": "pass", "resize": "warn", "block": "fail"}[verdict]
    code = {"allow": "REGIME_EDGE_POSITIVE", "resize": "REGIME_EDGE_WEAK", "block": "REGIME_EDGE_NEGATIVE"}[verdict]
    cm = f"{est.cell_mean * 100:+.2f}%" if est.cell_mean is not None else "n/a"
    return CheckResult(
        "regime", "Strategy edge in this regime", status, code,
        f"{est.shrunk_mean * 100:+.2f}% ± {est.std_error * 100:.2f}% per trade (n={est.n_cell})",
        "edge > 0 allow · within −1 SE half size · else block",
        {"allow": "", "resize": f"×{mult:g}", "block": "block"}[verdict],
        f"{est.n_cell} past {track.strategy_name} trades in '{reg.label}' markets averaged {cm} "
        f"(all regimes: {est.overall_mean * 100:+.2f}% over {est.n_total}). Shrunk estimate: {est.shrunk_mean * 100:+.2f}%.",
        {"n_cell": est.n_cell, "n_total": est.n_total, "cell_mean": est.cell_mean, "overall_mean": est.overall_mean,
         "edge": est.shrunk_mean, "std_error": est.std_error, "win_rate_cell": est.win_rate_cell,
         "prior_strength": cfg.eb_prior_strength, "cell": reg.cell},
        multiplier=mult,
    )


def check_drift(track: TrackRecord, cfg: SentinelConfig) -> CheckResult:
    rets = [t.ret for t in track.trades]
    if len(rets) < 2 or track.contract_std <= 0:
        return CheckResult("drift", "Live vs backtest (drift)", "info", "DRIFT_OK", "no history", "CUSUM",
                           numbers={"level": 0.0, "mode": 1.0})
    cus = stats.cusum_drift(rets, track.contract_mean, track.contract_std, cfg.cusum_slack_sd, cfg.cusum_threshold_sd)
    status = {1.0: "pass", 0.5: "warn", 0.0: "fail"}[cus.mode]
    code = {1.0: "DRIFT_OK", 0.5: "DRIFT_WARNING", 0.0: "DRIFT_ALARM"}[cus.mode]
    recent = rets[-10:]
    return CheckResult(
        "drift", "Live vs backtest (drift)", status, code,
        f"CUSUM at {min(cus.level, 1.5) * 100:.0f}% of alarm level · {cus.alarms} alarms",
        f"S = max(0, S + expected − actual − k); alarm at {cfg.cusum_threshold_sd:g} SD → half → paper",
        {1.0: "", 0.5: "×0.5", 0.0: "paper only"}[cus.mode],
        f"Backtest expected {track.contract_mean * 100:+.2f}% per trade; the last {len(recent)} trades averaged "
        f"{stats.mean(recent) * 100:+.2f}%.",
        {"level": cus.level, "mode": cus.mode, "alarms": cus.alarms, "expected": track.contract_mean,
         "recent_mean": stats.mean(recent), "n": len(rets)},
        multiplier=cus.mode,
    )


def check_risk_budget(alert: Alert, m: MarketSnapshot, acct: AccountState, cfg: SentinelConfig) -> CheckResult:
    """Loss at the stop must fit equity x risk%. The stop is the trader's stop-loss if given, else
    2 x today's daily sigma. An existing same-side position uses up budget first (no silent stacking)."""
    sig_d = m.regime.vol_daily if m.regime.vol_daily == m.regime.vol_daily else 0.03
    ref = alert.limit_price or m.price
    if alert.stop_loss:
        stop = max(abs(ref - alert.stop_loss) / ref, 0.001)
        stop_txt = f"your stop-loss at {alert.stop_loss:,.1f} ({stop * 100:.2f}% away)"
    else:
        stop = cfg.stop_sigmas * sig_d
        stop_txt = f"a normal bad day ({cfg.stop_sigmas:g} × today's daily volatility of {sig_d * 100:.2f}%)"
    per_contract = m.contract_value * m.price
    max_loss = acct.equity_usd * acct.risk_pct / 100
    side_sign = 1 if alert.side == "buy" else -1
    existing = max(0, acct.open_position_contracts * side_sign)
    loss = (alert.size + existing) * per_contract * stop
    total_cap = int(max_loss // (per_contract * stop)) if stop > 0 and per_contract > 0 else alert.size
    cap = max(0, total_cap - existing)
    ok = alert.size <= cap
    code = "RISK_BUDGET_OK" if ok else ("POSITION_STACKING" if existing and alert.size <= total_cap else "RISK_BUDGET_EXCEEDED")
    stack_txt = f" including the {existing} contracts you already hold on this side" if existing else ""
    return CheckResult(
        "risk", "Account risk budget", "pass" if ok else "warn", code,
        f"${loss:,.2f} at {'your stop' if alert.stop_loss else f'a {stop * 100:.2f}% adverse move'}"
        + (f" (incl. {existing} contracts already held)" if existing else ""),
        f"≤ {acct.risk_pct:g}% of ${acct.equity_usd:,.0f} = ${max_loss:,.2f}",
        "" if ok else f"cap {cap} contracts",
        f"If price hits {stop_txt}, this order{stack_txt} would lose ${loss:,.2f}.",
        {"loss_at_stop": loss, "stop_pct": stop, "max_loss": max_loss, "cap": cap, "sigma_daily": sig_d,
         "existing_same_side": existing, "uses_stop_loss": bool(alert.stop_loss)},
        cap=cap,
    )


def safe_leverage(sigma_daily: float, mm: float, min_sigmas: float, max_lev: int) -> int:
    """Highest leverage whose liquidation distance (1/L - mm) is >= min_sigmas daily sigmas."""
    if sigma_daily <= 0 or sigma_daily != sigma_daily:
        return max_lev
    return max(1, min(max_lev, int(1 / (min_sigmas * sigma_daily + mm))))


def check_liquidation(alert: Alert, m: MarketSnapshot, acct: AccountState, cfg: SentinelConfig) -> tuple[CheckResult, int]:
    sig_d = m.regime.vol_daily if m.regime.vol_daily == m.regime.vol_daily else 0.03
    mm = m.maintenance_margin or cfg.maintenance_margin
    lev_req = max(1, alert.leverage)
    safe = safe_leverage(sig_d, mm, cfg.liq_min_sigmas, cfg.max_leverage)
    lev_final = min(lev_req, safe)
    dist = max(1 / lev_req - mm, 0.0)
    z = dist / sig_d if sig_d > 0 else math.inf
    per_contract = m.contract_value * m.price
    margin_cap = int(acct.equity_usd * lev_final // per_contract) if per_contract > 0 else alert.size
    ok_lev = lev_req <= safe
    ok_margin = alert.size <= margin_cap
    code = "LIQ_DISTANCE_OK" if ok_lev else "LIQ_DISTANCE_TOO_SMALL"
    if ok_lev and not ok_margin:
        code = "MARGIN_INSUFFICIENT"
    effects = []
    if not ok_lev:
        effects.append(f"leverage {lev_req}× → {lev_final}×")
    if not ok_margin:
        effects.append(f"cap {margin_cap} contracts (margin)")
    return CheckResult(
        "liq", "Liquidation distance", "pass" if (ok_lev and ok_margin) else "warn", code,
        f"liquidation {dist * 100:.2f}% away = {z:.1f} daily σ at {lev_req}×",
        f"≥ {cfg.liq_min_sigmas:g} σ → max {safe}× today",
        " · ".join(effects),
        f"Today's daily volatility is {sig_d * 100:.2f}%. At {lev_req}× an ordinary {z:.1f}-sigma day would liquidate "
        f"the position; Sentinel allows at most {safe}× today.",
        {"liq_distance": dist, "sigmas": z, "safe_leverage": safe, "leverage_final": lev_final,
         "maintenance_margin": mm, "margin_cap": margin_cap},
        cap=margin_cap,
    ), lev_final


def check_slippage(alert: Alert, m: MarketSnapshot, acct: AccountState) -> CheckResult:
    if m.book is None or m.is_replay:
        return CheckResult("slip", "Order-book slippage", "info", "BOOK_UNAVAILABLE", "not available in replay",
                           "walk live L2 book", detail="Replays use historical candles; the live book is not used.")
    bps, depth, avg = stats.walk_book(m.book, alert.side, alert.size)
    limit = acct.max_slippage_bps
    cap = stats.max_size_within_slippage(m.book, alert.side, limit, alert.size)
    ok = bps is not None and bps <= limit + 1e-9
    spr = stats.spread_bps(m.book)
    book_side = "ask" if alert.side == "buy" else "bid"
    return CheckResult(
        "slip", "Order-book slippage", "pass" if ok else "warn", "SLIPPAGE_OK" if ok else "SLIPPAGE_TOO_HIGH",
        ("beyond visible book" if bps is None else f"{bps:.1f} bps avg fill vs mid")
        + (f" · spread {spr:.1f} bps" if spr is not None else ""),
        f"≤ {limit:g} bps", "" if ok else f"cap {cap} contracts",
        f"Walked Delta's live L2 book: {depth:,} contracts visible on the {book_side} side.",
        {"slippage_bps": bps, "visible_depth": depth, "avg_fill": avg, "cap": cap, "spread_bps": spr, "limit_bps": limit},
        cap=None if ok else cap,
    )


def check_funding(alert: Alert, m: MarketSnapshot, cfg: SentinelConfig) -> CheckResult:
    fr = m.funding_rate_pct_8h
    if fr is None or m.is_replay:
        return CheckResult("funding", "Funding cost", "info", "FUNDING_UNAVAILABLE", "not available in replay", "live only")
    pays = (alert.side == "buy" and fr > 0) or (alert.side == "sell" and fr < 0)
    heavy = pays and abs(fr) > cfg.funding_warn_pct_8h
    notional = alert.size * m.contract_value * m.price
    cost_day = abs(fr) / 100 * 3 * notional * (1 if pays else -1)
    return CheckResult(
        "funding", "Funding cost", "warn" if heavy else "pass", "FUNDING_EXPENSIVE" if heavy else "FUNDING_OK",
        f"{fr:+.4f}% per 8h ({fr * 3 * 365:+.1f}% a year)",
        f"paying ≤ {cfg.funding_warn_pct_8h:g}% per 8h", f"×{cfg.funding_resize_multiplier:g}" if heavy else "",
        ("This side pays" if pays else "This side receives") + f" about ${abs(cost_day):,.2f} a day at this size.",
        {"funding_rate_pct_8h": fr, "pays": pays, "cost_per_day_usd": cost_day},
        multiplier=cfg.funding_resize_multiplier if heavy else 1.0,
    )


def check_hygiene(alert: Alert, acct: AccountState, cfg: SentinelConfig) -> CheckResult:
    age = max(0.0, alert.received_time - alert.trigger_time)
    if alert.alert_id in acct.recent_alert_ids:
        return CheckResult("hygiene", "Duplicate / stale alert", "fail", "ALERT_DUPLICATE", f"id {alert.alert_id[:24]}",
                           "each alert id creates at most one order", "block",
                           "TradingView re-sent an alert that was already handled. A second order is never created.",
                           {"age_seconds": age, "duplicate": True}, multiplier=0.0)
    if age > cfg.stale_alert_seconds:
        return CheckResult("hygiene", "Duplicate / stale alert", "fail", "ALERT_STALE", f"{age:.0f}s old",
                           f"≤ {cfg.stale_alert_seconds:g}s", "block",
                           "The signal is too old; the price it was based on has moved.",
                           {"age_seconds": age, "duplicate": False}, multiplier=0.0)
    return CheckResult("hygiene", "Duplicate / stale alert", "pass", "ALERT_OK", f"fresh ({age:.0f}s), unique",
                       f"≤ {cfg.stale_alert_seconds:g}s, no repeated id", numbers={"age_seconds": age, "duplicate": False})
