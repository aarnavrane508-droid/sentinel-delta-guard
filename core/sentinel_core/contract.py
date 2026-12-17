"""Strategy Health Contract: backtest a strategy on real history, tag each trade with its
entry regime, learn the regime edge map walk-forward, monitor drift with CUSUM, and grade it.

Honesty rule: nothing here is tuned to flatter a strategy. If it loses on Delta history it
gets a bad grade.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from . import stats
from .config import DEFAULT_CONFIG, SentinelConfig
from .market import TREND_LABELS, VOL_LABELS, candles_frame, compute_regimes
from .strategies import STRATEGIES, backtest_trades
from .types import EdgeCell, StrategyContract, TrackRecord, TradeRecord


def _ts(x: Any) -> float:
    return float(pd.Timestamp(x).timestamp())


@dataclass
class ContractBundle:
    """A built contract plus the data needed to make decisions as of any time."""

    contract: StrategyContract
    trades: list[TradeRecord]
    regimes: pd.DataFrame
    candles: pd.DataFrame
    position: pd.Series
    cutoff_time: float               # end of the in-sample (contract) period
    config: SentinelConfig

    def track_record_as_of(self, t: float) -> TrackRecord:
        """Only trades that had CLOSED at or before ``t`` (walk-forward; no look-ahead)."""
        known = [tr for tr in self.trades if tr.exit_time <= t]
        pos = self.position.loc[: pd.Timestamp(t, unit="s", tz="UTC")]
        return TrackRecord(
            strategy=self.contract.strategy, strategy_name=self.contract.strategy_name, trades=known,
            contract_mean=self.contract.contract_mean, contract_std=self.contract.contract_std,
            current_signal=int(pos.iloc[-1]) if len(pos) else 0,
        )


def _summary(rets: np.ndarray, days: float) -> dict[str, Any]:
    tr = rets[rets != 0]
    years = max(days / 365.25, 1e-9)
    losses = -tr[tr < 0].sum()
    return {
        "trades": int(len(tr)),
        "total_return": float(np.prod(1 + rets) - 1) if len(rets) else 0.0,
        "max_drawdown": stats.max_drawdown(list(rets)),
        "win_rate": float((tr > 0).mean()) if len(tr) else 0.0,
        "avg_trade": float(tr.mean()) if len(tr) else 0.0,
        "profit_factor": float(tr[tr > 0].sum() / losses) if losses > 0 else None,
        "sharpe": float(tr.mean() / tr.std() * np.sqrt(len(tr) / years)) if len(tr) > 2 and tr.std() > 0 else 0.0,
    }


def drift_state(track: TrackRecord, cfg: SentinelConfig) -> stats.CusumState:
    rets = [t.ret for t in track.trades]
    return stats.cusum_drift(rets, track.contract_mean, track.contract_std, cfg.cusum_slack_sd, cfg.cusum_threshold_sd)


def build_contract(
    candles: pd.DataFrame | Iterable[Mapping[str, Any]],
    strategy: str,
    symbol: str,
    cfg: SentinelConfig = DEFAULT_CONFIG,
    trades_history: Iterable[TradeRecord] | None = None,
) -> ContractBundle:
    """Build the Strategy Health Contract.

    ``trades_history`` (optional) are real live fills of the strategy; when absent the backtest
    on ``candles`` is the track record. The in-sample period is everything except the last
    ``cfg.live_window_days``, which is treated as "live" for drift monitoring."""
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy!r}")
    df = candles_frame(candles)
    reg = compute_regimes(df, cfg)
    name, fn = STRATEGIES[strategy]
    pos = fn(df)
    bt = backtest_trades(df, pos, cfg)
    rg = reg.reindex(bt["signal_time"])
    trades = [
        TradeRecord(_ts(r.signal_time), _ts(r.entry_time), _ts(r.exit_time), int(r.side), float(r.ret), int(c), bool(ok))
        for r, c, ok in zip(bt.itertuples(index=False), rg["cell"].to_numpy(), rg["ok"].fillna(False).to_numpy())
    ]
    if trades_history is not None:
        trades = sorted(list(trades) + list(trades_history), key=lambda t: t.exit_time)

    end = df.index[-1]
    cutoff = _ts(end - pd.Timedelta(days=cfg.live_window_days))
    insample = [t.ret for t in trades if t.exit_time <= cutoff]
    mu0, sd0 = stats.mean(insample), stats.stdev(insample)

    rets = np.array([t.ret for t in trades])
    days = (trades[-1].exit_time - trades[0].entry_time) / 86400 if trades else 0.0
    grade = stats.grade_strategy(list(rets), n_variants=len(STRATEGIES))
    track = TrackRecord(strategy, name, trades, mu0, sd0)
    cus = drift_state(track, cfg)
    live = [t.ret for t in trades if t.exit_time > cutoff]

    ok_trades = [t for t in trades if t.ok]
    all_ok = [t.ret for t in ok_trades]
    edge_map: list[list[EdgeCell]] = []
    for v in range(3):
        row = []
        for e in range(3):
            sel = [t.ret for t in ok_trades if t.cell == v * 3 + e]
            n = len(sel)
            shrunk = stats.shrink(n, stats.mean(sel), stats.mean(all_ok), cfg.eb_prior_strength) if all_ok else None
            row.append(EdgeCell(VOL_LABELS[v], TREND_LABELS[e], n,
                                round(stats.mean(sel) * 1e4, 1) if n else None,
                                round(shrunk * 1e4, 1) if shrunk is not None else None,
                                round(sum(1 for x in sel if x > 0) / n, 3) if n else None))
        edge_map.append(row)

    contract = StrategyContract(
        symbol=symbol, strategy=strategy, strategy_name=name,
        grade=str(grade["grade"]), grade_detail=grade, backtest=_summary(rets, days), edge_map=edge_map,
        drift={"mode": cus.mode, "level": round(min(cus.level, 1.5), 3), "alarms": cus.alarms,
               "status": {1.0: "In contract", 0.5: "Drifting: half size", 0.0: "Out of contract: paper only"}[cus.mode],
               "live_trades": len(live), "live_mean": stats.mean(live) if live else None,
               "contract_mean": mu0, "live_window_days": cfg.live_window_days},
        contract_mean=mu0, contract_std=sd0,
        history_from=df.index[0].isoformat(), history_to=end.isoformat(), n_trades=len(trades),
        config_version=cfg.fingerprint,
    )
    return ContractBundle(contract, trades, reg, df, pos, cutoff, cfg)
