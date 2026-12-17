"""Night Watch service: live guard for open Delta positions + real-night replay + history study.

Live loop (every 30 s while enabled): read the real signed positions from the Delta account, the live
mark and EWMA volatility, run ``sentinel_core.watch.watch_step`` and act on the trader's chosen mode:

* ``alert``   - log the event only;
* ``prepare`` - log it with a ready-to-send reduce-only order the trader confirms with one click;
* ``auto``    - send it: a reduce-only market order (HEDGE) or a Delta position stop (STOP).

Every action is reduce-only; the kill switch never blocks it (it only lowers risk).
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any

import pandas as pd

from sentinel_core import stats
from sentinel_core.safety import ApprovedOrder, InvariantViolation, assert_sendable
from sentinel_core.watch import WatchLimits, liquidation_study, replay_night, watch_step

from ..adapters.delta_http import DeltaError
from ..settings import SYMBOLS

if TYPE_CHECKING:
    from .sentinel import SentinelService

log = logging.getLogger("sentinel")
DEFAULT_CFG = {"enabled": False, "mode": "prepare", "loss_budget_usd": 50.0, "min_liq_moves": 2.0, "horizon_h": 8.0}
MODES = ("alert", "prepare", "auto")
TICK_S = 30
REPEAT_S = 600            # repeat a non-HOLD event for the same symbol at most every 10 minutes


class NightWatch:
    def __init__(self, svc: SentinelService) -> None:
        self.svc = svc
        self._lock = threading.Lock()
        self._last: dict[str, dict[str, Any]] = {}        # symbol -> latest decision view
        self._last_logged: dict[str, tuple[str, float]] = {}
        self._pending: dict[str, dict[str, Any]] = {}     # action_id -> prepared order
        self._study: dict[str, tuple[float, dict[str, Any]]] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.last_tick: float | None = None
        self.last_error: str | None = None

    # ------------------------------------------------------------------ config
    def config(self) -> dict[str, Any]:
        cfg = dict(DEFAULT_CFG)
        cfg.update(self.svc.store.get_setting("night_watch", {}) or {})
        return cfg

    def set_config(self, **kw: Any) -> dict[str, Any]:
        cfg = self.config()
        for k, v in kw.items():
            if v is not None:
                cfg[k] = v
        if cfg["mode"] not in MODES:
            raise ValueError("mode must be alert, prepare or auto")
        WatchLimits(cfg["loss_budget_usd"], cfg["min_liq_moves"], cfg["horizon_h"])      # validates
        self.svc.store.set_setting("night_watch", cfg)
        self._event("watch.config", {"config": cfg})
        if cfg["enabled"]:
            self.start()
        return cfg

    def limits(self) -> WatchLimits:
        c = self.config()
        return WatchLimits(float(c["loss_budget_usd"]), float(c["min_liq_moves"]), float(c["horizon_h"]))

    # ------------------------------------------------------------------ live loop
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="night-watch")
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.config()["enabled"]:
                try:
                    self.tick()
                except Exception as e:                    # never kill the loop; surface the error
                    self.last_error = f"{type(e).__name__}: {e}"
                    log.warning(f"night watch tick failed: {self.last_error}")
            self._stop.wait(TICK_S)

    def tick(self) -> dict[str, Any]:
        """One pass over the live account. Returns the per-symbol decisions."""
        svc = self.svc
        cfg, lim = self.config(), self.limits()
        if not svc.s.has_keys:
            raise ValueError("No Delta API key configured; Night Watch needs your account positions.")
        acc = svc.account_access(max_age=15.0)
        if not acc["ok"]:
            raise ValueError(acc["message"])
        positions = {p.symbol: p for p in svc.accounts.positions(svc.s.default_account_id) if p.symbol in SYMBOLS}
        out: dict[str, Any] = {}
        now = time.time()
        for sym in SYMBOLS:
            p = positions.get(sym)
            snap = svc.market.snapshot(sym, now, 1.0)
            sig = stats.ewma_sigma(list(svc.market.hourly_returns(sym)), svc.cfg.ewma_lambda)
            d = watch_step(p.size if p else 0, snap.price, sig, snap.contract_value,
                           p.liquidation_price if p else None, lim, svc.cfg)
            view = {"symbol": sym, "time": now, "action": d.action, "size": d.size, "mark": d.mark,
                    "sigma_h_pct": round(d.sigma_h * 100, 3), "var95_usd": d.var95_usd, "liq_price": d.liq_price,
                    "liq_moves": d.liq_moves, "entry": p.entry_price if p else None, "reason": d.reason, "codes": d.codes,
                    "loss_budget_usd": lim.loss_budget_usd, "min_liq_moves": lim.min_liq_moves, "horizon_h": lim.horizon_h}
            if d.action in ("HEDGE", "STOP"):
                view["proposal"] = self._proposal(sym, d)
            with self._lock:
                self._last[sym] = view
            self._maybe_log_and_act(view, cfg["mode"])
            out[sym] = view
        self.last_tick, self.last_error = now, None
        return out

    def _proposal(self, sym: str, d: Any) -> dict[str, Any]:
        side = "sell" if d.size > 0 else "buy"
        if d.action == "HEDGE":
            return {"kind": "hedge", "symbol": sym, "side": side, "size": int(d.reduce_size), "reduce_only": True,
                    "text": f"Reduce-only {side} {d.reduce_size} {sym} at market"}
        return {"kind": "stop", "symbol": sym, "side": side, "stop_price": d.stop_price, "reduce_only": True,
                "text": f"Protective stop at {d.stop_price:,.2f} on the whole {sym} position (reduce-only)"}

    def _maybe_log_and_act(self, view: dict[str, Any], mode: str) -> None:
        sym, act = view["symbol"], view["action"]
        prev = self._last_logged.get(sym)
        changed = prev is None or prev[0] != act
        due = act not in ("HOLD", "NONE") and (prev is None or time.time() - prev[1] > REPEAT_S)
        if not (changed or due):
            return
        self._last_logged[sym] = (act, time.time())
        payload = {k: view[k] for k in ("symbol", "action", "size", "mark", "var95_usd", "liq_price", "liq_moves",
                                        "reason", "loss_budget_usd")}
        payload["mode"] = mode
        if "proposal" in view:
            aid = "w_" + uuid.uuid4().hex[:12]
            payload["action_id"] = aid
            payload["proposal"] = view["proposal"]
            if mode == "prepare":
                with self._lock:
                    self._pending[aid] = {**view["proposal"], "created": time.time(), "size_seen": view["size"]}
                payload["status"] = "prepared"
            elif mode == "auto":
                try:
                    payload["result"] = self._execute(view["proposal"], view["size"], aid)
                    payload["status"] = "sent"
                except (DeltaError, InvariantViolation, ValueError) as e:
                    payload["status"] = "failed"
                    payload["error"] = getattr(e, "friendly", None) or str(e)
            else:
                payload["status"] = "alerted"
        self._event("watch." + act.lower(), payload)

    def _execute(self, prop: dict[str, Any], size_seen: int, aid: str) -> dict[str, Any]:
        svc = self.svc
        live = svc.live_position(prop["symbol"])
        if not live or (live > 0) != (size_seen > 0):
            raise ValueError("The position changed since Night Watch looked; nothing was sent.")
        if prop["kind"] == "hedge":
            size = min(int(prop["size"]), abs(live))
            order = ApprovedOrder("w" + aid, svc.s.default_account_id, prop["symbol"], prop["side"], size, 1, True,
                                  abs(live), "hedge")
            assert_sendable(order)
            res = svc.executor.execute(order)
            if res.get("status") == "error":
                raise ValueError(str(res.get("error")))
            o = res.get("order") or {}
            return {"kind": "hedge", "delta_order_id": o.get("id"), "state": o.get("state"), "size": size}
        br = svc.http.set_position_bracket(prop["symbol"], float(prop["stop_price"]), None)
        return {"kind": "stop", "stop_price": (br.get("stop_loss_order") or {}).get("stop_price"),
                "delta_order_id": (br.get("stop_loss_order") or {}).get("id")}

    def act(self, action_id: str) -> dict[str, Any]:
        """Trader confirms a prepared action (prepare mode)."""
        with self._lock:
            prop = self._pending.pop(action_id, None)
        if not prop:
            raise KeyError("This prepared action was already sent or has expired.")
        if time.time() - prop["created"] > 900:
            raise KeyError("This prepared action is older than 15 minutes; run a fresh check first.")
        res = self._execute(prop, prop["size_seen"], action_id)
        self._event("watch.sent", {"action_id": action_id, "symbol": prop["symbol"], "proposal": prop, "result": res})
        return res

    def _event(self, name: str, payload: dict[str, Any]) -> None:
        self.svc.store.save_event(name, payload)
        self.svc.sink.emit(name, {k: payload.get(k) for k in ("symbol", "action", "status")})

    # ------------------------------------------------------------------ views
    def status(self) -> dict[str, Any]:
        with self._lock:
            last = dict(self._last)
            pending = {k: v for k, v in self._pending.items() if time.time() - v["created"] <= 900}
        return {"config": self.config(), "running": bool(self._thread and self._thread.is_alive()),
                "last_tick": self.last_tick, "last_error": self.last_error, "symbols": last,
                "pending": pending, "events": self.svc.store.watch_events(limit=40)}

    def brief(self, hours: float = 12.0, lang: str = "en") -> dict[str, Any]:
        """Morning brief from the stored events (no model needed; numbers only)."""
        ev = self.svc.store.watch_events(limit=500, since=time.time() - hours * 3600)
        acts = [e for e in ev if e["event"] in ("watch.hedge", "watch.stop", "watch.sent")]
        alerts = [e for e in ev if e["event"] == "watch.alert"]
        sent = [e for e in ev if e["payload"].get("status") == "sent" or e["event"] == "watch.sent"]
        peak = max((e["payload"].get("var95_usd") or 0 for e in ev), default=0)
        syms = sorted({e["payload"].get("symbol") for e in ev if e["payload"].get("symbol")})
        en = (f"In the last {hours:g} hours Night Watch checked {', '.join(syms) or 'your account'}: "
              f"{len(alerts)} alert(s), {len(acts)} risk action(s), {len(sent)} sent to Delta. "
              f"Peak 95% risk seen: ${peak:,.2f}.") if ev else f"No Night Watch activity in the last {hours:g} hours."
        hinglish = (f"Pichhle {hours:g} ghante mein Night Watch ne {', '.join(syms) or 'aapka account'} dekha: "
                    f"{len(alerts)} alert, {len(acts)} risk action, {len(sent)} Delta ko bheje. "
                    f"Sabse zyada 95% risk: ${peak:,.2f}.") if ev else f"Pichhle {hours:g} ghante mein koi activity nahi."
        hi = (f"पिछले {hours:g} घंटों में Night Watch ने {', '.join(syms) or 'आपका खाता'} देखा: "
              f"{len(alerts)} चेतावनी, {len(acts)} जोखिम कार्रवाई, {len(sent)} Delta को भेजी गईं। "
              f"सबसे बड़ा 95% जोखिम: ${peak:,.2f}।") if ev else f"पिछले {hours:g} घंटों में कोई गतिविधि नहीं।"
        return {"hours": hours, "text": {"en": en, "hi": hi, "hinglish": hinglish}[lang if lang in ("en", "hi", "hinglish") else "en"],
                "counts": {"events": len(ev), "alerts": len(alerts), "actions": len(acts), "sent": len(sent)},
                "peak_var95_usd": round(peak, 2), "events": ev[:30], "source": "rule-based from stored events"}

    # ------------------------------------------------------------------ replay + study (real history)
    def nights(self, symbol: str) -> list[dict[str, Any]]:
        b = self.svc.registry.any_bundle(symbol)
        c = b.candles
        out = []
        from sentinel_core.market import find_scenarios
        for s in find_scenarios(c, b.regimes):
            start = pd.Timestamp(s["time"]) - pd.Timedelta(hours=24 if s["key"] == "flash_crash" else 12)
            out.append({"key": s["key"], "label": s["label"] + (f" ({s['move_24h_pct']}%)" if s.get("move_24h_pct") else ""),
                        "start": start.isoformat()})
        last = c.index[-1] - pd.Timedelta(hours=24)
        out.insert(0, {"key": "last_24h", "label": "Last 24 hours", "start": last.isoformat()})
        return out

    def replay(self, symbol: str, start: str, side: str, size: int, leverage: float, loss_budget_usd: float,
               min_liq_moves: float, hours: int) -> dict[str, Any]:
        svc = self.svc
        c = svc.registry.any_bundle(symbol).candles
        ts = pd.Timestamp(start)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        cv = svc.market.snapshot(symbol, time.time(), 1.0, c.index[-1].isoformat()).contract_value
        out = replay_night(c, ts, 1 if side == "long" else -1, size, leverage, cv,
                           WatchLimits(loss_budget_usd, min_liq_moves, 8.0), hours, svc.cfg)
        out["symbol"], out["contract_value"] = symbol, cv
        out["label"] = "Replay on real Delta hourly candles; decisions use only data up to each hour."
        return out

    def study(self, symbol: str) -> dict[str, Any]:
        hit = self._study.get(symbol)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        svc = self.svc
        c = svc.registry.any_bundle(symbol).candles
        cv = svc.market.snapshot(symbol, time.time(), 1.0, c.index[-1].isoformat()).contract_value
        res = liquidation_study(c, cv, cfg=svc.cfg)
        res.update(symbol=symbol, history_from=c.index[0].isoformat(), history_to=c.index[-1].isoformat())
        tot = {k: sum(r[k] for r in res["rows"]) for k in ("nights", "liquidated_without", "liquidated_with", "orders")}
        tot["margin_lost_without_usd"] = round(sum(r["margin_lost_without_usd"] for r in res["rows"]), 2)
        res["total"] = tot
        self._study[symbol] = (time.time(), res)
        return res
