"""SQLite reference store behind a repository interface (implements the DecisionStore port).

Every decision is stored with its full inputs (alert, market snapshot, account, track-record
summary, config) and config version, so it can be replayed and audited. Order intents are
claimed with a PRIMARY KEY insert: the database itself guarantees one order per alert.

Portability: plain SQL, JSON stored as TEXT. Moving to Postgres means swapping the connection
factory and the '?' placeholder style (see INTEGRATION.md); no business logic lives here.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

from sentinel_core.types import Decision, to_dict

MIGRATIONS: list[tuple[int, str]] = [
    (1, """
    CREATE TABLE IF NOT EXISTS decisions (
        decision_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, alert_id TEXT NOT NULL, created_at REAL NOT NULL,
        source TEXT, symbol TEXT, strategy TEXT, action TEXT, computed_action TEXT, mode TEXT,
        requested_size INTEGER, approved_size INTEGER, config_version TEXT, fail_closed INTEGER,
        decision_json TEXT NOT NULL, inputs_json TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS ix_dec_account_alert ON decisions(account_id, alert_id);
    CREATE INDEX IF NOT EXISTS ix_dec_created ON decisions(created_at);
    CREATE TABLE IF NOT EXISTS order_intents (
        intent_id TEXT PRIMARY KEY, created_at REAL NOT NULL, kind TEXT, account_id TEXT, symbol TEXT, side TEXT,
        size INTEGER, reduce_only INTEGER, decision_id TEXT, payload_json TEXT, status TEXT, result_json TEXT,
        updated_at REAL);
    CREATE TABLE IF NOT EXISTS protections (
        plan_id TEXT PRIMARY KEY, created_at REAL NOT NULL, account_id TEXT, symbol TEXT, action TEXT,
        plan_json TEXT, inputs_json TEXT);
    CREATE TABLE IF NOT EXISTS contracts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, symbol TEXT, strategy TEXT, grade TEXT,
        config_version TEXT, contract_json TEXT);
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, event TEXT, payload_json TEXT);
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at REAL);
    """),
    (2, """
    CREATE TABLE IF NOT EXISTS overrides (
        id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, decision_id TEXT NOT NULL, account_id TEXT,
        alert_id TEXT, symbol TEXT, side TEXT, requested_size INTEGER, sentinel_size INTEGER, acknowledgement TEXT,
        reason TEXT, risks_json TEXT, result_json TEXT);
    CREATE INDEX IF NOT EXISTS ix_ovr_account_time ON overrides(account_id, created_at);
    """),
]


class SQLiteStore:
    def __init__(self, path: str) -> None:
        self.path = path
        self._local = threading.local()
        self._lock = threading.Lock()
        self.migrate()

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    def migrate(self) -> list[int]:
        c = self._conn()
        c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL)")
        done = {r[0] for r in c.execute("SELECT version FROM schema_migrations")}
        applied = []
        for v, sql in MIGRATIONS:
            if v in done:
                continue
            with c:
                c.executescript(sql)
                c.execute("INSERT INTO schema_migrations VALUES (?, ?)", (v, time.time()))
            applied.append(v)
        return applied

    # ------------------------------------------------------------------ DecisionStore port
    def recent_alert_ids(self, account_id: str, since: float) -> frozenset[str]:
        rows = self._conn().execute(
            "SELECT DISTINCT alert_id FROM decisions WHERE account_id=? AND created_at>=? AND fail_closed=0",
            (account_id, since)).fetchall()
        return frozenset(r[0] for r in rows)

    def save_decision(self, decision: Decision, inputs: dict[str, Any], source: str = "") -> None:
        d = to_dict(decision)
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (decision.decision_id, decision.account_id, decision.alert_id, time.time(),
                 inputs.get("alert", {}).get("source", source), decision.symbol, decision.strategy, decision.action,
                 decision.computed_action, decision.mode, decision.requested.size, decision.approved.size,
                 decision.config_version, int(decision.fail_closed), json.dumps(d, default=str),
                 json.dumps(to_dict(inputs), default=str)))

    def claim_intent(self, intent_id: str, payload: dict[str, Any]) -> bool:
        o = payload.get("order", {})
        try:
            with self._lock, self._conn() as c:
                c.execute("INSERT INTO order_intents (intent_id, created_at, kind, account_id, symbol, side, size, "
                          "reduce_only, decision_id, payload_json, status, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (intent_id, time.time(), o.get("kind"), o.get("account_id"), o.get("symbol"), o.get("side"),
                           o.get("size"), int(bool(o.get("reduce_only"))), payload.get("decision_id"),
                           json.dumps(payload, default=str), "claimed", time.time()))
            return True
        except sqlite3.IntegrityError:
            return False

    def record_order(self, intent_id: str, result: dict[str, Any]) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE order_intents SET status=?, result_json=?, updated_at=? WHERE intent_id=?",
                      (str(result.get("status")), json.dumps(result, default=str), time.time(), intent_id))

    def get_order(self, intent_id: str) -> dict[str, Any] | None:
        r = self._conn().execute("SELECT * FROM order_intents WHERE intent_id=?", (intent_id,)).fetchone()
        return _row(r, ("payload_json", "result_json")) if r else None

    # ------------------------------------------------------------------ app queries
    def get_decision(self, decision_id: str) -> dict[str, Any] | None:
        r = self._conn().execute("SELECT * FROM decisions WHERE decision_id=?", (decision_id,)).fetchone()
        return _row(r, ("decision_json", "inputs_json")) if r else None

    def save_protection(self, plan_id: str, plan: dict[str, Any], inputs: dict[str, Any]) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO protections VALUES (?,?,?,?,?,?,?)",
                      (plan_id, time.time(), plan.get("account_id"), plan.get("symbol"), plan.get("action"),
                       json.dumps(plan, default=str), json.dumps(inputs, default=str)))

    def get_protection(self, plan_id: str) -> dict[str, Any] | None:
        r = self._conn().execute("SELECT * FROM protections WHERE plan_id=?", (plan_id,)).fetchone()
        return _row(r, ("plan_json", "inputs_json")) if r else None

    def save_contract(self, contract: dict[str, Any]) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO contracts (created_at, symbol, strategy, grade, config_version, contract_json) "
                      "VALUES (?,?,?,?,?,?)", (time.time(), contract["symbol"], contract["strategy"], contract["grade"],
                                               contract["config_version"], json.dumps(contract, default=str)))

    def save_event(self, event: str, payload: dict[str, Any]) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO events (ts, event, payload_json) VALUES (?,?,?)",
                      (time.time(), event, json.dumps(payload, default=str)))

    def activity(self, limit: int = 100) -> list[dict[str, Any]]:
        c = self._conn()
        decs = c.execute("SELECT decision_id, created_at, source, symbol, strategy, action, computed_action, mode, "
                         "requested_size, approved_size, fail_closed, decision_json FROM decisions "
                         "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        orders = c.execute("SELECT * FROM order_intents ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        prots = c.execute("SELECT plan_id, created_at, symbol, action, plan_json FROM protections "
                          "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out: list[dict[str, Any]] = []
        for r in decs:
            d = json.loads(r["decision_json"])
            out.append({"kind": "decision", "id": r["decision_id"], "time": r["created_at"], "source": r["source"],
                        "symbol": r["symbol"], "strategy": r["strategy"], "action": r["action"],
                        "computed_action": r["computed_action"], "mode": r["mode"], "requested": r["requested_size"],
                        "approved": r["approved_size"], "fail_closed": bool(r["fail_closed"]),
                        "side": d["requested"]["side"], "price": d["price"], "regime": d["regime"]["label"],
                        "reason_codes": d["reason_codes"], "receipt": d["receipt"],
                        "requested_notional": d["requested"]["notional_usd"]})
        for r in orders:
            res = json.loads(r["result_json"]) if r["result_json"] else {}
            out.append({"kind": "order", "id": r["intent_id"], "time": r["created_at"], "symbol": r["symbol"],
                        "side": r["side"], "size": r["size"], "reduce_only": bool(r["reduce_only"]),
                        "order_kind": r["kind"], "status": r["status"], "decision_id": r["decision_id"],
                        "exchange_order_id": (res.get("order") or {}).get("id"), "error": res.get("error")})
        for r in prots:
            p = json.loads(r["plan_json"])
            out.append({"kind": "protect", "id": r["plan_id"], "time": r["created_at"], "symbol": r["symbol"],
                        "action": r["action"], "var95_usd": p.get("var95_usd"), "receipt": p.get("receipt")})
        out.sort(key=lambda x: -x["time"])
        return out[:limit]

    def counts(self) -> dict[str, Any]:
        c = self._conn()
        rows = c.execute("SELECT action, COUNT(*) FROM decisions GROUP BY action").fetchall()
        return {r[0]: r[1] for r in rows}

    # ------------------------------------------------------------------ overrides & journal
    def save_override(self, rec: dict[str, Any]) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO overrides (created_at, decision_id, account_id, alert_id, symbol, side, requested_size, "
                      "sentinel_size, acknowledgement, reason, risks_json, result_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (time.time(), rec["decision_id"], rec["account_id"], rec["alert_id"], rec["symbol"], rec["side"],
                       rec["requested_size"], rec["sentinel_size"], rec["acknowledgement"], rec.get("reason", ""),
                       json.dumps(rec.get("risks", [])), json.dumps(rec.get("result", {}), default=str)))

    def count_overrides(self, account_id: str, since: float) -> int:
        return int(self._conn().execute("SELECT COUNT(*) FROM overrides WHERE account_id=? AND created_at>=?",
                                        (account_id, since)).fetchone()[0])

    def overridden_alerts(self) -> dict[str, dict[str, Any]]:
        rows = self._conn().execute("SELECT alert_id, account_id, created_at, reason, risks_json FROM overrides").fetchall()
        return {f"{r['account_id']}|{r['alert_id']}": {"time": r["created_at"], "reason": r["reason"],
                                                       "risks": json.loads(r["risks_json"] or "[]")} for r in rows}

    def journal_decisions(self, limit: int = 200) -> list[dict[str, Any]]:
        """Decisions that became trades (an order intent or an override) or came from a bot/webhook.
        Unsent order-ticket previews are excluded, however many there are. Intents are matched by their
        id, which is derived from (account, alert) - see sentinel_core.decide.intent_id_for."""
        from sentinel_core.decide import intent_id_for
        c = self._conn()
        intents = {r[0] for r in c.execute("SELECT intent_id FROM order_intents")}
        overridden = {r[0] for r in c.execute("SELECT decision_id FROM overrides")}
        pick: list[str] = []
        seen: set[str] = set()
        for did, acct, alert, src in c.execute("SELECT decision_id, account_id, alert_id, source FROM decisions "
                                               "ORDER BY created_at DESC"):
            key = f"{acct}|{alert}"
            if key in seen:
                continue
            iid = intent_id_for(acct, alert)
            if src != "web" or iid in intents or iid + "r" in intents or did in overridden:
                seen.add(key)
                pick.append(did)
                if len(pick) >= limit:
                    break
        if not pick:
            return []
        marks = ",".join("?" * len(pick))
        rows = c.execute(f"SELECT * FROM decisions WHERE decision_id IN ({marks}) ORDER BY created_at DESC", pick).fetchall()  # noqa: S608
        return [_row(r, ("decision_json", "inputs_json")) for r in rows]

    def recent_decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._conn().execute("SELECT * FROM decisions ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [_row(r, ("decision_json", "inputs_json")) for r in rows]

    def intents(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        q = f"SELECT * FROM order_intents WHERE intent_id IN ({marks})"  # noqa: S608 - only "?" placeholders interpolated
        return {r["intent_id"]: _row(r, ("payload_json", "result_json")) for r in self._conn().execute(q, ids).fetchall()}

    def watch_events(self, limit: int = 50, since: float = 0.0) -> list[dict[str, Any]]:
        rows = self._conn().execute("SELECT id, ts, event, payload_json FROM events WHERE event LIKE 'watch.%' AND ts>=? "
                                    "ORDER BY id DESC LIMIT ?", (since, limit)).fetchall()
        return [{"id": r["id"], "time": r["ts"], "event": r["event"], "payload": json.loads(r["payload_json"] or "{}")}
                for r in rows]

    def get_setting(self, key: str, default: Any = None) -> Any:
        r = self._conn().execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?)", (key, json.dumps(value), time.time()))


def _row(r: sqlite3.Row, json_cols: tuple[str, ...]) -> dict[str, Any]:
    d = dict(r)
    for k in json_cols:
        if d.get(k):
            d[k.removesuffix("_json")] = json.loads(d.pop(k))
        else:
            d.pop(k, None)
    return d
