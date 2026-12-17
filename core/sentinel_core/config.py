"""Single, versioned, validated configuration for every threshold the engine uses.

The default values are documented in ``docs/ASSUMPTIONS.md``. A config is identified by
``version`` + a short content hash so that every stored decision can be reproduced.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


class ConfigError(ValueError):
    """Raised when a configuration value is out of its documented range."""


@dataclass(frozen=True)
class SentinelConfig:
    version: str = "2026.12.1"

    # --- regime classification (hourly bars)
    regime_window_bars: int = 168          # 7 days of 1h bars for vol and trend efficiency
    regime_min_history_bars: int = 720     # 30 days before expanding terciles are trusted

    # --- backtest costs (per side)
    taker_fee: float = 0.0005              # 0.05% taker fee (Delta India perps; verify per product)
    slippage: float = 0.0002               # 2 bps assumed slippage per side in backtests

    # --- regime edge (walk-forward empirical Bayes)
    eb_prior_strength: float = 15.0        # k in (n*cell_mean + k*overall)/(n+k)
    min_history_trades: int = 40           # warm-up before the edge check is trusted
    edge_resize_multiplier: float = 0.5    # size multiplier when edge is within -1 SE of zero

    # --- drift (one-sided CUSUM on trade returns)
    cusum_slack_sd: float = 0.25           # k = slack * contract sd
    cusum_threshold_sd: float = 4.0        # h = threshold * contract sd
    live_window_days: int = 60             # most recent period treated as "live" vs contract

    # --- account risk budget
    stop_sigmas: float = 2.0               # risk budget assumes a stop ~2 daily sigmas away

    # --- liquidation distance
    liq_min_sigmas: float = 3.0            # liquidation must be >= 3 daily sigmas away
    maintenance_margin: float = 0.005      # fallback; per-product value preferred

    # --- slippage
    default_max_slippage_bps: float = 10.0

    # --- funding
    funding_warn_pct_8h: float = 0.05      # paying more than this per 8h trims size
    funding_resize_multiplier: float = 0.75

    # --- alert hygiene
    stale_alert_seconds: float = 60.0
    max_data_age_seconds: float = 30.0     # live market data older than this -> fail closed

    # --- Trust Ladder
    resize_only_floor_pct: float = 25.0    # in resize-only mode a would-be BLOCK keeps this % of size

    # --- position protector
    ewma_lambda: float = 0.94              # RiskMetrics decay
    var_z: float = 1.65                    # one-sided 95%
    high_vol_tail_multiplier: float = 1.25 # fatten tails in the high-vol regime

    # --- order entry
    max_limit_deviation_pct: float = 10.0  # limit price further than this from mark = fat-finger, blocked

    # --- hard safety caps
    max_order_contracts: int = 5000
    max_leverage: int = 100

    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        checks: list[tuple[str, bool]] = [
            ("regime_window_bars", 24 <= self.regime_window_bars <= 24 * 60),
            ("regime_min_history_bars", self.regime_min_history_bars >= self.regime_window_bars),
            ("taker_fee", 0 <= self.taker_fee < 0.01),
            ("slippage", 0 <= self.slippage < 0.01),
            ("eb_prior_strength", 0 <= self.eb_prior_strength <= 1000),
            ("min_history_trades", 5 <= self.min_history_trades <= 10000),
            ("edge_resize_multiplier", 0 < self.edge_resize_multiplier <= 1),
            ("cusum_slack_sd", 0 <= self.cusum_slack_sd <= 5),
            ("cusum_threshold_sd", 0.5 <= self.cusum_threshold_sd <= 20),
            ("stop_sigmas", 0.25 <= self.stop_sigmas <= 10),
            ("liq_min_sigmas", 0.5 <= self.liq_min_sigmas <= 10),
            ("maintenance_margin", 0 < self.maintenance_margin < 0.2),
            ("funding_warn_pct_8h", 0 <= self.funding_warn_pct_8h <= 5),
            ("funding_resize_multiplier", 0 < self.funding_resize_multiplier <= 1),
            ("stale_alert_seconds", 1 <= self.stale_alert_seconds <= 3600),
            ("max_data_age_seconds", 1 <= self.max_data_age_seconds <= 3600),
            ("resize_only_floor_pct", 1 <= self.resize_only_floor_pct <= 100),
            ("ewma_lambda", 0.5 <= self.ewma_lambda < 1),
            ("var_z", 1 <= self.var_z <= 4),
            ("high_vol_tail_multiplier", 1 <= self.high_vol_tail_multiplier <= 3),
            ("max_limit_deviation_pct", 0.5 <= self.max_limit_deviation_pct <= 50),
            ("max_order_contracts", 1 <= self.max_order_contracts <= 1_000_000),
            ("max_leverage", 1 <= self.max_leverage <= 200),
        ]
        bad = [name for name, ok in checks if not ok]
        if bad:
            raise ConfigError(f"invalid Sentinel config values: {', '.join(bad)}")

    @property
    def fee_per_side(self) -> float:
        return self.taker_fee + self.slippage

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @property
    def fingerprint(self) -> str:
        """``version+hash`` identifying this exact parameter set (stored with every decision)."""
        blob = json.dumps(self.to_dict(), sort_keys=True).encode()
        return f"{self.version}+{hashlib.sha256(blob).hexdigest()[:8]}"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SentinelConfig:
        known = {f.name for f in dataclasses.fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ConfigError(f"unknown config keys: {sorted(unknown)}")
        return cls(**data)

    def replace(self, **changes: Any) -> SentinelConfig:
        return dataclasses.replace(self, **changes)


DEFAULT_CONFIG = SentinelConfig()
