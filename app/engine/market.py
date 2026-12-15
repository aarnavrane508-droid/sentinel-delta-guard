"""Historical + live market data from Delta Exchange India, with regime classification."""
from __future__ import annotations

import threading
import time

import numpy as np
import pandas as pd

from ..delta import DeltaClient

HISTORY_DAYS = 950
_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
_LOCK = threading.Lock()
CANDLE_TTL = 600  # seconds

SYMBOLS = {"BTCUSD": "Bitcoin perpetual", "ETHUSD": "Ether perpetual"}
VOL_LABELS = ["Low vol", "Mid vol", "High vol"]
TREND_LABELS = ["Choppy", "Mixed", "Trending"]


def candles(client: DeltaClient, symbol: str, days: int = HISTORY_DAYS) -> pd.DataFrame:
    """1h OHLCV candles from Delta's public history API (cached for 10 minutes)."""
    with _LOCK:
        hit = _CACHE.get(symbol)
        if hit and time.time() - hit[0] < CANDLE_TTL:
            return hit[1]
    end = int(time.time())
    start = end - days * 86400
    rows, t = [], start
    step = 1900 * 3600
    while t < end:
        t2 = min(t + step, end)
        rows += client.candles(symbol, "1h", t, t2)
        t = t2
    df = pd.DataFrame(rows).drop_duplicates("time").sort_values("time")
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.set_index("time")[["open", "high", "low", "close", "volume"]].astype(float)
    df = df[df.volume > 0]
    with _LOCK:
        _CACHE[symbol] = (time.time(), df)
    return df


def regimes(df: pd.DataFrame) -> pd.DataFrame:
    """Volatility tercile x trend-efficiency tercile, using PAST-ONLY expanding cut-offs."""
    c = df.close
    r = np.log(c).diff()
    vol = r.rolling(168).std()                      # 7-day realised vol of hourly returns
    eff = (c - c.shift(168)).abs() / c.diff().abs().rolling(168).sum()   # trend efficiency 0..1
    out = pd.DataFrame(index=df.index)
    out["vol"], out["eff"] = vol, eff
    for name, s in (("vol", vol), ("eff", eff)):
        q1 = s.expanding(24 * 30).quantile(1 / 3).shift(1)
        q2 = s.expanding(24 * 30).quantile(2 / 3).shift(1)
        out[f"{name}_q1"], out[f"{name}_q2"] = q1, q2
        out[f"{name}_t"] = np.where(s <= q1, 0, np.where(s <= q2, 1, 2))
    out["ok"] = out.vol_q1.notna() & out.eff_q1.notna() & vol.notna() & eff.notna()
    out["cell"] = out.vol_t * 3 + out.eff_t
    tr = pd.concat([df.high - df.low, (df.high - c.shift()).abs(), (df.low - c.shift()).abs()], axis=1).max(axis=1)
    out["atr24"] = tr.rolling(24).mean()
    return out


def regime_at(reg: pd.DataFrame, ts=None) -> dict:
    row = reg.iloc[-1] if ts is None else reg.loc[:ts].iloc[-1]
    v, e = int(row.vol_t), int(row.eff_t)
    return {"time": str(row.name), "vol_t": v, "trend_t": e, "cell": v * 3 + e,
            "label": f"{VOL_LABELS[v]} · {TREND_LABELS[e]}",
            "vol_hourly": float(row.vol), "vol_daily_pct": float(row.vol * np.sqrt(24) * 100),
            "trend_eff": float(row.eff), "atr24": float(row.atr24),
            "vol_pctile_cut": [float(row.vol_q1), float(row.vol_q2)],
            "ok": bool(row.ok)}
