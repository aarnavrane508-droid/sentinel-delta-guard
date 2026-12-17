"""Statistical primitives used by the engine. Pure Python (math only) so the hot path
(:func:`sentinel_core.decide`) stays fast and dependency-free.

Sources (see docs/ASSUMPTIONS.md):
- Empirical-Bayes / credibility shrinkage: Efron & Morris (1975); Bühlmann credibility.
- CUSUM: Page (1954), "Continuous inspection schemes", Biometrika 41.
- EWMA volatility: J.P. Morgan RiskMetrics Technical Document (1996), lambda = 0.94 daily.
- Probabilistic Sharpe ratio: Bailey & López de Prado (2012).
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .types import BookLevel, OrderBook


# --------------------------------------------------------------------------- shrinkage
@dataclass
class CellEstimate:
    n_cell: int
    n_total: int
    cell_mean: float | None
    overall_mean: float
    shrunk_mean: float
    std_error: float
    win_rate_cell: float | None


def mean(xs: Sequence[float]) -> float:
    """Exactly-rounded mean (math.fsum), so results are bit-identical across Python versions
    (Python 3.12 changed the built-in sum() of floats)."""
    return math.fsum(xs) / len(xs) if xs else 0.0


def stdev(xs: Sequence[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(math.fsum((x - m) ** 2 for x in xs) / (n - 1))


def shrink(n: int, cell_mean: float, overall_mean: float, k: float) -> float:
    """Empirical-Bayes blend: (n*cell_mean + k*overall_mean) / (n + k)."""
    if n + k <= 0:
        return overall_mean
    return (n * cell_mean + k * overall_mean) / (n + k)


def cell_expectancy(rets: Sequence[float], cells: Sequence[int], cell: int, k: float) -> CellEstimate:
    """Shrunk expected trade return of a strategy in one regime cell.

    Only pass trades that had CLOSED before the decision time (walk-forward)."""
    overall = mean(rets)
    sd = stdev(rets)
    sel = [r for r, c in zip(rets, cells) if c == cell]
    n = len(sel)
    cm = mean(sel) if n else None
    post = shrink(n, cm if cm is not None else overall, overall, k)
    se = sd / math.sqrt(n + k) if sd > 0 and (n + k) > 0 else 0.0
    wr = sum(1 for r in sel if r > 0) / n if n else None
    return CellEstimate(n, len(rets), cm, overall, post, se, wr)


def edge_verdict(edge: float, se: float) -> str:
    """allow if edge > 0; resize if within -1 SE of zero; else block."""
    if edge > 0:
        return "allow"
    if edge > -se:
        return "resize"
    return "block"


# --------------------------------------------------------------------------- CUSUM
@dataclass
class CusumState:
    s: float                  # current statistic
    level: float              # s / h  (0..1+)
    mode: float               # size multiplier 1.0 / 0.5 / 0.0
    alarms: int
    path: list[float]         # level after each trade
    modes: list[float]        # mode applied BEFORE each trade


def cusum_drift(rets: Sequence[float], expected: float, sd: float,
                slack_sd: float, threshold_sd: float) -> CusumState:
    """One-sided CUSUM of under-performance: S = max(0, S + (expected - actual - k)).

    Alarm when S > h. Each alarm steps the size ladder 1 -> 0.5 -> 0 (paper only) and
    resets S to h/2; when S returns to 0 the ladder steps back up by 0.5."""
    k, h = slack_sd * sd, threshold_sd * sd
    s, mode, alarms = 0.0, 1.0, 0
    path: list[float] = []
    modes: list[float] = []
    for r in rets:
        modes.append(mode)
        s = max(0.0, s + (expected - r) - k)
        if h > 0 and s > h:
            alarms += 1
            mode = 0.0 if mode <= 0.5 else 0.5
            s = h / 2
        elif s == 0.0 and mode < 1.0:
            mode = min(1.0, mode + 0.5)
        path.append(s / h if h > 0 else 0.0)
    return CusumState(s, s / h if h > 0 else 0.0, mode, alarms, path, modes)


# --------------------------------------------------------------------------- volatility & VaR
def ewma_sigma(returns: Sequence[float], lam: float) -> float:
    """RiskMetrics EWMA volatility: sigma_t^2 = lam*sigma_{t-1}^2 + (1-lam)*r_{t-1}^2.

    Seeded with the sample variance of the first 24 returns."""
    if not returns:
        return 0.0
    seed = returns[: min(24, len(returns))]
    var = math.fsum(r * r for r in seed) / len(seed)
    for r in returns:
        var = lam * var + (1 - lam) * r * r
    return math.sqrt(var)


def var95(notional: float, sigma: float, horizon_periods: float, z: float) -> float:
    """Parametric one-sided VaR: z * sigma * sqrt(horizon) * notional (normal approximation)."""
    return z * sigma * math.sqrt(max(horizon_periods, 0.0)) * abs(notional)


# --------------------------------------------------------------------------- order book
def walk_book(book: OrderBook, side: str, size: int) -> tuple[float | None, int, float | None]:
    """Walk the opposite side of the L2 book for ``size`` contracts.

    Returns (slippage_bps_vs_mid or None if the visible book cannot fill, visible depth, avg price)."""
    levels: list[BookLevel] = book.asks if side == "buy" else book.bids
    depth = sum(max(int(lv.size), 0) for lv in levels)
    if not book.bids or not book.asks or size <= 0:
        return None, depth, None
    mid = (book.bids[0].price + book.asks[0].price) / 2
    filled, cost = 0, 0.0
    for lv in levels:
        take = min(int(lv.size), size - filled)
        if take <= 0:
            continue
        cost += take * lv.price
        filled += take
        if filled >= size:
            break
    if filled < size or filled == 0:
        return None, depth, None
    avg = cost / filled
    return abs(avg / mid - 1) * 1e4, depth, avg


def max_size_within_slippage(book: OrderBook, side: str, max_bps: float, upto: int) -> int:
    """Largest size <= upto whose average fill stays within max_bps (binary search)."""
    lo, hi = 0, max(upto, 0)
    while lo < hi:
        m = (lo + hi + 1) // 2
        bps, _, _ = walk_book(book, side, m)
        if bps is not None and bps <= max_bps + 1e-9:
            lo = m
        else:
            hi = m - 1
    return lo


def spread_bps(book: OrderBook) -> float | None:
    if not book.bids or not book.asks:
        return None
    return (book.asks[0].price / book.bids[0].price - 1) * 1e4


# --------------------------------------------------------------------------- performance
def norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def max_drawdown(rets: Sequence[float]) -> float:
    eq, peak, dd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    return dd


def grade_strategy(rets: Sequence[float], n_variants: int) -> dict[str, float | str]:
    """Go-live grade A-F from the t-statistic of mean trade return, Bonferroni-adjusted
    for the number of strategy variants tried (multiple-testing honesty).

    A: P(edge real) > 0.95, B: > 0.80, C: > 0.50, D: no reliable edge, F: reliably loses (t <= -2)."""
    n = len(rets)
    if n < 2:
        return {"grade": "F", "prob_edge_real": 0.0, "t_stat": 0.0, "n": n}
    m, sd = float(mean(rets)), float(stdev(rets))
    t = float(m / (sd / math.sqrt(n))) if sd > 0 else 0.0
    psr = norm_cdf(t)
    adj = 1 - min(1.0, (1 - psr) * max(n_variants, 1))
    if adj > 0.95:
        g = "A"
    elif adj > 0.8:
        g = "B"
    elif adj > 0.5:
        g = "C"
    elif t <= -2:
        g = "F"
    else:
        g = "D"
    return {"grade": g, "prob_edge_real": round(adj, 3), "t_stat": round(t, 2), "n": n}
