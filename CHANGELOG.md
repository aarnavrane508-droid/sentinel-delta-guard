# Changelog

## 1.7.0 (2026-12-17): Night Watch
- **Night Watch** (`sentinel_core/watch.py`, `app/services/nightwatch.py`, view `#/watch`): a guard for positions that are already open.
  - Every 30 s it reads the real signed Delta positions, the live mark and EWMA volatility, and computes 95% loss risk over the horizon and liquidation distance in ordinary moves. It then decides HOLD / ALERT / HEDGE (reduce-only cut back inside the loss budget) / STOP (protective stop half-way to liquidation).
  - Modes: alert, prepare (one-click send) or auto. Every action is reduce-only.
  - A morning brief in EN/HI/Hinglish is built from stored events.
- **Replay a real night:** hour-by-hour replay on real Delta candles, past-only, with and without Night Watch. Inputs: night, side, size, leverage, loss limit, buffer. The candle chart marks the cuts, stop and liquidation.
- **For Delta:** a liquidation study over every night of history. BTCUSD 2024-05 → 2026-12: 20× liquidations 50 → 6, 10× 6 → 2, $24.4k of margin that would have been wiped out.
- API: `GET /watch`, `POST /watch/config`, `POST /watch/tick`, `POST /watch/act`, `GET /watch/brief`, `GET /watch/nights/{symbol}`, `POST /watch/replay`, `GET /watch/study/{symbol}`.
- Verified live on testnet: a 68-contract BTC long showed 95% risk of $99.23 against a $50 limit, and Night Watch prepared a reduce-only sell of 34. Nothing is sent in prepare mode until confirmed.

## 1.6.0 (2026-12-17)
- **Landing page** (`#/`, the default view): a full-bleed live price mosaic of Delta's most traded perpetuals (each tile tinted by its real 24h move, pulsing on change), a self-drawing Sentinel shield, a headline, and real counters (perpetuals watched, today's median safe leverage, decisions on record, guard round-trip p50). **Get started** opens Markets.
- **Blocky tiled layout:** sharp-edged blocks that share 1 px seams (sections, desk, receipt and checks, contract, KPIs, stats, heat map); controls use 2 px corners.
- The live price block and candlestick chart now also head the **Trade** view.

## 1.5.0 (2026-12-17)
- **Views:** the top bar switches between Markets · Trade · Guard · Contract · Protect · Value · Activity · Beta (hash routing; deep links such as `#s3` open the right view).
- **Live market:** candlesticks by default with a Candles / Line / Bars switch. The browser streams Delta's public WebSocket (`all_trades`, about 1–2 updates a second, verified), so the last-traded price and the forming hourly candle update on every real trade. Falls back to `GET /api/v1/quote/{symbol}` every second.
- **Market overview:** real 24h high/low, volume, open interest and last trade, plus top gainers and losers among liquid perps.
- **Beta mode, Live Risk Scanner** (`GET /api/v1/beta/scanner`, `sentinel_core/scanner.py`): every Delta perpetual, with Parkinson volatility from the 24h range, safe leverage (the guard's 3-σ liquidation rule), annualised funding, live spread and tier. Searchable, filterable and sortable.
- Wider fluid layout (up to 1680 px, gutters scale with the viewport).

## 1.4.0 (2026-12-17)
- **UI v4 redesign:** a single new stylesheet (it replaces three stacked layers), top navigation instead of the sidebar, an Apple-style hero, balanced grids, progressive disclosure, dark-first.
- **Live ticker** of all 250 Delta India perpetuals (`GET /api/v1/tickers`), refreshed every 5 s.
- **Motion from real data:** price tween and flash every 5 s, KPI count-up, section reveal, chart draw-in; respects reduced motion.

## 1.3.0 (2026-12-17)
- **Structured explanation** on every decision (`explanation` in `/check`): verdict, headline, failed checks with value / limit / effect, fixes ("To get ALLOW"), passed checks, override eligibility. Deterministic, no LLM.
- **Override with security notice** (`POST /api/v1/override`): typed `OVERRIDE` acknowledgement, logged (new `overrides` table, migration 2), max 5 per hour, sends the original size (never more, still one order per alert), never for safety blocks, never from bots. Verified live (order 2182421568).
- **Trade journal** (`GET /api/v1/journal`) on our platform: sent, overridden and blocked bot alerts with Delta ids, fills, mark-to-market P&L, paper P&L for blocked alerts, override P&L. Position P&L column. All links to the Delta website removed.
- Fix: a stale block in `execute()` would have dropped position brackets after the refactor (caught by lint).

## 1.2.0 (2026-12-17)
- **Trade desk** (first section): Buy/Sell ticket (market/limit, SL/TP chips, live notional), live Sentinel preview, positions with Close / Protect, open orders with Cancel, recent Delta fills, Delta portal link; USP strip.
- **Position-aware engine**: an opposite-side order closes first (reduce-only, always allowed, also under the kill switch); same-side exposure counts against the risk budget; stop-loss defines the risk distance; fat-finger limit and wrong-side bracket blocks (`POSITION_REDUCE`, `POSITION_STACKING`, `PRICE_FAT_FINGER`, `BRACKET_INVALID`).
- **Delta trading**: limit/GTC orders, bracket SL/TP (tick-rounded), position brackets, cancel, close, open orders, history and fills. Verified live on testnet.
- **Bot path**: "Fire as TradingView alert" runs the real webhook handler; the Trust Ladder control sets the webhook's stored stage.
- Fix: a successful position bracket made `/execute` return a misleading 500; the generic 500 text no longer claims nothing was sent.

## 1.1.0 (2026-12-17)
- Self-calibration: `edge_calibration()` compares walk-forward predicted edge with realised returns (bucketed, with SE and Spearman ± SE); shown in the Health Contract. The honest finding: weak on its own.
- Strategy Bench (`GET /api/v1/bench`): all 8 strategy × coin contracts with grade, drift, today's regime edge and ACTIVE / HALF / PAUSED status with auto-resume rule.
- Live order-book depth chart (log scale) marking requested and approved size, with the order's share of visible depth.
- Live smoke tests against Delta's public API (`pytest -m live`), opt-in.
- UI: effect tags wrap; calibration spans the full contract width.

## 1.0.0: Round 2 prototype (2026-12-17)
- **sentinel_core** (new, framework-free): `decide()` with seven checks and stable reason codes; Trust Ladder modes; kill switch; fail-closed `blocked()`; `assess_position()` (EWMA VaR → reduce-only hedge); `build_contract()` (Health Contract, A–F grade, empirical-Bayes regime edge map, CUSUM drift); walk-forward `replay()`; cohort value model; Risk Radar; ports and in-memory fakes; `PreTradeGuard` hook with timeout; `safety.py` order-approval invariants; versioned, validated `SentinelConfig`.
- **app**: `/api/v1` with typed Pydantic models and structured errors; hardened Delta client (signing per docs, retries, 429 handling, circuit breaker, caching, reconciliation by `client_order_id`); SQLite audit store with migrations and per-alert intent claims; webhook token + optional HMAC + replay window + rate limit + size cap; security headers; JSON logs, metrics, event sink; optional Claude narrator with rule-based fallback; `.env` support.
- **UI**: redesigned single-page guided journey (7 steps), light and dark themes, EN/HI/Hinglish receipts, Ask Sentinel, judge controls (volatility slider, scenarios, chaos alert), VaR gauge, survival and replay charts, Risk Radar, activity log, loading/empty/error/offline/stale states, accessibility pass.
- **Quality**: 46 tests (invariant fuzz, maths, no-look-ahead, latency, golden vectors, fake Delta exchange with signature verification, webhook security, adapter swap); ruff and mypy clean; CI with a core-only job; OpenAPI, JSON Schemas and golden vectors in `contracts/`.
- **Docs**: README, ARCHITECTURE, INTEGRATION, ASSUMPTIONS, LIMITATIONS, DEPLOYMENT (not executed), DEMO, WHY_DELTA, RESEARCH, DESIGN.

## 0.1.0: Round 1 and first prototype
- Round 1 deck and proof of concept on Delta data (`deck/`, `sentinel/`); first FastAPI prototype.
