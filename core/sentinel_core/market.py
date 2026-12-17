"""Regime classification from hourly candles with PAST-ONLY (expanding) tercile cut-offs.

Regime = volatility tercile x trend-efficiency tercile (9 cells).
- volatility  = std of hourly log returns over the last N bars
- efficiency  = |close_t - close_{t-N}| / sum_{i in window} |close_i - close_{i-1}|  (0 = pure chop, 1 = straight line)
Cut-offs at time t use only values strictly before t (expanding quantiles shifted by one bar),
so there is no look-ahead. See tests/test_regime.py::test_no_lookahead.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np
import pandas as pd

from .config import DEFAULT_CONFIG, SentinelConfig
from .types import RegimeState

VOL_LABELS = ("Low vol", "Mid vol", "High vol")
TREND_LABELS = ("Choppy", "Mixed", "Trending")


def candles_frame(candles: pd.DataFrame | Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Normalise candles (list of {time, open, high, low, close, volume} or a DataFrame)
    into a UTC-indexed float DataFrame sorted by time."""
    if isinstance(candles, pd.DataFrame):
        df = candles.copy()
        if not isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df["time"], unit="s", utc=True)
    else:
        rows = list(candles)
        df = pd.DataFrame(rows)
        if df.empty:
            raise ValueError("no candles")
        t = df["time"]
        df.index = pd.to_datetime(t, unit="s", utc=True) if np.issubdtype(t.dtype, np.number) else pd.to_datetime(t, utc=True)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    return df[df["close"] > 0]


def compute_regimes(df: pd.DataFrame, cfg: SentinelConfig = DEFAULT_CONFIG) -> pd.DataFrame:
    """Per-bar regime features and past-only tercile cells."""
    n = cfg.regime_window_bars
    c = df["close"]
    r = np.log(c).diff()
    vol = r.rolling(n).std()
    eff = (c - c.shift(n)).abs() / c.diff().abs().rolling(n).sum()
    out = pd.DataFrame(index=df.index)
    out["vol"], out["eff"] = vol, eff
    for name, s in (("vol", vol), ("eff", eff)):
        ex = s.expanding(cfg.regime_min_history_bars)
        out[f"{name}_q1"] = ex.quantile(1 / 3).shift(1)
        out[f"{name}_q2"] = ex.quantile(2 / 3).shift(1)
        out[f"{name}_t"] = np.where(s <= out[f"{name}_q1"], 0, np.where(s <= out[f"{name}_q2"], 1, 2))
    out["ok"] = out["vol_q1"].notna() & out["eff_q1"].notna() & vol.notna() & eff.notna()
    out["cell"] = (out["vol_t"] * 3 + out["eff_t"]).astype(int)
    return out


def tercile(value: float, q1: float, q2: float) -> int:
    return 0 if value <= q1 else (1 if value <= q2 else 2)


def regime_state(reg: pd.DataFrame, ts: pd.Timestamp | None = None, vol_multiplier: float = 1.0) -> RegimeState:
    """Regime at ``ts`` (latest bar at or before it). ``vol_multiplier`` stresses volatility
    ("what if volatility doubles?") and re-buckets the vol tercile against the same past-only cut-offs."""
    row = reg.iloc[-1] if ts is None else reg.loc[:ts].iloc[-1]
    ok = bool(row["ok"])
    vol = float(row["vol"]) * vol_multiplier if ok else float("nan")
    q1, q2 = float(row["vol_q1"]), float(row["vol_q2"])
    e1, e2 = float(row["eff_q1"]), float(row["eff_q2"])
    vt = tercile(vol, q1, q2) if ok else 1
    et = int(row["eff_t"]) if ok else 1
    return RegimeState(
        time=row.name.isoformat(), vol_tercile=vt, trend_tercile=et, cell=vt * 3 + et,
        label=f"{VOL_LABELS[vt]} · {TREND_LABELS[et]}",
        vol_hourly=vol, vol_daily=vol * float(np.sqrt(24)), trend_efficiency=float(row["eff"]),
        vol_cutoffs=(q1, q2), eff_cutoffs=(e1, e2), ok=ok,
    )


def find_scenarios(df: pd.DataFrame, reg: pd.DataFrame) -> list[dict[str, Any]]:
    """Data-driven replay moments (never hard-coded dates):
    calm trend = latest hour in Low vol · Trending, high-vol chop = latest High vol · Choppy,
    flash crash = the hour ending the largest 24h fall in the history."""
    ok = reg[reg["ok"]]
    out: list[dict[str, Any]] = []
    for key, label, cell in (("calm_trend", "Calm trend", 2), ("high_vol_chop", "High-vol chop", 6)):
        hits = ok.index[ok["cell"] == cell]
        if len(hits):
            out.append({"key": key, "label": label, "time": hits[-1].isoformat(), "cell": cell})
    ret24 = df["close"].pct_change(24)
    ret24 = ret24[ret24.index.isin(ok.index)]
    if ret24.notna().any():
        ts = ret24.idxmin()
        out.append({"key": "flash_crash", "label": "Flash crash", "time": ts.isoformat(),
                    "cell": int(reg.loc[ts, "cell"]), "move_24h_pct": round(float(ret24.min()) * 100, 1)})
    return out
