"""Typed value objects for the Sentinel decision engine.

Everything here is a plain, immutable-by-convention dataclass that serialises to JSON
via :func:`to_dict`. No framework, database, network or clock dependencies.
"""
from __future__ import annotations

import dataclasses
import enum
from dataclasses import dataclass, field
from typing import Any


class Action(str, enum.Enum):
    """Final verdict for a new order (ALLOW/RESIZE/BLOCK) or an open position (HOLD/HEDGE)."""

    ALLOW = "ALLOW"
    RESIZE = "RESIZE"
    BLOCK = "BLOCK"
    HOLD = "HOLD"
    HEDGE = "HEDGE"


class Status(str, enum.Enum):
    PASS = "pass"  # noqa: S105 - check status, not a password
    WARN = "warn"
    FAIL = "fail"
    INFO = "info"


class GuardMode(str, enum.Enum):
    """Trust Ladder rollout stage, per webhook."""

    OFF = "off"                # guard not consulted (still logs)
    OBSERVE = "observe"        # compute and log what it WOULD do; send original order
    RESIZE_ONLY = "resize_only"  # may shrink, never fully block (except hard safety blocks)
    FULL = "full"              # ALLOW / RESIZE / BLOCK enforced


class Side(str, enum.Enum):
    BUY = "buy"
    SELL = "sell"


# --------------------------------------------------------------------------- inputs
@dataclass
class Alert:
    """A TradingView / bot order intent before Sentinel sees it."""

    alert_id: str               # idempotency key (stable per TradingView firing)
    account_id: str             # tenant
    symbol: str
    side: str                   # "buy" | "sell"
    size: int                   # contracts requested (> 0)
    leverage: int               # requested leverage (>= 1)
    strategy: str               # strategy key from the Health Contract registry
    trigger_time: float         # unix seconds when the alert fired
    received_time: float        # unix seconds when Sentinel received it (passed in, no clock inside)
    source: str = "web"
    order_type: str = "market_order"        # "market_order" | "limit_order"
    limit_price: float | None = None
    stop_loss: float | None = None          # optional bracket stop-loss (also defines the risk distance)
    take_profit: float | None = None        # optional bracket take-profit


@dataclass
class BookLevel:
    price: float
    size: int


@dataclass
class OrderBook:
    bids: list[BookLevel]       # best first
    asks: list[BookLevel]       # best first
    time: float = 0.0


@dataclass
class RegimeState:
    """Market regime at one instant, computed from past-only cut-offs."""

    time: str
    vol_tercile: int            # 0 low, 1 mid, 2 high
    trend_tercile: int          # 0 choppy, 1 mixed, 2 trending
    cell: int                   # vol_tercile * 3 + trend_tercile
    label: str
    vol_hourly: float           # std of hourly log returns (7-day window)
    vol_daily: float            # vol_hourly * sqrt(24), as a fraction
    trend_efficiency: float     # 0..1
    vol_cutoffs: tuple[float, float]
    eff_cutoffs: tuple[float, float]
    ok: bool = True


@dataclass
class MarketSnapshot:
    """Everything Sentinel needs to know about the market for one decision."""

    symbol: str
    price: float                # mark price (live) or replay close
    price_source: str
    contract_value: float       # underlying per contract (e.g. 0.001 BTC)
    regime: RegimeState
    book: OrderBook | None = None
    funding_rate_pct_8h: float | None = None   # Delta reports % per 8h; + means longs pay
    data_time: float = 0.0      # unix seconds of the freshest market datum
    is_replay: bool = False
    maintenance_margin: float = 0.005


@dataclass
class TradeRecord:
    """One closed backtest / live trade, tagged with its entry regime."""

    signal_time: float
    entry_time: float
    exit_time: float
    side: int                   # +1 long, -1 short
    ret: float                  # net return after fees and slippage (fraction)
    cell: int                   # regime cell at signal time
    ok: bool = True             # regime was well-defined at signal time


@dataclass
class TrackRecord:
    """A strategy's closed trades known at decision time plus its contract baseline."""

    strategy: str
    strategy_name: str
    trades: list[TradeRecord]          # MUST already be filtered to exit_time <= decision time
    contract_mean: float               # mean trade return in the in-sample (contract) period
    contract_std: float
    current_signal: int = 0


@dataclass
class AccountState:
    account_id: str
    equity_usd: float
    risk_pct: float = 1.0               # % of equity accepted as loss per trade
    max_slippage_bps: float = 10.0
    recent_alert_ids: frozenset[str] = frozenset()   # from the DecisionStore (idempotency)
    open_position_contracts: int = 0      # signed: + long, - short (same instrument)


@dataclass
class Position:
    account_id: str
    symbol: str
    size: int                    # signed contracts (+ long, - short)
    entry_price: float | None = None
    liquidation_price: float | None = None
    horizon_hours: float = 24.0
    risk_budget_usd: float = 100.0


# --------------------------------------------------------------------------- outputs
@dataclass
class CheckResult:
    id: str
    name: str
    status: str
    reason_code: str
    summary: str                 # short numeric summary
    rule: str                    # the rule applied
    effect: str = ""             # what it did to the order
    detail: str = ""             # plain-English explanation
    numbers: dict[str, Any] = field(default_factory=dict)
    multiplier: float = 1.0      # size multiplier this check applies (<= 1)
    cap: int | None = None       # absolute size cap this check applies


@dataclass
class OrderLeg:
    side: str
    size: int
    leverage: int
    notional_usd: float
    reduce_only: bool = False


@dataclass
class Decision:
    decision_id: str
    alert_id: str
    account_id: str
    symbol: str
    strategy: str
    computed_action: str          # what the full guard concluded
    action: str                   # what is enforced after the Trust Ladder mode
    mode: str
    requested: OrderLeg
    approved: OrderLeg
    checks: list[CheckResult]
    reason_codes: list[str]
    binding_check: str
    receipt: str                  # rule-based English receipt
    regime: RegimeState
    price: float
    config_version: str
    latency_ms: float = 0.0
    fail_closed: bool = False
    reduce_size: int = 0          # part of `approved` that only closes an existing opposite position (reduce-only)
    existing_position: int = 0    # signed position on this instrument when the decision was made


@dataclass
class ProtectionPlan:
    account_id: str
    symbol: str
    action: str                   # HOLD | HEDGE | NONE
    position_size: int
    notional_usd: float
    sigma_hourly: float
    sigma_daily: float
    var95_usd: float
    horizon_hours: float
    risk_budget_usd: float
    hedge: OrderLeg | None
    remaining_size: int
    reason_codes: list[str]
    receipt: str
    liq_distance_sigmas: float | None = None


@dataclass
class EdgeCell:
    vol: str
    trend: str
    n: int
    mean_bps: float | None
    shrunk_bps: float | None
    win_rate: float | None


@dataclass
class StrategyContract:
    """The Strategy Health Contract ("nutrition label")."""

    symbol: str
    strategy: str
    strategy_name: str
    grade: str
    grade_detail: dict[str, Any]
    backtest: dict[str, Any]
    edge_map: list[list[EdgeCell]]
    drift: dict[str, Any]
    contract_mean: float
    contract_std: float
    history_from: str
    history_to: str
    n_trades: int
    config_version: str


def to_dict(obj: Any) -> Any:
    """JSON-safe conversion of dataclasses / enums / tuples / frozensets."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_dict(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, enum.Enum):
        return obj.value
    if isinstance(obj, (list, tuple)):
        return [to_dict(x) for x in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(to_dict(x) for x in obj)
    if isinstance(obj, dict):
        return {str(k): to_dict(v) for k, v in obj.items()}
    if isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            return None
        return obj
    return obj
