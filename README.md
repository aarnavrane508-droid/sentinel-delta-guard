<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/static/brand/sentinel-mark-light.svg">
    <img src="app/static/brand/sentinel-mark-guard.svg" alt="Sentinel logo" width="56">
  </picture>
</p>

# Sentinel: a pre-trade risk guard for Delta Exchange's Trading Bot

> **Live demo:** `<to be added after deployment>` · **Team SuperOX** (Delta Exchange × Techfest IIT Bombay, Algo Trading Innovation Challenge) · Features: **Trading Bot + Algo Builder**

## The problem
SEBI found that **87.7% of individual equity-derivatives traders made net losses in FY26**. On Delta, a TradingView alert reaches the Trading Bot carrying only `symbol`, `side`, `qty` and a timestamp, and the bot executes it **blindly**. Nothing checks whether today's market still resembles the conditions the strategy was tested in, whether the leverage can survive an ordinary day, or whether the book can absorb the size. Leveraged traders find out only after the losses. They quit, and Delta loses the customer and their lifetime fees.

## The solution
Sentinel sits between the alert and the order. For every alert it checks **live Delta data** plus the **strategy's own track record**, then returns **ALLOW**, **RESIZE** or **BLOCK** for a new order, or **HEDGE** for an open position. Each verdict comes with a plain-English (or Hindi / Hinglish) **decision receipt** and stable reason codes.

| # | Check | What it uses (live) |
|---|---|---|
| 1 | Regime edge (walk-forward, empirical-Bayes shrinkage, sample size and SE shown) | 9-cell regime: vol tercile × trend-efficiency tercile, past-only cut-offs |
| 2 | Drift: live vs backtest (one-sided CUSUM; ladder full → half → paper) | the strategy's closed trades |
| 3 | Account risk budget | equity, risk %, today's daily σ |
| 4 | Liquidation distance vs today's typical move | product maintenance margin, σ |
| 5 | Slippage from walking Delta's live L2 book | `/v2/l2orderbook` |
| 6 | Funding cost at this size | `/v2/tickers` funding rate |
| 7 | Duplicate / stale alert | the decision store (idempotency) |

**Trade desk.** Buy/Sell market or limit orders with optional stop-loss/take-profit, quick size chips with live notional, and Sentinel's verdict previewed as you type; positions with Close and Protect, open orders with Cancel, and recent fills with Delta order ids. Every order is placed through **your Delta API key**, so it appears on the Delta portal with the same id. The engine is position-aware: an alert that flips you closes first (reduce-only, always allowed) and only the new exposure is guarded.

**Night Watch: a guard for open positions.** Every 30 s Sentinel checks your real Delta positions: how much a bad overnight move could cost (EWMA VaR) and how close liquidation is. Above your limit it alerts you, prepares a reduce-only hedge or stop for one-click sending, or places it automatically. A morning brief tells you what happened. **Replay a real night** (for example the Dec 2026 −20% crash) shows the same position with and without Night Watch. Across every night of BTCUSD history on Delta, 20× liquidations fall from 50 to 6.

**Beta mode: Live Risk Scanner.** Exchange-wide pre-trade risk for all 250 Delta perpetuals: today's volatility from the real 24h range (Parkinson 1980), the **safe leverage** under the guard's own "liquidation ≥ 3 daily moves away" rule, annualised funding, live spread and a calm / elevated / extreme / thin tier.

**Live market view.** Candlesticks (or line / bars) streamed from Delta's public WebSocket: the last-traded price and the forming candle update on every real trade.

**Hard invariants**, enforced at the lowest layer that can send an order and covered by tests: (a) never send more than requested; (b) hedges are always reduce-only; (c) a BLOCK is never sent automatically: bots can never send it, and only a person's explicit, logged override (typed acknowledgement, 5 per hour, never for duplicate/stale alerts, missing data, kill switch or fat-finger prices) can; (d) one alert never creates two orders, overrides included.

**Structured reasons and override.** Every decision carries a structured explanation: verdict, the main reason, each failed check with its value vs limit and effect, concrete fixes ("To get ALLOW"), and the checks that passed. These are computed deterministically, not written by the LLM. A rejected or resized trade can be overridden only after a security notice listing the specific risks; overrides are logged and their P&L is tracked. **Everything stays on our platform**: the trade journal shows every sent, overridden and blocked trade with Delta order ids, fills and live P&L, with no redirect to Delta.

**Algo Builder link: Strategy Health Contract.** Every strategy gets a nutrition label: a go-live grade A–F (Bonferroni-adjusted t-stat), a regime edge heat map with a "you are here" marker, and drift state. It could become a verified badge in the Marketplace.

**Strategy Bench and self-calibration.** The Bench shows every strategy × coin with its grade, drift ladder and today's regime verdict (ACTIVE / HALF / PAUSED, with auto-resume). The calibration chart compares the edge Sentinel predicted before each past trade with what the trade realised. On Delta's history the rank correlation is only about 0.03 ± 0.05: the regime edge helps mainly at the low end (the trades it blocks), and most protection comes from the risk, leverage, slippage and drift checks. We show this rather than hide it.

## Why this goes beyond what Delta offers
Delta is building natural-language strategy creation and backtesting. Sentinel is not that: a backtest is only an **input**. Sentinel makes the **live, per-order pre-trade decision** and keeps watching the strategy after it goes live. The AI is auditable statistical learning on live data (regime classification, empirical-Bayes edge estimates, CUSUM drift, EWMA VaR). An optional LLM only **narrates** the computed numbers and is never in the decision path.

## Architecture
```
TradingView ─▶ POST /webhook/{token} ─┐            ┌─▶ Delta testnet orders (HMAC-signed)
Web UI  ─────▶ /api/v1/*  ────────────┼─▶ services ─┼─▶ Delta prod market data (public)
                                      │      │      └─▶ SQLite audit store (decisions, intents)
                                      │      ▼
                                      └─ sentinel_core  (pure, framework-free: decide · assess_position ·
                                         build_contract · replay · PreTradeGuard · ports)
```
- **`core/sentinel_core/`**: the portable engine. No web framework, database, LLM, network or clock inside; only numpy/pandas. It defines ports (`MarketDataProvider`, `OrderGateway`, `DecisionStore`, …) and ships in-memory fakes. Each decision takes about **0.5 ms**.
- **`app/`**: FastAPI routes → services → core → adapters (Delta REST client with signing, retries, circuit breaker and 429 handling; SQLite; optional Claude narrator).
- Three integration modes for Delta: import the library, run it as a sidecar (`POST /api/v1/check`), or keep it as an external webhook guard (what we run). Each webhook can be set to a Trust Ladder stage: **Observe → Resize-only → Full guard**. There is also a global **kill switch**.

## How the six must-haves are met
1. **Real Delta APIs, live data:** candles, tickers, L2 book, products from `api.india.delta.exchange`; orders and positions to Delta's testnet with our own key.
2. **One full journey:** Health Contract → alert → receipt → send order → protect/hedge → value for Delta → activity log.
3. **The AI really works:** every number is computed live; the chaos button and scenario replays show nothing is scripted.
4. **Interactive:** size, leverage, equity, risk, volatility slider, scenario and Trust Ladder mode all re-run the decision.
5. **Case for Delta with app-produced numbers:** a cohort of 750 simulated users replayed on real Delta history. It reports survival, lifetime, first-quarter volume and lifetime fees, with every assumption a slider, plus the weak case.
6. **Repo + README:** this repository.

## Honest limitations
- The regime-edge prediction is **weakly calibrated** on its own (Spearman ≈ 0.03 ± 0.05; see the calibration chart).
- All four reference strategies grade **D**: they lose money on Delta's history after fees. We publish that; it is the case for a guard.
- The replay covers the regime-edge and drift checks only (the book and account caps need live state). The value model's user behaviour is simulated and labelled as such.
- A Demo-account key works only on testnet, and only from whitelisted **Indian IPs**.
- Delta's own docs have a signature example that does not reproduce from its inputs. We test the documented prehash format instead (see `docs/`).

## Run it locally
```bash
python -m pip install -e core -r requirements-dev.txt
cp .env.example .env          # fill in your Delta Demo-account key; .env is gitignored
python -m uvicorn app.main:app --port 8000      # open http://localhost:8000
```
Without a key, everything except order sending works on live market data. Tests: `python -m pytest` · contracts: `python scripts/gen_contracts.py --check` · migrations: `python scripts/migrate.py` · browser journey + screenshots: `python tests_app/e2e_journey.py` · Docker: `docker compose up --build`.

## Documents
[Architecture](docs/ARCHITECTURE.md) · [Integration into Delta](docs/INTEGRATION.md) · [Why this fits Delta](docs/WHY_DELTA.md) · [Demo script + judge Q&A](docs/DEMO.md) · [Assumptions](docs/ASSUMPTIONS.md) · [Limitations](docs/LIMITATIONS.md) · [Delta API research](docs/RESEARCH.md) · [Design brief](docs/DESIGN.md) · [Deployment plan (not yet executed)](docs/DEPLOYMENT.md) · [Changelog](CHANGELOG.md) · Contracts: [`contracts/`](contracts/)

**Disclaimer:** Sentinel reduces risk; it does not guarantee profit and is not investment advice. Backtests, simulations and testnet orders are labelled as such.
