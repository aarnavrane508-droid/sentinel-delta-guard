# Architecture

```
                 ┌──────────────── app/ (reference deployment, mode C: external guard) ──────────────────┐
 TradingView ──▶ │ POST /webhook/{token}   ─┐                                                            │
 Browser UI  ──▶ │ /api/v1/* (FastAPI, typed │──▶ services/sentinel.py ──▶ sentinel_core (pure) ◀── config │
                 │  Pydantic models)        ─┘        │   ▲                    decide()              │
                 │                                    │   │ ports (Protocols)  assess_position()     │
                 │                                    ▼   │                    build_contract()      │
                 │   adapters/: DeltaHTTP · DeltaMarketData · ContractRegistry · DeltaAccounts ·      │
                 │              DeltaOrderGateway · SQLiteStore · AnthropicExplainer · LogEventSink     │
                 └────────┬──────────────────────┬────────────────────────┬──────────────────────────┘
                          ▼                      ▼                        ▼
              api.india.delta.exchange   cdn-ind.testnet.deltaex.org   sentinel.db (SQLite)
              (public market data)       (signed orders, positions)    decisions · intents · plans
```

## Layers (dependencies point inward only)
| Layer | Path | Knows about | Never does |
|---|---|---|---|
| Routes | `app/api/` | services, schemas | business logic |
| Services | `app/services/` | core + adapters | maths, SQL, HTTP details |
| Core | `core/sentinel_core/` | itself (numpy/pandas) | I/O, clock, globals, framework imports |
| Adapters | `app/adapters/` | core types, external systems | decisions |

## Core design rules
- **Pure functions in, dataclasses out.** `decide(alert, market, track_record, account, config, mode, kill_switch)` has no I/O. Time arrives in `alert.received_time`, and history arrives already filtered to "closed before now" (`ContractBundle.track_record_as_of`). Each decision takes about 0.5 ms (`test_latency_budget` asserts < 20 ms; the budget is 100 ms).
- **Ports** (`sentinel_core/ports.py`): `Clock`, `MarketDataProvider`, `TradeHistoryStore`, `AccountProvider`, `OrderGateway`, `DecisionStore`, `Explainer`, `EventSink`. `sentinel_core/testing.py` has an in-memory implementation of each. `test_swap_adapters_same_decision` runs the unchanged engine through both the Delta and in-memory adapter sets.
- **Invariants live in two places.** `decide()` clamps sizes; `safety.py` (`approve_entry`, `approve_hedge`, `assert_sendable`) is the only way to build an `ApprovedOrder`, and every gateway re-asserts it before signing. Idempotency is a database primary key on the per-alert `intent_id`, claimed **before** the network call.
- **Fail closed.** `PreTradeGuard.evaluate()` runs under a timeout, and any exception, timeout, stale data (> 30 s), missing price or invalid input becomes a BLOCK with a reason code. The UI shows a banner.
- **Determinism and audit.** Every decision is stored with its full inputs (alert, market snapshot incl. regime and book, account, track-record summary, full config) and the config fingerprint (`version+sha256[:8]`), so it can be reproduced. The decision id is a hash of tenant, alert id and receive time.
- **Multi-tenant safe.** Every alert carries `account_id`; there is no module-level user state.
- **Separable optional modules.** `cohort.py` (value model), `radar.py` (Risk Radar), `replay.py`, the LLM explainer and the event sink can each be removed without touching `decide()`.

## Data flow for one alert
1. The webhook authenticates (constant-time token compare, optional HMAC with a 5-minute replay window, per-IP rate limit, 8 KB body cap) and validates the symbol whitelist, side, size, leverage and timestamp. A per-alert mode can only **tighten** the stored webhook mode.
2. The service builds an `OrderIntent`, and `PreTradeGuard` gathers a market snapshot (mark, L2 book, funding, product margin; regime from cached Delta candles), the track record as of now, the account, and recent alert ids.
3. `decide()` runs the 7 checks, combines the multipliers (regime, drift, funding) with the caps (risk budget, margin, slippage) and the hard blocks (duplicate, stale, data, kill switch), then applies the Trust Ladder.
4. The decision is stored and events are emitted (`decision.made`, `order.resized`, `order.blocked`).
5. If enabled, the order path approves the decision, claims the intent, sets leverage, places a market order with `client_order_id`, and records the result. On a network error it reconciles by `client_order_id` and never assumes success.

## Persistence
SQLite in WAL mode, with migrations in `adapters/sqlite_store.py` (`python scripts/migrate.py`). Tables: `decisions`, `order_intents` (PK = idempotency), `protections`, `contracts`, `events`, `settings` (kill switch, webhook mode). Plain SQL with JSON as TEXT; porting to Postgres means swapping the connection factory and the `?` placeholders.

## Observability
JSON logs with `request_id`, `decision_id`, path and latency; secrets are redacted and webhook tokens masked in paths. `/api/v1/metrics` reports counters (decisions by action, fail-closed count, exchange errors, webhook bad tokens) and p50/p95 latency. `/ready` reports warm-up state and circuit breakers. The UI shows data freshness.
