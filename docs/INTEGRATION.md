# Integrating Sentinel into Delta Exchange

We do not know Delta's internal stack. Everything below is designed to need **no new infrastructure** and to use only data Delta already exposes publicly. Items marked **(to be confirmed by Delta)** are assumptions.

## Where the hook sits
```
TradingView alert ─▶ Delta webhook receiver ─▶ Trading Bot service ─▶ ★ PreTradeGuard.evaluate(intent) ─▶ order engine
                                                                       │ ALLOW: send as is
                                                                       │ RESIZE: send approved size/leverage
                                                                       │ BLOCK: do not send, store receipt
                                                                       └ timeout/error: BLOCK (fail closed)
Open positions (scheduled, e.g. every 15 min) ─▶ assess_position() ─▶ HEDGE proposal (reduce-only) ─▶ user confirms / auto
```

**Pre-trade hook contract.** `PreTradeGuard.evaluate(OrderIntent) -> GuardVerdict` (`core/sentinel_core/guard.py`). It has a hard timeout (default 5 s; the engine itself takes ~0.5 ms, so the timeout covers the data fetch), **fails closed**, always returns a verdict and never raises. `verdict.may_send` is the only flag the order engine needs; `verdict.decision` holds the receipt and reason codes for the user.

## Port → Delta service mapping (to be confirmed by Delta)
| Sentinel port | Our implementation | Likely Delta replacement |
|---|---|---|
| `MarketDataProvider` | `DeltaMarketData` (public REST: ticker, L2 book, products, 1h candles) | internal market-data cache / mark-price service |
| `TradeHistoryStore` | `ContractRegistry` (backtest on Delta candles) | Algo Builder backtest store + live fills per strategy id |
| `AccountProvider` | `DeltaAccounts` (wallet, positions) | account / margin service |
| `OrderGateway` | `DeltaOrderGateway` (signed REST) | internal order-entry API |
| `DecisionStore` | `SQLiteStore` | any SQL database (schema in `sqlite_store.py`) |
| `Explainer` | `AnthropicExplainer` / `RuleBasedExplainer` | optional; Delta's API Copilot LLM could narrate |
| `EventSink` | `LogEventSink` | Kafka / analytics bus |
| `Clock` | wall clock | system clock |

## Three integration options
| Option | How | Pros | Cons | Effort (engineer-days, estimate) |
|---|---|---|---|---|
| **A. Library** | `pip install sentinel-core`; call `PreTradeGuard` inside the Trading Bot service | lowest latency; no new service | needs a Python runtime in that service, or a port using the golden vectors | 8–12 |
| **B. Sidecar** | run `app/` statelessly; the bot calls `POST /api/v1/check`, then `POST /api/v1/execute` or its own order path | language-agnostic; independent deploys and rollbacks | one network hop (~ms), plus another service to run | 6–10 |
| **C. External guard** (what we run) | TradingView → Sentinel webhook → Delta API | zero change inside Delta; can ship as an opt-in "guarded webhook URL" | users must change their alert URL; uses public APIs and rate limits | 3–5 (hardening and hosting) |

Each estimate covers adapter wiring, load testing, and the Observe-mode rollout. It excludes product and UX work in Delta's apps.

## Contracts for any re-implementation
- `contracts/openapi.json`: the HTTP API.
- `contracts/schemas/*.schema.json`: Alert, Decision, CheckResult, StrategyContract, ProtectionPlan.
- `contracts/golden/*.json`: nine input → expected-verdict vectors covering every path (allow, block on edge, drift alarm, duplicate, stale, observe, resize-only floor, risk/leverage resize, slippage resize). A Go or Java port is correct when it reproduces all nine (`core/tests/test_golden.py` shows how). CI regenerates them and fails if they drift (`scripts/gen_contracts.py --check`).
- Reason codes (`sentinel_core/reasons.py`) are stable: we add new codes and never rename old ones.

## Trading endpoints (reference implementation)
| Endpoint | What it does | Delta call(s) |
|---|---|---|
| `POST /api/v1/check` | guarded decision for market/limit orders with optional `stop_loss` / `take_profit`; uses the live signed position | tickers, l2orderbook, products, positions/margined |
| `POST /api/v1/execute` | sends the approved legs: reduce-only close leg, then guarded entry; bracket on the order, or on the position if one exists | `POST /v2/products/{id}/orders/leverage`, `POST /v2/orders`, `POST /v2/orders/bracket` |
| `POST /api/v1/position/close` | flattens one instrument, reduce-only market | `POST /v2/orders` (`reduce_only: true`) |
| `POST /api/v1/position/bracket` | SL/TP on an existing position | `POST /v2/orders/bracket` |
| `GET /api/v1/orders/open`, `POST /api/v1/orders/cancel` | open orders, cancel one | `GET /v2/orders`, `DELETE /v2/orders` |
| `GET /api/v1/trades` | order history + fills (same ids as the Delta portal) | `GET /v2/orders/history`, `GET /v2/fills` |
| `POST /api/v1/webhook/simulate` | runs the exact TradingView webhook handler from the UI | as `/execute` |

Verified live on testnet: positions use **negative sizes for shorts**; limit and bracket prices must sit on the product tick (testnet BTCUSD 0.5, ETHUSD 0.05), so Sentinel rounds them; Delta rejects a bracket on a new order while a position exists (`bracket_order_position_exists`), so Sentinel attaches it to the position instead; closing a position cancels its bracket orders.

## Data used (all already public on Delta)
Candles `/v2/history/candles`, tickers `/v2/tickers/{s}` (mark_price, funding_rate, timestamp), L2 book `/v2/l2orderbook/{s}`, products `/v2/products/{s}` (contract_value, maintenance_margin), wallet `/v2/wallet/balances`, positions `/v2/positions/margined`, orders `/v2/orders`, leverage `/v2/products/{id}/orders/leverage`. Full field list: `docs/RESEARCH.md`.

## Latency and failure behaviour
- Engine: ~0.5 ms per decision from in-memory data (benchmark test).
- End to end in our external deployment: ~20–60 ms (ticker and book are cached for 1–2 s; candles and contracts are rebuilt only when a new hourly bar closes).
- Market data down, stale (> 30 s), or malformed → BLOCK `DATA_UNAVAILABLE` / `DATA_STALE`.
- Guard timeout → BLOCK `GUARD_TIMEOUT`.
- Kill switch → BLOCK `KILL_SWITCH_ACTIVE` for new orders; reduce-only hedges still allowed.
- Exchange error on send → recorded; reconcile by `client_order_id`; never assumed filled; never auto-retried.

## Rollout: the Trust Ladder
1. **Observe** (per webhook): Sentinel computes and logs its verdict, and the original order goes through. Delta measures, risk-free, what it *would* have done.
2. **Resize-only**: Sentinel may shrink orders and cut leverage; a would-be BLOCK keeps 25% of size (configurable). Hard safety blocks still apply.
3. **Full guard**: ALLOW / RESIZE / BLOCK enforced.
A per-alert `mode` field can only make the guard stricter than the stored per-webhook flag. The global kill switch overrides everything.

## Security notes
- Webhook: secret path token compared in constant time; optional `X-Sentinel-Signature` HMAC over `timestamp + "." + body` with a ±5-minute replay window; per-IP rate limit; 8 KB cap; strict JSON validation; a symbol whitelist.
- Secrets come only from the environment (or a gitignored `.env`). They are never logged (redaction filter), never returned by any endpoint, and never sent to the browser. Rotation: create a new key on Delta, update the environment, restart, then delete the old key. For the webhook token, set a new `WEBHOOK_TOKEN`, restart, and update the TradingView alert URLs.
- `APP_ENV=prod` refuses to start without a strong `WEBHOOK_TOKEN`. `DELTA_ENV=production` refuses to start without `ALLOW_PRODUCTION_ORDERS=1`.
- Responses carry CSP, X-Frame-Options DENY, nosniff and no-referrer. CORS is off unless `CORS_ORIGINS` is set. Errors never include stack traces.

## Assumptions Delta must confirm
1. Whether the Trading Bot can pass a strategy identifier per alert (`strategy_id` exists in the documented message; mapping it to a backtest is our assumption).
2. Whether Algo Builder backtests and live fills per strategy can be exposed internally as a `TradeHistoryStore`.
3. Acceptable pre-trade latency budget and timeout in the order path.
4. Whether testnet keys need Indian-IP whitelisting (production keys do).
5. Fee schedule per user tier, for the value model (we use the 0.05% taker rate).
6. Real churn and lifetime data, to replace the simulated pain thresholds.
