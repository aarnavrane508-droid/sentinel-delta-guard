"""Guard on/off replay: re-run history with and without Sentinel's regime-edge and drift
decisions, using only information available at each trade's signal time.

Risk-budget, liquidation, slippage and funding caps depend on the live book and account, so
the replay covers the two strategy-health checks (regime edge + drift). This is stated in
the UI and in LIMITATIONS.md.
"""
from __future__ import annotations

import math
from typing import Any

from . import stats
from .config import DEFAULT_CONFIG, SentinelConfig
from .types import TradeRecord


def guard_multipliers(trades: list[TradeRecord], contract_mean: float, contract_std: float,
                      cfg: SentinelConfig = DEFAULT_CONFIG) -> list[float | None]:
    """Size multiplier Sentinel would have applied to each trade (None = warm-up, traded at full size)."""
    return [m for m, _ in walk_forward(trades, contract_mean, contract_std, cfg)]


def walk_forward(trades: list[TradeRecord], contract_mean: float, contract_std: float,
                 cfg: SentinelConfig = DEFAULT_CONFIG) -> list[tuple[float | None, float | None]]:
    """(size multiplier, predicted shrunk edge) Sentinel would have produced at each trade's signal
    time, using only trades closed before it. None = warm-up.

    O(n log n): trades are processed in signal order while closed trades are folded in by exit
    time, maintaining running per-cell sums and the CUSUM state."""
    by_exit = sorted(range(len(trades)), key=lambda i: trades[i].exit_time)
    order = sorted(range(len(trades)), key=lambda i: trades[i].signal_time)
    out: list[tuple[float | None, float | None]] = [(None, None)] * len(trades)
    n = s = ss = 0.0
    cell_n = [0] * 9
    cell_s = [0.0] * 9
    k_s, h = cfg.cusum_slack_sd * contract_std, cfg.cusum_threshold_sd * contract_std
    cus, mode = 0.0, 1.0
    j = 0
    for i in order:
        t = trades[i]
        while j < len(by_exit) and trades[by_exit[j]].exit_time <= t.signal_time:
            c = trades[by_exit[j]]
            cus = max(0.0, cus + (contract_mean - c.ret) - k_s)
            if h > 0 and cus > h:
                mode = 0.0 if mode <= 0.5 else 0.5
                cus = h / 2
            elif cus == 0.0 and mode < 1.0:
                mode = min(1.0, mode + 0.5)
            if c.ok:
                n += 1; s += c.ret; ss += c.ret * c.ret
                cell_n[c.cell] += 1; cell_s[c.cell] += c.ret
            j += 1
        if n < cfg.min_history_trades or not t.ok:
            out[i] = (None, None)
            continue
        mu = s / n
        sd = math.sqrt(max(ss / n - mu * mu, 0.0) * n / (n - 1)) if n > 1 else 0.0
        cn = cell_n[t.cell]
        cm = cell_s[t.cell] / cn if cn else mu
        edge = stats.shrink(cn, cm, mu, cfg.eb_prior_strength)
        se = sd / math.sqrt(cn + cfg.eb_prior_strength) if sd > 0 else 0.0
        verdict = stats.edge_verdict(edge, se)
        m = {"allow": 1.0, "resize": cfg.edge_resize_multiplier, "block": 0.0}[verdict]
        out[i] = (m * mode, edge)
    return out


def edge_calibration(trades: list[TradeRecord], contract_mean: float, contract_std: float,
                     cfg: SentinelConfig = DEFAULT_CONFIG, bins: int = 5) -> dict[str, Any]:
    """Self-calibration: does the edge Sentinel predicted (walk-forward, before each trade) line up
    with the return the trade then realised? Trades are bucketed into quantiles of predicted edge;
    each bucket reports mean predicted vs mean realised return, with its sample size and SE.

    Also reports the rank correlation between predicted and realised (Spearman), and the hit rate
    of the ALLOW-vs-BLOCK split. Reported honestly whatever the result."""
    pairs = [(e, t.ret) for (m, e), t in zip(walk_forward(trades, contract_mean, contract_std, cfg), trades)
             if e is not None]
    if len(pairs) < bins * 5:
        return {"n": len(pairs), "buckets": [], "note": "not enough walk-forward trades"}
    pairs.sort(key=lambda x: x[0])
    size = len(pairs) / bins
    buckets = []
    for b in range(bins):
        chunk = pairs[int(b * size): int((b + 1) * size)]
        pred = [p for p, _ in chunk]
        real = [r for _, r in chunk]
        sd = stats.stdev(real)
        buckets.append({"predicted_bps": round(stats.mean(pred) * 1e4, 1), "realised_bps": round(stats.mean(real) * 1e4, 1),
                        "se_bps": round(sd / math.sqrt(len(real)) * 1e4, 1) if len(real) > 1 else None,
                        "n": len(chunk), "win_rate": round(sum(1 for r in real if r > 0) / len(real), 3)})
    rho = _spearman([p for p, _ in pairs], [r for _, r in pairs])
    pos = [r for p, r in pairs if p > 0]
    neg = [r for p, r in pairs if p <= 0]
    return {"n": len(pairs), "buckets": buckets, "spearman": round(rho, 3),
            "spearman_se": round(1 / math.sqrt(len(pairs) - 1), 3),
            "positive_edge": {"n": len(pos), "mean_bps": round(stats.mean(pos) * 1e4, 1) if pos else None},
            "non_positive_edge": {"n": len(neg), "mean_bps": round(stats.mean(neg) * 1e4, 1) if neg else None},
            "label": "walk-forward on Delta history: predicted before each trade, realised after it"}


def _ranks(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def _spearman(a: list[float], b: list[float]) -> float:
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = stats.mean(ra), stats.mean(rb)
    num = math.fsum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(math.fsum((x - ma) ** 2 for x in ra) * math.fsum((y - mb) ** 2 for y in rb))
    return num / den if den else 0.0


def replay(trades: list[TradeRecord], contract_mean: float, contract_std: float,
           cfg: SentinelConfig = DEFAULT_CONFIG, notional_usd: float = 1000.0,
           vol_multiplier: float = 1.0) -> dict[str, Any]:
    """P&L, drawdown and trade counts with and without the guard, plus blocked-trade counterfactuals.

    ``notional_usd`` is the position value per trade (e.g. $1,000 equity at 3x = $3,000)."""
    mults = guard_multipliers(trades, contract_mean, contract_std, cfg)
    ev = [(t, m) for t, m in zip(trades, mults) if m is not None]
    if not ev:
        return {"evaluated": 0}
    base = [t.ret for t, _ in ev]
    guard = [t.ret * m for t, m in ev]
    blocked = [(t, m) for t, m in ev if m == 0]
    resized = [(t, m) for t, m in ev if 0 < m < 1]
    trimmed = [(t, 1 - m) for t, m in ev if m < 1]
    avoided = -sum(min(0.0, t.ret) * f for t, f in trimmed) * notional_usd
    forgone = sum(max(0.0, t.ret) * f for t, f in trimmed) * notional_usd
    step = max(1, len(ev) // 200)
    eq_b, eq_g, curve_t, curve_b, curve_g = 0.0, 0.0, [], [], []
    for idx, ((t, m), rb) in enumerate(zip(ev, base)):
        eq_b += rb * notional_usd
        eq_g += rb * m * notional_usd
        if idx % step == 0 or idx == len(ev) - 1:
            curve_t.append(t.exit_time); curve_b.append(round(eq_b, 2)); curve_g.append(round(eq_g, 2))
    return {
        "evaluated": len(ev), "notional_usd": notional_usd,
        "from": ev[0][0].entry_time, "to": ev[-1][0].exit_time,
        "without": {"pnl_usd": round(sum(base) * notional_usd, 2), "max_drawdown": stats.max_drawdown(base),
                    "trades": len(base), "win_rate": sum(1 for r in base if r > 0) / len(base)},
        "with": {"pnl_usd": round(sum(guard) * notional_usd, 2), "max_drawdown": stats.max_drawdown(guard),
                 "trades": sum(1 for _, m in ev if m > 0),
                 "win_rate": (sum(1 for (t, m) in ev if m > 0 and t.ret > 0) / max(1, sum(1 for _, m in ev if m > 0)))},
        "blocked": {"count": len(blocked), "counterfactual_pnl_usd": round(sum(t.ret for t, _ in blocked) * notional_usd, 2),
                    "avg_ret": stats.mean([t.ret for t, _ in blocked]) if blocked else None},
        "resized": {"count": len(resized)},
        "saved_you": {"loss_avoided_usd": round(avoided, 2), "gains_forgone_usd": round(forgone, 2),
                      "net_usd": round(avoided - forgone, 2), "orders_trimmed": len(trimmed),
                      "label": "simulated on Delta history (backtest), not realised P&L"},
        "curve": {"t": curve_t, "without": curve_b, "with": curve_g},
        "vol_multiplier": vol_multiplier,
    }
