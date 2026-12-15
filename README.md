# Sentinel: an AI guard-rail for Delta Exchange's Trading Bot

**Team SuperOX** · Delta Exchange × Techfest 2026-27 Hackathon · Leader: Ronit Raheja

**Problem.** Delta's Trading Bot turns every TradingView alert into an order. Nothing checks whether today's market still looks like the one the strategy was tested on, so traders find out a strategy has stopped working only after the drawdown. SEBI found that 87.7% of individual F&O traders lost money in FY26.

**Solution.** Sentinel sits between the alert and the order. On every alert it reads live Delta market data, compares it with the strategy's own track record, and **allows, resizes, blocks or hedges** the order on Delta. Each decision comes with a plain-English receipt. It can make a trade safer, but never bigger.

- **Live app:** `<your deployed URL>`
- **Code:** this repository (`app/` is the prototype; `sentinel/` and `deck/` hold Round 1 work)

## The user journey (what a judge can do)
| Step | What happens | Real Delta API used |
|---|---|---|
| 1. Strategy | Pick the strategy your bot runs. Sentinel backtests it on Delta's 1h history and builds a **Health Contract**: go-live grade, a regime edge map (which market types it makes or loses money in), drift status, and a walk-forward equity curve with and without Sentinel. | `GET /v2/history/candles` |
| 2. Alert → decision | Enter an alert (side, size, leverage, equity, risk %), or send one from TradingView. Sentinel runs 7 checks: regime edge, drift, risk budget, liquidation distance vs today's volatility, live order-book slippage, funding cost, and duplicate/stale alerts. It returns ALLOW / RESIZE / BLOCK with reasons. | `GET /v2/tickers/{sym}`, `GET /v2/l2orderbook/{sym}` |
| 3. Order | **Send approved order** sets the approved leverage and places the resized market order on Delta. **Override** sends the original order; overrides are logged. | `POST /v2/products/{id}/orders/leverage`, `POST /v2/orders` |
| 4. Protect position | Load your open Delta positions. Sentinel estimates the 1-in-20 loss over N hours (EWMA volatility, regime-adjusted). If that exceeds your limit, it prepares a **reduce-only hedge** you can send with one click. | `GET /v2/positions/margined`, `GET /v2/wallet/balances`, `POST /v2/orders` (reduce_only) |
| 5. Value for Delta | Cohort simulation on real Delta history: bot users with and without Sentinel. It measures survival, lifetime, volume and fee revenue. Every assumption is an input. | candles |
| 6. Log | Every decision and Delta order, plus the **paper P&L of blocked trades** (what blocking saved or cost). | `GET /v2/tickers` |

Judges can change any input: coin, strategy, side, size, leverage, equity, risk, or **market scenario**. The scenarios are live, two replayed market events, or the latest hour of each of the 9 regimes. Each change re-runs the whole computation.

## How the AI decides (no scripted outputs)
- **Regime Radar.** Each hour is classified by 7-day realised volatility × trend efficiency, split into terciles using *past-only* expanding cut-offs. That gives 9 regimes.
- **Contract expectancy.** For the alert's regime, Sentinel estimates the strategy's expected return per trade from trades that had already closed, shrunk toward the strategy's overall mean (empirical Bayes, prior of 15 trades). Edge > 0 means allow, within −1 SE means half size, otherwise block.
- **Drift monitor.** A one-sided CUSUM tracks live results against the backtest. On a breach the bot drops to 50% size, then to paper only, and recovers automatically.
- **Deterministic risk layer.** Risk budget: a 2σ adverse move must cost no more than risk % of equity. Leverage is capped so liquidation sits at least 3 daily σ away. Delta's L2 book is walked to cap slippage. Heavy funding trims size by 25%. Duplicate or stale (>60 s) alerts are blocked.
- **Asymmetric authority.** Final size = min(request × multipliers, every cap). Sentinel can only shrink or block. Every number in the receipt is computed live.
- **Validation (walk-forward, no look-ahead, 4 strategies × BTC/ETH).** Max drawdown fell in 8 of 8 combinations in our Round 1 study (`sentinel/poc2.py`); the app recomputes this live in step 1.

## Value for Delta (numbers the app produces, default inputs)
750 simulated bot-user cohorts run 90 days with $1,000 at 3× exposure, quitting after a 50% loss:
- Users still trading after 90 days: **55% → 79%**. Expected lifetime: **2.2 → 4.8 quarters**.
- First-quarter volume is about 17% lower, because Sentinel blocks bad trades. **Lifetime fee revenue per bot user rises about 77%** ($160 → $284), because users stop blowing up their accounts.
- Median trader P&L over 90 days: −42% → −21%. Healthier users stay longer, trust automation and bring in referrals.

The model is conservative and transparent: lifetime = 1 ÷ quarterly churn. Try a 30% churn threshold in the app and the gain falls to about +17%. We show that rather than hide it.

## Run it
```bash
pip install -r requirements.txt
export DELTA_API_KEY=...  DELTA_API_SECRET=...   # Demo-account key (testnet); optional for read-only use
uvicorn app.main:app --port 8000                  # open http://localhost:8000
```
| Env var | Default | Meaning |
|---|---|---|
| `DELTA_ENV` | `testnet` | `testnet` = Delta Demo account (`cdn-ind.testnet.deltaex.org`); `prod` = live account |
| `DELTA_API_KEY` / `DELTA_API_SECRET` | – | Your Delta key with Trading permission (HMAC-SHA256 signed requests) |
| `WEBHOOK_TOKEN` | `demo-sentinel` | Secret path for the TradingView webhook |
| `AUTO_EXECUTE` | `1` | Webhook alerts that are approved are sent to Delta automatically |
| `MAX_ORDER_CONTRACTS` | `500` | Hard cap on any order this app sends |

Market data always comes from Delta India **production** (live). Orders go to the environment in `DELTA_ENV`, using your own key.

**Deploy (Render, free):** New → Blueprint → this repo (uses `render.yaml` and the `Dockerfile`). Set `DELTA_API_KEY` and `DELTA_API_SECRET` as secrets.

**TradingView:** point the alert webhook at `https://<app>/webhook/<WEBHOOK_TOKEN>` with this message:
`{"symbol":"{{ticker}}","side":"{{strategy.order.action}}","size":{{strategy.order.contracts}},"strategy":"ema_21_55","alert_id":"{{timenow}}"}`

## Code map
`app/delta.py` Delta REST client (public data + signed trading) · `app/engine/market.py` candles and regimes · `app/engine/contract.py` strategies, backtest, walk-forward guard, drift, grade · `app/engine/guard.py` pre-trade checks, explanations, position hedging · `app/engine/value.py` cohort value model · `app/main.py` FastAPI routes and webhook · `app/static/` web UI.

**Limits.** Strategies are a fixed library of 4 common TradingView strategies (a custom one would plug into `STRATEGIES`). The regime model reacts to news shocks only after they show in prices. Options Greeks checks are next on the roadmap. Nothing here guarantees profit.
