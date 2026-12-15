"""Value for Delta: cohort simulation of Trading Bot users on real Delta history.

Each simulated trader starts on a different date with the same capital and runs one of the
strategies for `window_days`. A trader who loses `churn_loss_pct` of their capital quits (churns),
which is what blown-up retail bot users do. We compare cohorts trading every alert (today)
against cohorts protected by Sentinel's walk-forward decisions, and measure survival,
active days, notional volume and fee revenue for Delta.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .contract import STRATEGIES, Contract


def simulate(contracts: list[Contract], start_capital: float = 1000.0, exposure: float = 3.0,
             churn_loss_pct: float = 50.0, window_days: int = 90, start_every_days: int = 7,
             fee_rate_pct: float = 0.05) -> dict:
    rows = []
    for c in contracts:
        t = c.trades[c.trades.action != "warm-up"].reset_index(drop=True)
        if len(t) < 10:
            continue
        first, last = t.entry_time.iloc[0], t.exit_time.iloc[-1] - pd.Timedelta(days=window_days)
        starts = pd.date_range(first, last, freq=f"{start_every_days}D")
        for s in starts:
            w = t[(t.entry_time >= s) & (t.exit_time <= s + pd.Timedelta(days=window_days))]
            if not len(w):
                continue
            for mode, mult in (("today", np.ones(len(w))), ("sentinel", w.size_sentinel.values)):
                eq, vol, active_end, churned = start_capital, 0.0, s + pd.Timedelta(days=window_days), False
                for r, m, ext in zip(w.ret.values, mult, w.exit_time):
                    if m <= 0:
                        continue
                    notional = eq * exposure * m
                    vol += 2 * notional            # entry + exit
                    eq *= 1 + exposure * m * r
                    if eq <= start_capital * (1 - churn_loss_pct / 100):
                        churned, active_end = True, ext
                        break
                rows.append({"strategy": c.strategy, "symbol": c.symbol, "start": s, "mode": mode,
                             "survived": not churned, "active_days": (active_end - s).total_seconds() / 86400,
                             "volume": vol, "pnl_pct": (eq / start_capital - 1) * 100})
    df = pd.DataFrame(rows)
    out = {"assumptions": {"start_capital_usd": start_capital, "exposure_x_equity": exposure,
                           "churn_when_loss_pct": churn_loss_pct, "window_days": window_days,
                           "fee_rate_pct": fee_rate_pct, "cohorts": int(len(df) // 2),
                           "strategies": sorted({STRATEGIES[s][0] for s in df.strategy.unique()}) if len(df) else []}}
    for mode in ("today", "sentinel"):
        d = df[df["mode"] == mode]
        out[mode] = {"survival_pct": round(float(d.survived.mean() * 100), 1),
                     "avg_active_days": round(float(d.active_days.mean()), 1),
                     "volume_per_trader_usd": round(float(d.volume.mean()), 0),
                     "fees_per_trader_usd": round(float(d.volume.mean() * fee_rate_pct / 100), 2),
                     "median_pnl_pct": round(float(d.pnl_pct.median()), 1)}
        # lifetime: a trader who survives a quarter keeps trading; churn is geometric
        churn = max(1 - d.survived.mean(), 1e-3)
        out[mode]["expected_lifetime_quarters"] = round(float(1 / churn), 2)
        out[mode]["lifetime_volume_usd"] = round(float(d.volume.mean() / churn), 0)
        out[mode]["lifetime_fees_usd"] = round(float(d.volume.mean() * fee_rate_pct / 100 / churn), 2)
    return out


def scale(sim: dict, bot_users: int, new_users_pct: float = 0.0) -> dict:
    """Translate per-trader results into platform numbers for `bot_users` Trading Bot users per quarter."""
    a, b = sim["today"], sim["sentinel"]
    w = sim["assumptions"]["window_days"]
    q = 91.25 / w
    res = {}
    for k, d, n in (("today", a, bot_users), ("sentinel", b, bot_users * (1 + new_users_pct / 100))):
        res[k] = {"users": int(n), "still_active_after_quarter": int(n * d["survival_pct"] / 100),
                  "quarterly_volume_usd": n * d["volume_per_trader_usd"] * q,
                  "quarterly_fees_usd": n * d["fees_per_trader_usd"] * q}
        res[k]["lifetime_fees_usd"] = n * d["lifetime_fees_usd"]
        res[k]["lifetime_volume_usd"] = n * d["lifetime_volume_usd"]
    keys = ("still_active_after_quarter", "quarterly_volume_usd", "quarterly_fees_usd", "lifetime_volume_usd", "lifetime_fees_usd")
    res["delta"] = {k: res["sentinel"][k] - res["today"][k] for k in keys}
    res["delta_pct"] = {k: (res["sentinel"][k] / res["today"][k] - 1) * 100 if res["today"][k] else None for k in keys}
    return res
