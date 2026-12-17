"""API + adapter tests against the fake Delta exchange (no network)."""
from __future__ import annotations

import hashlib
import hmac
import time

import pytest
from fastapi.testclient import TestClient

from app.adapters.delta_http import DeltaHTTP, sign
from app.main import create_app
from app.services.sentinel import SentinelService
from app.settings import TESTNET_URL, Settings

from .fake_delta import KEY, SECRET, FakeDelta

TOKEN = "t" * 32


def make_client(tmp_path, keys=True, fake=None, **kw):
    fake = fake or FakeDelta()
    s = Settings(delta_api_key=KEY if keys else "", delta_api_secret=SECRET if keys else "", webhook_token=TOKEN,
                 db_path=str(tmp_path / "t.db"), history_days=700, data_cache_dir=str(tmp_path / "cache"), **kw)
    http = DeltaHTTP(TESTNET_URL, s.delta_api_key, s.delta_api_secret, transport=fake.transport())
    svc = SentinelService(s, http=http)
    svc.warm()
    return TestClient(create_app(svc, warm=False)), fake, svc


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    return make_client(tmp_path_factory.mktemp("db"))


def test_signature_matches_documented_prehash():
    """Delta docs: signature = HMAC_SHA256(secret, method + timestamp + path + query_string + body), hex.
    The docs' own example output (ad767fea...) does not reproduce from its inputs; we pin the documented
    message format and the value HMAC-SHA256 produces for it (verified with openssl)."""
    secret = "7b6f39dcf660ec1c7c664f612c60410a2bd0c258416b498bf0311f94228f"
    got = sign(secret, "GET", "1542110948", "/v2/orders", "?product_id=1&state=open")
    assert got == "4e38dda3e6477092f360ba70399266d8145630b22bcc34c0ec7f804d5746877a"
    assert got == hmac.new(secret.encode(), b"GET1542110948/v2/orders?product_id=1&state=open", hashlib.sha256).hexdigest()


def test_health_and_status_hide_secrets(shared):
    c, _, _ = shared
    assert c.get("/health").json()["ok"]
    body = c.get("/api/v1/status").text
    assert SECRET not in body and KEY not in body and TOKEN not in body
    assert c.get("/api/v1/status").headers["x-content-type-options"] == "nosniff"


def test_check_validates_input(shared):
    c, _, _ = shared
    r = c.post("/api/v1/check", json={"symbol": "DOGEUSD"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INPUT_INVALID"
    assert c.post("/api/v1/check", json={"size": 0}).status_code == 422
    assert c.post("/api/v1/check", json={"evil": 1}).status_code == 422


def test_different_inputs_different_decisions(shared):
    c, _, _ = shared
    a = c.post("/api/v1/check", json={"size": 1, "leverage": 2, "equity_usd": 100000, "risk_pct": 5}).json()
    b = c.post("/api/v1/check", json={"size": 450, "leverage": 150, "equity_usd": 100}).json()
    st = lambda d, cid: next(c["status"] for c in d["checks"] if c["id"] == cid)  # noqa: E731
    assert st(a, "risk") == "pass" and st(b, "risk") == "warn"
    assert st(a, "liq") == "pass" and st(b, "liq") == "warn"
    assert b["approved"]["size"] <= 450
    cap = c.post("/api/v1/check", json={"size": 5000}).json()
    assert cap["action"] == "BLOCK" and "INPUT_INVALID" in cap["reason_codes"]
    # resize-only keeps a minimum order, so the headline differs too
    ra = c.post("/api/v1/check", json={"size": 1, "leverage": 2, "equity_usd": 100000, "mode": "resize_only"}).json()
    rb = c.post("/api/v1/check", json={"size": 450, "leverage": 150, "equity_usd": 100, "mode": "resize_only"}).json()
    assert (ra["approved"]["size"], ra["approved"]["leverage"]) != (rb["approved"]["size"], rb["approved"]["leverage"])


def test_execute_sends_signed_order_and_is_idempotent(tmp_path):
    c, fake, _ = make_client(tmp_path)
    d = c.post("/api/v1/check", json={"size": 2, "leverage": 2, "mode": "observe", "alert_id": "x1"}).json()
    assert d["action"] == "ALLOW"
    r1 = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]})
    assert r1.status_code == 200, r1.text
    assert r1.json()["order"]["order"]["state"] == "closed"
    r2 = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]})
    assert r2.json()["idempotent"] is True
    assert len(fake.orders) == 1 and fake.orders[0]["size"] <= 2 and fake.orders[0]["reduce_only"] is False


def test_block_is_never_sent(tmp_path):
    c, fake, _ = make_client(tmp_path)
    c.post("/api/v1/controls", json={"kill_switch": True})
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2}).json()
    assert d["action"] == "BLOCK" and "KILL_SWITCH_ACTIVE" in d["reason_codes"]
    r = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]})
    assert r.status_code == 409 and fake.orders == []


def test_hedge_is_reduce_only_end_to_end(tmp_path):
    c, fake, _ = make_client(tmp_path)
    fake.position["BTCUSD"] = 400
    p = c.post("/api/v1/protect", json={"size": 400, "risk_budget_usd": 20, "use_live_position": True}).json()
    assert p["action"] == "HEDGE" and p["hedge"]["reduce_only"] is True
    r = c.post("/api/v1/hedge", json={"plan_id": p["plan_id"]})
    assert r.status_code == 200, r.text
    assert fake.orders[-1]["reduce_only"] is True and fake.orders[-1]["side"] == "sell"
    assert 0 <= fake.position["BTCUSD"] < 400


def test_ip_whitelist_error_is_explained(tmp_path):
    c, fake, _ = make_client(tmp_path, fake=FakeDelta(reject_code="ip_not_whitelisted_for_api_key"))
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2, "mode": "observe"}).json()
    r = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]})
    assert r.status_code == 502 and "whitelist" in r.json()["error"]["message"].lower()


def test_no_key_gives_clear_error(tmp_path):
    c, _, _ = make_client(tmp_path, keys=False)
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2, "mode": "observe"}).json()
    r = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]})
    assert r.json()["error"]["code"] == "NO_API_KEY"


def test_fail_closed_when_live_data_down(tmp_path):
    c, fake, _ = make_client(tmp_path)
    fake.fail_market = True
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2, "mode": "observe"}).json()
    assert d["action"] == "BLOCK" and d["fail_closed"] and "DATA_UNAVAILABLE" in d["reason_codes"]


def test_webhook_auth_and_idempotency(tmp_path):
    c, _, _ = make_client(tmp_path)
    alert = {"symbol": "BTCUSD.P", "side": "buy", "qty": "1", "trigger_time": "2026-12-17T10:00:00Z", "strategy": "ema_21_55"}
    assert c.post("/webhook/wrong", json=alert).status_code == 403
    # stale trigger_time -> BLOCK, still logged
    r = c.post(f"/webhook/{TOKEN}", json=alert)
    assert r.status_code == 200 and r.json()["action"] == "BLOCK"
    fresh = dict(alert, trigger_time=str(int(time.time())), alert_id="tv-1", mode="observe")
    r1 = c.post(f"/webhook/{TOKEN}", json=fresh).json()
    r2 = c.post(f"/webhook/{TOKEN}", json=fresh).json()
    assert "ALERT_DUPLICATE" in r2["reason_codes"] and r2["action"] == "BLOCK"
    assert r1["decision_id"] != r2["decision_id"]
    assert c.post(f"/webhook/{TOKEN}", content=b"x" * 9000, headers={"content-type": "application/json"}).status_code == 413
    bad = c.post(f"/webhook/{TOKEN}", json={"symbol": "BTCUSD", "side": "buy", "qty": "1", "strategy": "nope"})
    assert bad.status_code == 400


def test_webhook_mode_can_only_tighten(tmp_path):
    c, _, _ = make_client(tmp_path)
    c.post("/api/v1/controls", json={"webhook_mode": "full"})
    r = c.post(f"/webhook/{TOKEN}", json={"symbol": "BTCUSD", "side": "buy", "qty": "1", "strategy": "ema_21_55",
                                          "trigger_time": str(int(time.time())), "mode": "observe"}).json()
    assert r["mode"] == "full"


def test_webhook_hmac(tmp_path):
    c, _, _ = make_client(tmp_path, webhook_hmac_secret="hs")
    body = b'{"symbol":"BTCUSD","side":"buy","qty":"1","strategy":"ema_21_55"}'
    assert c.post(f"/webhook/{TOKEN}", content=body).status_code == 401
    ts = str(int(time.time()))
    sig = hmac.new(b"hs", ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    ok = c.post(f"/webhook/{TOKEN}", content=body, headers={"x-sentinel-signature": sig, "x-sentinel-timestamp": ts})
    assert ok.status_code == 200
    old = str(int(time.time()) - 3600)
    sig_old = hmac.new(b"hs", old.encode() + b"." + body, hashlib.sha256).hexdigest()
    assert c.post(f"/webhook/{TOKEN}", content=body,
                  headers={"x-sentinel-signature": sig_old, "x-sentinel-timestamp": old}).status_code == 401


def test_value_replay_radar_explain_log(shared):
    c, _, _ = shared
    v = c.post("/api/v1/value", json={"n_users": 200}).json()
    assert 0 <= v["base"]["with"]["survival_90d_pct"] <= 100
    v2 = c.post("/api/v1/value", json={"n_users": 200, "churn_loss_pct": 20}).json()
    assert v2["base"]["without"]["survival_90d_pct"] != v["base"]["without"]["survival_90d_pct"]
    r = c.post("/api/v1/replay", json={}).json()
    assert r["evaluated"] > 0
    rad = c.get("/api/v1/radar?seed=3").json()
    assert rad["simulated"] and sum(rad["actions"].values()) == rad["n_orders"]
    d = c.post("/api/v1/check", json={"size": 3}).json()
    e = c.post("/api/v1/explain", json={"decision_id": d["decision_id"], "lang": "hi"}).json()
    assert e["source"] == "rule-based" and e["text"]
    assert any(x["kind"] == "decision" for x in c.get("/api/v1/log").json())
    stored = c.get(f"/api/v1/decisions/{d['decision_id']}").json()
    assert stored["inputs"]["config"]["version"] and stored["config_version"]


def test_swap_adapters_same_decision(tmp_path):
    """Swap test: the unchanged engine gives the same decision through Delta adapters and in-memory fakes."""
    from sentinel_core import GuardMode, decide
    from sentinel_core.testing import BundleHistory, BundleMarket, StaticAccounts
    from sentinel_core.types import Alert
    _, _, svc = make_client(tmp_path)
    b = svc.registry.bundle("BTCUSD", "ema_21_55")
    ts = b.candles.index[-200].isoformat()
    now = time.time()
    alert = Alert("swap", "acct", "BTCUSD", "buy", 5, 10, "ema_21_55", now, now)
    acct = StaticAccounts(5000, 2).account_state("acct")
    as_of = b.candles.index[-200].timestamp()
    d1 = decide(alert, svc.market.snapshot("BTCUSD", now, 1.0, ts), svc.registry.track_record("BTCUSD", "ema_21_55", as_of),
                acct, svc.cfg, GuardMode.FULL)
    mem_m = BundleMarket({"BTCUSD": b}, {"BTCUSD": 0.001})
    mem_h = BundleHistory({("BTCUSD", "ema_21_55"): b})
    d2 = decide(alert, mem_m.snapshot("BTCUSD", now, 1.0, ts), mem_h.track_record("BTCUSD", "ema_21_55", as_of),
                acct, svc.cfg, GuardMode.FULL)
    assert (d1.action, d1.approved.size, d1.reason_codes) == (d2.action, d2.approved.size, d2.reason_codes)


def test_bench_and_calibration(shared):
    c, _, _ = shared
    b = c.get("/api/v1/bench").json()
    assert len(b["rows"]) == 8 and {r["status"] for r in b["rows"]} <= {"ACTIVE", "HALF", "PAUSED"}
    k = c.post("/api/v1/contract", json={}).json()
    assert "spearman" in k["calibration"] and k["calibration"]["n"] > 0


def test_flip_sends_reduce_then_open(tmp_path):
    c, fake, _ = make_client(tmp_path)
    fake.position["BTCUSD"] = 2
    d = c.post("/api/v1/check", json={"side": "sell", "size": 3, "leverage": 2, "mode": "observe"}).json()
    assert d["existing_position"] == 2 and d["reduce_size"] == 2
    r = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]}).json()
    kinds = [(leg["kind"], leg["order"]["reduce_only"], leg["order"]["size"]) for leg in r["legs"]]
    assert kinds == [("reduce", True, 2), ("entry", False, 1)]
    assert fake.position["BTCUSD"] == -1


def test_limit_bracket_cancel_close_history(tmp_path):
    c, fake, _ = make_client(tmp_path)
    mark = float(fake.frames["BTCUSD"]["close"].iloc[-1])
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2, "mode": "observe", "order_type": "limit_order",
                                      "limit_price": round(mark * 0.98, 1), "stop_loss": round(mark * 0.95, 1),
                                      "take_profit": round(mark * 1.05, 1)}).json()
    r = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]}).json()
    o = r["legs"][0]["order"]
    assert o["state"] == "open" and float(o["limit_price"]) % 0.5 == 0 and o["bracket_stop_loss_price"]
    assert [x["id"] for x in c.get("/api/v1/orders/open").json()] == [o["id"]]
    assert c.post("/api/v1/orders/cancel", json={"symbol": "BTCUSD", "order_id": o["id"]}).json()["cancelled"]["state"] == "cancelled"
    assert c.get("/api/v1/orders/open").json() == []
    fake.position["BTCUSD"] = -4
    cl = c.post("/api/v1/position/close", json={"symbol": "BTCUSD"}).json()
    assert cl["closed"] == -4 and fake.orders[-1]["reduce_only"] is True and fake.orders[-1]["side"] == "buy"
    assert fake.position["BTCUSD"] == 0
    t = c.get("/api/v1/trades").json()
    assert t["orders"] and t["fills"] and t["portal"].startswith("https://demo.delta.exchange")


def test_bracket_with_existing_position_goes_to_position(tmp_path):
    c, fake, _ = make_client(tmp_path)
    fake.position["BTCUSD"] = 1
    mark = float(fake.frames["BTCUSD"]["close"].iloc[-1])
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2, "mode": "observe",
                                      "stop_loss": round(mark * 0.95, 1), "take_profit": round(mark * 1.05, 1)}).json()
    r = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]})
    assert r.status_code == 200, r.text
    legs = r.json()["legs"]
    assert legs[0]["kind"] == "entry" and legs[-1]["kind"] == "position_bracket" and legs[-1]["status"] == "placed"
    assert "BTCUSD" in fake.brackets and r.json()["client_order_id"]


def test_simulated_tradingview_alert_executes_through_webhook_handler(tmp_path):
    c, fake, _ = make_client(tmp_path)
    c.post("/api/v1/controls", json={"webhook_mode": "observe"})      # operator sets the Trust Ladder stage
    r = c.post("/api/v1/webhook/simulate", json={"symbol": "BTCUSD.P", "side": "buy", "qty": 1, "leverage": 2,
                                                  "mode": "observe", "execute": True}).json()
    assert r["action"] == "ALLOW" and r["execution"]["legs"][0]["order"]["state"] == "closed"
    assert len(fake.orders) == 1


def test_override_flow_and_journal(tmp_path):
    c, fake, _ = make_client(tmp_path)
    d = c.post("/api/v1/check", json={"size": 400, "leverage": 100, "equity_usd": 500}).json()
    ex = d["explanation"]
    assert d["action"] in ("BLOCK", "RESIZE") and ex["can_override"] and ex["failed"] and ex["fixes"]
    bad = c.post("/api/v1/override", json={"decision_id": d["decision_id"], "acknowledgement": "yes"})
    assert bad.status_code == 409 and fake.orders == []
    ok = c.post("/api/v1/override", json={"decision_id": d["decision_id"], "acknowledgement": "OVERRIDE", "reason": "test"})
    assert ok.status_code == 200, ok.text
    assert sum(o["size"] for o in fake.orders) == 400                           # original size, never more
    again = c.post("/api/v1/override", json={"decision_id": d["decision_id"], "acknowledgement": "OVERRIDE"}).json()
    assert again.get("idempotent") is True and len(fake.orders) == 1             # one alert -> one order
    j = c.get("/api/v1/journal").json()
    e = next(x for x in j["entries"] if x["decision_id"] == d["decision_id"])
    assert e["status"] == "overridden" and e["legs"] and e["override"]["risks"]
    assert j["summary"]["overridden"] == 1


def test_override_refused_for_safety_blocks_and_bots(tmp_path):
    c, fake, _ = make_client(tmp_path)
    c.post("/api/v1/controls", json={"kill_switch": True})
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2}).json()
    r = c.post("/api/v1/override", json={"decision_id": d["decision_id"], "acknowledgement": "OVERRIDE"})
    assert r.status_code == 409 and fake.orders == []
    c.post("/api/v1/controls", json={"kill_switch": False})
    w = c.post(f"/webhook/{TOKEN}", json={"symbol": "BTCUSD", "side": "buy", "qty": "400", "leverage": "100",
                                          "strategy": "ema_21_55", "trigger_time": str(int(time.time()))}).json()
    r2 = c.post("/api/v1/override", json={"decision_id": w["decision_id"], "acknowledgement": "OVERRIDE"})
    assert r2.status_code == 403 and r2.json()["error"]["code"] == "OVERRIDE_NOT_ALLOWED"


def test_override_rate_limit(tmp_path):
    c, fake, svc = make_client(tmp_path)
    svc.OVERRIDE_LIMIT_PER_HOUR = 2
    codes = []
    for _ in range(3):
        d = c.post("/api/v1/check", json={"size": 300, "leverage": 100, "equity_usd": 300}).json()
        codes.append(c.post("/api/v1/override", json={"decision_id": d["decision_id"], "acknowledgement": "OVERRIDE"}).status_code)
    assert codes == [200, 200, 429]


def test_all_perpetual_tickers(shared):
    c, _, _ = shared
    t = c.get("/api/v1/tickers").json()
    assert t["count"] == 2 and [x["symbol"] for x in t["tickers"]] == ["ETHUSD", "BTCUSD"]    # perps only, by volume
    assert all(x["price"] > 0 for x in t["tickers"])


def test_quote_and_beta_scanner(shared):
    c, _, _ = shared
    q = c.get("/api/v1/quote/BTCUSD").json()
    assert q["mark_price"] > 0 and q["high_24h"] > q["low_24h"] and q["forming"] is not None
    assert q["forming"]["time"] % 3600 == 0 and q["forming"]["low"] <= q["forming"]["close"] <= q["forming"]["high"]
    s = c.get("/api/v1/beta/scanner").json()
    assert s["count"] == 2 and all(r["safe_leverage"] >= 1 for r in s["rows"]) and s["method"]["volatility"]
    assert c.get("/api/v1/quote/DOGEUSD").status_code == 422


def test_night_watch_prepare_then_act_is_reduce_only(tmp_path):
    c, fake, svc = make_client(tmp_path)
    fake.position["BTCUSD"] = 400
    c.post("/api/v1/watch/config", json={"mode": "prepare", "loss_budget_usd": 5})
    t = c.post("/api/v1/watch/tick").json()
    assert t["BTCUSD"]["action"] in ("HEDGE", "STOP") and t["ETHUSD"]["action"] == "NONE"
    st = c.get("/api/v1/watch").json()
    assert st["pending"] and st["events"] and fake.orders == []            # prepare mode sends nothing by itself
    aid = next(iter(st["pending"]))
    r = c.post("/api/v1/watch/act", json={"action_id": aid})
    assert r.status_code == 200, r.text
    assert c.post("/api/v1/watch/act", json={"action_id": aid}).status_code == 404   # one click, one action
    if fake.orders:
        assert all(o["reduce_only"] for o in fake.orders) and 0 <= fake.position["BTCUSD"] < 400
    else:
        assert "BTCUSD" in fake.brackets


def test_night_watch_auto_and_brief(tmp_path):
    c, fake, svc = make_client(tmp_path)
    fake.position["BTCUSD"] = -400
    c.post("/api/v1/watch/config", json={"mode": "auto", "loss_budget_usd": 5, "min_liq_moves": 0.5})
    c.post("/api/v1/watch/tick")
    assert fake.orders and all(o["reduce_only"] and o["side"] == "buy" for o in fake.orders)
    assert -400 < fake.position["BTCUSD"] <= 0
    b = c.get("/api/v1/watch/brief?hours=1&lang=hinglish").json()
    assert b["counts"]["actions"] >= 1 and "Night Watch" in b["text"]
    assert c.post("/api/v1/watch/config", json={"mode": "yolo"}).status_code == 422


def test_night_watch_replay_and_study(shared):
    c, _, _ = shared
    nights = c.get("/api/v1/watch/nights/BTCUSD").json()
    assert nights and nights[0]["key"] == "last_24h"
    r = c.post("/api/v1/watch/replay", json={"start": nights[-1]["start"], "size": 100, "leverage": 20, "loss_budget_usd": 50}).json()
    assert r["prices"] and r["timeline"] and "without" in r and "saved_usd" in r
    r2 = c.post("/api/v1/watch/replay", json={"start": nights[-1]["start"], "size": 100, "leverage": 2, "loss_budget_usd": 5000}).json()
    assert (r["with"], r["without"]) != (r2["with"], r2["without"])
    s = c.get("/api/v1/watch/study/BTCUSD").json()
    assert s["rows"] and s["total"]["nights"] > 0


def test_journal_keeps_real_trades_after_many_previews(tmp_path):
    """Regression: ticket previews (unsent web checks) must never push sent trades out of the journal."""
    c, fake, _ = make_client(tmp_path)
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2, "mode": "observe"}).json()
    assert c.post("/api/v1/execute", json={"decision_id": d["decision_id"]}).status_code == 200
    for _ in range(40):
        c.post("/api/v1/check", json={"size": 1, "leverage": 2})
    j = c.get("/api/v1/journal").json()
    sent = [e for e in j["entries"] if e["status"] == "sent"]
    assert len(sent) == 1 and sent[0]["legs"][0]["delta_order_id"] == fake.orders[0]["id"]
    assert all(e["status"] != "not sent" or e["source"] != "web" for e in j["entries"])


def test_everything_but_the_account_works_on_a_non_whitelisted_network(tmp_path):
    """On a new Wi-Fi Delta rejects the key (IP not whitelisted). Market data needs no key, so the whole app must keep
    working; account features must degrade cleanly and tell the user which IP to whitelist."""
    c, fake, _ = make_client(tmp_path, fake=FakeDelta(reject_code="ip_not_whitelisted_for_api_key"))
    acc = c.get("/api/v1/status").json()["account_access"]
    assert acc["ok"] is False and acc["client_ip"] == "203.0.113.7" and "whitelist" in acc["message"]
    for path in ("/api/v1/market/BTCUSD", "/api/v1/quote/BTCUSD", "/api/v1/tickers", "/api/v1/beta/scanner", "/api/v1/bench",
                 "/api/v1/watch/nights/BTCUSD", "/api/v1/journal", "/api/v1/orders/open", "/api/v1/trades", "/api/v1/account"):
        assert c.get(path).status_code == 200, path
    assert c.get("/api/v1/account").json()["client_ip"] == "203.0.113.7"
    assert c.post("/api/v1/contract", json={}).status_code == 200
    d = c.post("/api/v1/check", json={"size": 1, "leverage": 2}).json()
    assert d["action"] in ("ALLOW", "RESIZE", "BLOCK") and not d["fail_closed"]          # decisions still run on live data
    assert c.post("/api/v1/value", json={"n_users": 100}).status_code == 200
    r = c.post("/api/v1/execute", json={"decision_id": d["decision_id"]})
    assert r.status_code in (409, 502) and fake.orders == []                              # orders clearly refused, nothing sent
    w = c.post("/api/v1/watch/tick")
    assert w.status_code == 400 and "203.0.113.7" in w.json()["error"]["message"]
