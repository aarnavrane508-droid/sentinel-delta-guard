"""Golden vectors: the committed input -> expected decision files must reproduce exactly.
Any re-implementation (Go, Java, Rust inside Delta) can run the same files."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentinel_core import GuardMode, decide
from sentinel_core.types import AccountState, Alert, BookLevel, MarketSnapshot, OrderBook, RegimeState, TrackRecord, TradeRecord

GOLDEN = Path(__file__).resolve().parents[2] / "contracts" / "golden"
FILES = sorted(GOLDEN.glob("*.json"))


def _load(inp):
    m = dict(inp["market"])
    r = dict(m["regime"])
    r["vol_cutoffs"], r["eff_cutoffs"] = tuple(r["vol_cutoffs"]), tuple(r["eff_cutoffs"])
    book = m["book"]
    m.update(regime=RegimeState(**r), book=OrderBook([BookLevel(**x) for x in book["bids"]],
                                                    [BookLevel(**x) for x in book["asks"]], book["time"]))
    t = dict(inp["track_record"])
    t["trades"] = [TradeRecord(**x) for x in t["trades"]]
    a = dict(inp["account"])
    a["recent_alert_ids"] = frozenset(a["recent_alert_ids"])
    return Alert(**inp["alert"]), MarketSnapshot(**m), TrackRecord(**t), AccountState(**a), GuardMode(inp["mode"])


def test_golden_files_exist():
    assert len(FILES) >= 8


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_golden(path):
    g = json.loads(path.read_text(encoding="utf-8"))
    alert, snap, track, acct, mode = _load(g["input"])
    d = decide(alert, snap, track, acct, mode=mode)
    exp = g["expected"]
    assert d.action == exp["action"]
    assert d.computed_action == exp["computed_action"]
    assert d.approved.size == exp["approved_size"]
    assert d.approved.leverage == exp["approved_leverage"]
    assert d.reason_codes == exp["reason_codes"]
