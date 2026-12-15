"""Health Contract: backtest a strategy on Delta history, learn its regime edge map,
grade it, and replay the Sentinel guard walk-forward (no look-ahead) for drift + value analysis."""
from __future__ import annotations

import math
import threading
import time

import numpy as np
import pandas as pd

from .market import TREND_LABELS, VOL_LABELS, regimes

FEE_SIDE = 0.0005 + 0.0002      # taker fee + slippage per side, used in backtests
MIN_HIST, PRIOR_N = 40, 15      # walk-forward warm-up trades, empirical-Bayes prior strength
LIVE_WINDOW_DAYS = 60           # most recent period treated as "live" for drift monitoring


# ----------------------------------------------------------------------------- strategies
def _ema_cross(df, f, s):
    return np.sign(df.close.ewm(span=f).mean() - df.close.ewm(span=s).mean())


def _donchian(df, n):
    hi, lo = df.high.rolling(n).max().shift(1), df.low.rolling(n).min().shift(1)
    p = pd.Series(np.where(df.close > hi, 1, np.where(df.close < lo, -1, np.nan)), index=df.index)
    return p.ffill().fillna(0)


def _supertrend(df, n=10, m=3.0):
    tr = pd.concat([df.high - df.low, (df.high - df.close.shift()).abs(), (df.low - df.close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(n).mean().values
    mid = ((df.high + df.low) / 2).values
    up, dn, c = mid - m * atr, mid + m * atr, df.close.values
    d = np.zeros(len(df))
    fu, fd = up.copy(), dn.copy()
    for i in range(1, len(df)):
        if np.isnan(atr[i]):
            continue
        fu[i] = max(up[i], fu[i - 1]) if c[i - 1] > fu[i - 1] else up[i]
        fd[i] = min(dn[i], fd[i - 1]) if c[i - 1] < fd[i - 1] else dn[i]
        d[i] = 1 if c[i] > fd[i - 1] else (-1 if c[i] < fu[i - 1] else d[i - 1])
    return pd.Series(d, index=df.index)


STRATEGIES = {
    "ema_21_55": ("EMA 21/55 crossover", lambda d: _ema_cross(d, 21, 55)),
    "ema_50_200": ("EMA 50/200 crossover", lambda d: _ema_cross(d, 50, 200)),
    "donchian_48": ("Donchian 48h breakout", lambda d: _donchian(d, 48)),
    "supertrend_10_3": ("Supertrend (10, 3)", lambda d: _supertrend(d)),
}


def to_trades(df: pd.DataFrame, pos: pd.Series) -> pd.DataFrame:
    """Stop-and-reverse trades: signal on bar close, fill at next bar open."""
    p = pos.values
    ch = [i for i in (np.where(np.diff(p) != 0)[0] + 1) if p[i] != 0]
    out = []
    for a, b in zip(ch[:-1], ch[1:]):
        if b + 1 >= len(df):
            break
        en, ex = df.open.iloc[a + 1], df.open.iloc[b + 1]
        out.append((df.index[a], df.index[a + 1], df.index[b + 1], int(p[a]), p[a] * (ex / en - 1) - 2 * FEE_SIDE))
    return pd.DataFrame(out, columns=["signal_time", "entry_time", "exit_time", "side", "ret"])


# ----------------------------------------------------------------------------- walk-forward guard
def cell_expectancy(rets: np.ndarray, cells: np.ndarray, cell: int) -> dict:
    """Empirical-Bayes expectancy of the strategy in one regime cell, shrunk to its overall mean."""
    g_mu, g_sd = float(rets.mean()), float(rets.std(ddof=1)) if len(rets) > 1 else 0.0
    sel = rets[cells == cell]
    n = len(sel)
    post = (n * sel.mean() + PRIOR_N * g_mu) / (n + PRIOR_N) if n else g_mu
    se = g_sd / math.sqrt(n + PRIOR_N) if g_sd else 0.0
    return {"n_cell": n, "cell_mean": float(sel.mean()) if n else None, "global_mean": g_mu,
            "edge": float(post), "se": float(se), "n_total": len(rets),
            "win_rate_cell": float((sel > 0).mean()) if n else None}


def regime_action(edge: float, se: float) -> tuple[str, float]:
    if edge > 0:
        return "allow", 1.0
    if edge > -se:
        return "resize", 0.5
    return "block", 0.0


def walk_forward(t: pd.DataFrame, reg: pd.DataFrame) -> pd.DataFrame:
    rg = reg.reindex(t.signal_time)
    t = t.assign(cell=rg.cell.values.astype(int), ok=rg.ok.values.astype(bool))
    exit_ns = t.exit_time.values.astype("datetime64[ns]")
    sig_ns = t.signal_time.values.astype("datetime64[ns]")
    rets, cells, oks = t.ret.values, t.cell.values, t.ok.values
    edge, se, size, act = [], [], [], []
    for i in range(len(t)):
        known = (exit_ns <= sig_ns[i]) & oks
        if known.sum() < MIN_HIST or not oks[i]:
            edge.append(np.nan); se.append(np.nan); size.append(1.0); act.append("warm-up"); continue
        e = cell_expectancy(rets[known], cells[known], cells[i])
        a, s = regime_action(e["edge"], e["se"])
        edge.append(e["edge"]); se.append(e["se"]); size.append(s); act.append(a)
    return t.assign(edge=edge, se=se, size_guard=size, action=act)


def drift_modes(rets: np.ndarray, mu0: float, sd0: float):
    """One-sided CUSUM of under-performance vs the contract; de-risk ladder 1 -> 0.5 -> 0 (paper).
    Returns the mode applied before each trade, the CUSUM level after each trade (0..1 of the limit),
    and the mode / level that apply to the NEXT trade."""
    k, h = 0.25 * sd0, 4 * sd0
    s, mode, modes, stat = 0.0, 1.0, [], []
    for r in rets:
        modes.append(mode)
        s = max(0.0, s + (mu0 - r) - k)
        if s > h:
            mode = 0.0 if mode <= 0.5 else 0.5
            s = h / 2
        elif s == 0.0 and mode < 1.0:
            mode = min(1.0, mode + 0.5)
        stat.append(s / h if h else 0.0)
    return np.array(modes), np.array(stat), mode, (s / h if h else 0.0)


# ----------------------------------------------------------------------------- stats & grade
def max_dd(r) -> float:
    eq = np.cumprod(1 + np.asarray(r, dtype=float))
    return float((eq / np.maximum.accumulate(eq) - 1).min()) if len(eq) else 0.0


def _norm_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def grade(rets: np.ndarray, n_variants: int = len(STRATEGIES)) -> dict:
    """Probabilistic Sharpe vs zero, penalised for the number of variants tried (Bonferroni-style)."""
    n = len(rets)
    mu, sd = rets.mean(), rets.std(ddof=1)
    t = mu / (sd / math.sqrt(n)) if sd > 0 else 0.0
    psr = _norm_cdf(t)
    adj = 1 - min(1.0, (1 - psr) * n_variants)       # probability the edge is real after multiple testing
    g = "A" if adj > 0.95 else "B" if adj > 0.8 else "C" if adj > 0.5 else "D"
    return {"grade": g, "prob_edge_real": round(adj, 3), "t_stat": round(t, 2)}


def summary(rets: np.ndarray, days: float) -> dict:
    tr = rets[rets != 0]
    years = max(days / 365.25, 1e-9)
    return {"trades": int(len(tr)), "total_return": float(np.prod(1 + rets) - 1), "max_drawdown": max_dd(rets),
            "win_rate": float((tr > 0).mean()) if len(tr) else 0.0,
            "avg_trade": float(tr.mean()) if len(tr) else 0.0,
            "profit_factor": float(tr[tr > 0].sum() / -tr[tr < 0].sum()) if (tr < 0).any() else None,
            "sharpe": float(tr.mean() / tr.std() * math.sqrt(len(tr) / years)) if len(tr) > 2 and tr.std() > 0 else 0.0}


# ----------------------------------------------------------------------------- contract object
class Contract:
    def __init__(self, symbol: str, strategy: str, df: pd.DataFrame):
        self.symbol, self.strategy = symbol, strategy
        self.name = STRATEGIES[strategy][0]
        self.df = df
        self.reg = regimes(df)
        self.pos = STRATEGIES[strategy][1](df)
        self.trades = walk_forward(to_trades(df, self.pos), self.reg)
        self.built_at = time.time()
        cutoff = df.index[-1] - pd.Timedelta(days=LIVE_WINDOW_DAYS)
        hist = self.trades[self.trades.exit_time <= cutoff]
        self.mu0, self.sd0 = float(hist.ret.mean()), float(hist.ret.std())
        modes, stat, _, _ = drift_modes(self.trades.ret.values, self.mu0, self.sd0)
        self.trades["drift_mode"], self.trades["cusum"] = modes, stat
        self.trades["size_sentinel"] = self.trades.size_guard * self.trades.drift_mode
        self.cutoff = cutoff

    # current position of the strategy (what the next alert would be)
    def current_signal(self, ts=None) -> int:
        p = self.pos if ts is None else self.pos.loc[:ts]
        return int(p.iloc[-1]) if len(p) else 0

    def closed_before(self, ts) -> pd.DataFrame:
        t = self.trades
        return t[(t.exit_time <= ts) & t.ok]

    def expectancy_now(self, cell: int, ts=None) -> dict:
        ts = ts or self.df.index[-1]
        known = self.closed_before(ts)
        return cell_expectancy(known.ret.values, known.cell.values, cell)

    def drift_now(self, ts=None) -> dict:
        t = self.trades if ts is None else self.trades[self.trades.exit_time <= ts]
        if not len(t):
            return {"mode": 1.0, "cusum": 0.0, "status": "no history"}
        live = t[t.exit_time > self.cutoff]
        _, _, mode, level = drift_modes(t.ret.values, self.mu0, self.sd0)
        status = {1.0: "In contract", 0.5: "Drifting: half size", 0.0: "Out of contract: paper only"}[mode]
        return {"mode": mode, "cusum": round(min(level, 1.0), 3), "status": status,
                "contract_mean_trade": self.mu0, "live_trades": int(len(live)),
                "live_mean_trade": float(live.ret.mean()) if len(live) else None,
                "live_window_days": LIVE_WINDOW_DAYS}

    def edge_map(self) -> list[list[dict]]:
        t = self.trades[self.trades.ok]
        out = []
        for v in range(3):
            row = []
            for e in range(3):
                sel = t.ret[t.cell == v * 3 + e]
                row.append({"vol": VOL_LABELS[v], "trend": TREND_LABELS[e], "n": int(len(sel)),
                            "bps": round(float(sel.mean()) * 1e4, 1) if len(sel) else None})
            out.append(row)
        return out

    def report(self) -> dict:
        t = self.trades
        ev = t[t.action != "warm-up"]
        days = (t.exit_time.iloc[-1] - t.entry_time.iloc[0]).days
        days_ev = (ev.exit_time.iloc[-1] - ev.entry_time.iloc[0]).days
        eq_base = np.cumprod(1 + ev.ret.values)
        eq_sent = np.cumprod(1 + (ev.ret * ev.size_sentinel).values)
        step = max(1, len(ev) // 150)
        return {
            "symbol": self.symbol, "strategy": self.strategy, "strategy_name": self.name,
            "history": {"from": str(self.df.index[0]), "to": str(self.df.index[-1]), "bars": int(len(self.df))},
            "backtest": summary(t.ret.values, days),
            "grade": grade(t.ret.values),
            "edge_map": self.edge_map(),
            "drift": self.drift_now(),
            "current_signal": self.current_signal(),
            "walk_forward": {
                "from": str(ev.entry_time.iloc[0].date()), "to": str(ev.exit_time.iloc[-1].date()),
                "baseline": summary(ev.ret.values, days_ev),
                "sentinel": summary((ev.ret * ev.size_sentinel).values, days_ev),
                "blocked": int((ev.size_guard == 0).sum()), "resized": int((ev.size_guard == 0.5).sum()),
                "avg_ret_blocked": float(ev.ret[ev.size_guard == 0].mean()) if (ev.size_guard == 0).any() else None,
                "avg_ret_allowed": float(ev.ret[ev.size_guard == 1].mean()) if (ev.size_guard == 1).any() else None,
                "curve": {"t": [str(x.date()) for x in ev.exit_time.iloc[::step]],
                          "baseline": [round(float(x), 4) for x in eq_base[::step]],
                          "sentinel": [round(float(x), 4) for x in eq_sent[::step]]},
            },
        }


_CONTRACTS: dict[tuple[str, str], Contract] = {}
_CLOCK = threading.Lock()


def get_contract(symbol: str, strategy: str, df: pd.DataFrame) -> Contract:
    key = (symbol, strategy)
    with _CLOCK:
        c = _CONTRACTS.get(key)
        if c is not None and c.df.index[-1] == df.index[-1]:
            return c
    c = Contract(symbol, strategy, df)
    with _CLOCK:
        _CONTRACTS[key] = c
    return c
