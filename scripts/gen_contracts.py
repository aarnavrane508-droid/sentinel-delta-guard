"""Generate language-agnostic contracts:
  contracts/openapi.json            the HTTP API (from FastAPI)
  contracts/schemas/*.schema.json   Alert, Decision, CheckResult, StrategyContract, ProtectionPlan (from the dataclasses)
  contracts/golden/*.json           input -> expected decision vectors any re-implementation must reproduce
Run:  python scripts/gen_contracts.py            (regenerate)
      python scripts/gen_contracts.py --check    (CI: fail if committed files are out of date)
"""
from __future__ import annotations

import dataclasses
import json
import sys
import types
import typing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "core"))

from sentinel_core import types as T  # noqa: E402
from sentinel_core import GuardMode, decide, to_dict  # noqa: E402
from sentinel_core.types import AccountState, Alert, BookLevel, MarketSnapshot, OrderBook, RegimeState, TrackRecord, TradeRecord  # noqa: E402

OUT = ROOT / "contracts"
PRIM = {str: {"type": "string"}, int: {"type": "integer"}, float: {"type": "number"}, bool: {"type": "boolean"},
        typing.Any: {}}


def schema_for(tp, defs):
    origin = typing.get_origin(tp)
    if tp in PRIM:
        return PRIM[tp]
    if origin in (typing.Union, types.UnionType):
        return {"anyOf": [schema_for(a, defs) for a in typing.get_args(tp)]}
    if tp is type(None):
        return {"type": "null"}
    if origin in (list, frozenset, set):
        return {"type": "array", "items": schema_for(typing.get_args(tp)[0], defs)}
    if origin is tuple:
        return {"type": "array", "items": [schema_for(a, defs) for a in typing.get_args(tp)]}
    if origin is dict:
        return {"type": "object"}
    if dataclasses.is_dataclass(tp):
        name = tp.__name__
        if name not in defs:
            defs[name] = {}
            hints = typing.get_type_hints(tp, vars(T))
            props = {f.name: schema_for(hints[f.name], defs) for f in dataclasses.fields(tp)}
            req = [f.name for f in dataclasses.fields(tp)
                   if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING]
            defs[name] = {"type": "object", "properties": props, "required": req, "additionalProperties": False}
        return {"$ref": f"#/$defs/{name}"}
    return {}


def build_schemas() -> dict[str, dict]:
    out = {}
    for cls in (T.Alert, T.Decision, T.CheckResult, T.StrategyContract, T.ProtectionPlan):
        defs: dict = {}
        ref = schema_for(cls, defs)
        out[cls.__name__] = {"$schema": "https://json-schema.org/draft/2020-12/schema",
                             "$id": f"https://sentinel.example/schemas/{cls.__name__}.schema.json",
                             "title": cls.__name__, **ref, "$defs": defs}
    return out


def regime(cell: int, vol_daily: float) -> RegimeState:
    v, e = divmod(cell, 3)
    return RegimeState("2026-12-17T00:00:00+00:00", v, e, cell, f"cell {cell}", vol_daily / 24 ** 0.5, vol_daily, 0.3,
                       (0.002, 0.004), (0.1, 0.2), True)


def golden() -> list[dict]:
    """Small, fully synthetic, deterministic inputs that exercise every verdict path."""
    t0 = 1_800_000_000.0
    good = [TradeRecord(t0 - 1e6 + i, t0 - 1e6 + i + 1, t0 - 1e6 + i + 2, 1, 0.004 if i % 3 else -0.002, 2) for i in range(60)]
    bad = [TradeRecord(t0 - 1e6 + i, t0 - 1e6 + i + 1, t0 - 1e6 + i + 2, 1, -0.006 if i % 4 else 0.002, 6) for i in range(60)]
    mix = [x for pair in zip(good[:30], bad[:30]) for x in pair]
    book = OrderBook([BookLevel(49_999.5 - i, 500) for i in range(40)], [BookLevel(50_000.5 + i, 500) for i in range(40)])
    cases = [
        ("allow_calm_trend", dict(size=5, leverage=5), mix, regime(2, 0.015), {}, GuardMode.FULL),
        ("block_negative_edge", dict(size=5, leverage=5), mix, regime(6, 0.04), {}, GuardMode.FULL),
        ("resize_risk_and_leverage", dict(size=200, leverage=100), mix, regime(2, 0.03), {}, GuardMode.FULL),
        ("observe_passes_original", dict(size=5, leverage=5), mix, regime(6, 0.04), {}, GuardMode.OBSERVE),
        ("resize_only_floor", dict(size=40, leverage=5), mix, regime(6, 0.04), {}, GuardMode.RESIZE_ONLY),
        ("duplicate_alert", dict(size=5, leverage=5), mix, regime(2, 0.015), {"dup": True}, GuardMode.OBSERVE),
        ("stale_alert", dict(size=5, leverage=5, age=600), mix, regime(2, 0.015), {}, GuardMode.FULL),
        ("thin_book_slippage", dict(size=4000, leverage=2), good, regime(2, 0.002), {"equity": 1e7, "slip": 0.5}, GuardMode.FULL),
        ("drift_alarm_paper_only", dict(size=5, leverage=5), mix, regime(2, 0.015), {"mu0": 0.004}, GuardMode.FULL),
    ]
    out = []
    for name, a, trades, reg, extra, mode in cases:
        alert = Alert(f"g-{name}", "acct", "BTCUSD", "buy", a["size"], a["leverage"], "ema_21_55",
                      t0 - a.get("age", 0), t0)
        snap = MarketSnapshot("BTCUSD", 50_000.0, "golden", 0.001, reg, book, 0.01, t0, False, 0.005)
        rets = [x.ret for x in trades]
        from sentinel_core.stats import mean as _mean, stdev as _stdev  # noqa: PLC0415
        mu, sd = _mean(rets), _stdev(rets)
        track = TrackRecord("ema_21_55", "EMA 21/55 crossover", trades, extra.get("mu0", mu), sd)
        acct = AccountState("acct", extra.get("equity", 10_000.0), 2.0, extra.get("slip", 10.0),
                            frozenset({alert.alert_id}) if extra.get("dup") else frozenset())
        d = decide(alert, snap, track, acct, mode=mode)
        out.append({"name": name, "input": {"alert": to_dict(alert), "market": to_dict(snap), "track_record": to_dict(track),
                                            "account": to_dict(acct), "mode": mode.value},
                    "expected": {"action": d.action, "computed_action": d.computed_action,
                                 "approved_size": d.approved.size, "approved_leverage": d.approved.leverage,
                                 "reason_codes": d.reason_codes}})
    return out


def files() -> dict[Path, str]:
    from app.main import create_app  # noqa: PLC0415
    from app.services.sentinel import SentinelService  # noqa: PLC0415
    from app.settings import Settings  # noqa: PLC0415
    svc = SentinelService(Settings(webhook_token="x" * 32, db_path=":memory:"))
    spec = create_app(svc, warm=False).openapi()
    res = {OUT / "openapi.json": json.dumps(spec, indent=2, sort_keys=True)}
    for name, s in build_schemas().items():
        res[OUT / "schemas" / f"{name}.schema.json"] = json.dumps(s, indent=2, sort_keys=True)
    for g in golden():
        res[OUT / "golden" / f"{g['name']}.json"] = json.dumps(g, indent=2, sort_keys=True)
    return {k: v + "\n" for k, v in res.items()}


if __name__ == "__main__":
    check = "--check" in sys.argv
    stale = []
    for path, text in files().items():
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(str(path.relative_to(ROOT)))
                if len(stale) == 1 and path.exists():
                    import difflib  # noqa: PLC0415
                    print("".join(list(difflib.unified_diff(path.read_text(encoding="utf-8").splitlines(True),
                                                            text.splitlines(True), "committed", "generated"))[:40]))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    if check and stale:
        print("Contracts out of date:", *stale, sep="\n  ")
        sys.exit(1)
    print("contracts OK" if check else f"wrote {len(files())} files to contracts/")
