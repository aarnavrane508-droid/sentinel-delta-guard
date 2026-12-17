"""Reference strategies (position series in {-1, 0, +1}) and a stop-and-reverse backtester.

Signals are computed on bar close and filled at the NEXT bar's open, net of fees + slippage
on both sides. These mirror common TradingView / Algo Builder templates; they are NOT tuned.
"""
from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd

from .config import DEFAULT_CONFIG, SentinelConfig


def ema_cross(df: pd.DataFrame, fast: int, slow: int) -> pd.Series:
    return np.sign(df["close"].ewm(span=fast).mean() - df["close"].ewm(span=slow).mean())


def donchian(df: pd.DataFrame, n: int) -> pd.Series:
    hi = df["high"].rolling(n).max().shift(1)
    lo = df["low"].rolling(n).min().shift(1)
    p = pd.Series(np.where(df["close"] > hi, 1.0, np.where(df["close"] < lo, -1.0, np.nan)), index=df.index)
    return p.ffill().fillna(0.0)


def supertrend(df: pd.DataFrame, n: int = 10, m: float = 3.0) -> pd.Series:
    c = df["close"]
    tr = pd.concat([df["high"] - df["low"], (df["high"] - c.shift()).abs(), (df["low"] - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(n).mean().to_numpy()
    mid = ((df["high"] + df["low"]) / 2).to_numpy()
    up, dn, cl = mid - m * atr, mid + m * atr, c.to_numpy()
    d = np.zeros(len(df))
    fu, fd = up.copy(), dn.copy()
    for i in range(1, len(df)):
        if np.isnan(atr[i]):
            continue
        fu[i] = max(up[i], fu[i - 1]) if cl[i - 1] > fu[i - 1] else up[i]
        fd[i] = min(dn[i], fd[i - 1]) if cl[i - 1] < fd[i - 1] else dn[i]
        d[i] = 1 if cl[i] > fd[i - 1] else (-1 if cl[i] < fu[i - 1] else d[i - 1])
    return pd.Series(d, index=df.index)


STRATEGIES: dict[str, tuple[str, Callable[[pd.DataFrame], pd.Series]]] = {
    "ema_21_55": ("EMA 21/55 crossover", lambda d: ema_cross(d, 21, 55)),
    "ema_50_200": ("EMA 50/200 crossover", lambda d: ema_cross(d, 50, 200)),
    "donchian_48": ("Donchian 48h breakout", lambda d: donchian(d, 48)),
    "supertrend_10_3": ("Supertrend (10, 3)", lambda d: supertrend(d)),
}


def backtest_trades(df: pd.DataFrame, pos: pd.Series, cfg: SentinelConfig = DEFAULT_CONFIG) -> pd.DataFrame:
    """Stop-and-reverse trades from a position series.

    Returns columns: signal_time, entry_time, exit_time, side, ret (net of 2 x fee_per_side)."""
    p = pos.to_numpy()
    changes = [i for i in (np.where(np.diff(p) != 0)[0] + 1) if p[i] != 0]
    opens = df["open"].to_numpy()
    idx = df.index
    rows = []
    for a, b in zip(changes[:-1], changes[1:]):
        if b + 1 >= len(df):
            break
        en, ex = opens[a + 1], opens[b + 1]
        side = int(p[a])
        rows.append((idx[a], idx[a + 1], idx[b + 1], side, side * (ex / en - 1) - 2 * cfg.fee_per_side))
    return pd.DataFrame(rows, columns=["signal_time", "entry_time", "exit_time", "side", "ret"])
