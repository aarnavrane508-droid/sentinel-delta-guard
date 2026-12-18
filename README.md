<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/static/brand/sentinel-wordmark-light.svg">
    <img src="app/static/brand/sentinel-wordmark.svg" alt="Sentinel" width="380">
  </picture>
</p>

<h3 align="center">The AI risk guard between a trading signal and Delta Exchange.</h3>

<p align="center">
  <b>Live demo:</b> <a href="https://hostels-durham-agreement-address.trycloudflare.com">hostels-durham-agreement-address.trycloudflare.com</a> ·
  <b>Team SuperOX</b> (TM-5C50B34F38E) · Delta Exchange × Techfest IIT Bombay · <b>Trading Bot + Algo Builder</b>
</p>

---

## The problem
- **87.7%** of individual F&O traders in India lost money in FY26 (SEBI).
- Delta's Trading Bot fires TradingView alerts **blindly**: no check of the market, the leverage or the trader's risk.
- Traders learn from the loss, often a liquidation, then quit. Delta loses their future fees.

## What Sentinel does
- **Checks every order before it reaches Delta:** seven live checks on Delta data (strategy edge in today's market, backtest drift, risk budget, liquidation distance, order-book slippage, funding, stale or duplicate alerts).
- **One clear answer: ALLOW, RESIZE or WARNING.** Never larger than asked, and a bot never sends a risky order on its own.
- **Warns and offers a safer trade, instead of a dead end:**
  - the same trade at a size and leverage that pass every check, or
  - the strategy and coin with the best record in today's market (e.g. *Supertrend on ETH, +67.9 bps per trade over 82 trades*).

  Each suggestion is re-checked before it is shown. **Use this trade** fills the order in one click, so the trader keeps trading and Delta keeps the fee.
- **Explains every decision** with the number and limit behind it, in **English, Hindi or Hinglish**.
- **Logs everything:** the Activity log and trade journal show each warning with the safer trade that was offered, plus orders, fills and P&L.
- **Trades on Delta:** market or limit orders with stop-loss / take-profit, positions, open orders and fills, via your own API key.
- **Night Watch guards open positions:** every 30 s it measures the bad-night loss and liquidation distance, then warns, prepares or places a reduce-only hedge, and leaves a **morning brief**.
- **Grades strategies for Algo Builder:** an honest A–F Health Contract per strategy.
- **Safe leverage for all 250 Delta perpetuals**, live (Beta scanner).
- **Safe by design:** hard stops (stale alerts, missing data, kill switch, fat-finger prices) always block; every error fails safe.

## Proof, from the app on real Delta data
- **Liquidations:** **209 → 32 (−85%)** across every night of BTC and ETH history (11,040 positions), cutting the margin wiped out by liquidations from about **$47,000 to $8,400**.
- **Real crash night** (4–5 Dec 2026, BTC −20.5%, 10×): **−$514 liquidated** without Sentinel, **−$45 stopped out** with Night Watch.
- **Guard replay:** P&L **−$898 → −$116**; the trades it warned against would have lost $742.
- **Value for Delta** (750 simulated users, real prices): 90-day survival **59.5% → 77.1%**, lifetime fees per user **+42%**, at a cost of **−19.5%** first-quarter volume (shown in the app).
- **Live on Delta testnet:** real orders, resizes, reduce-only closes and hedges (e.g. #2182417382, #2182442067).
- **Fast:** **0.5 ms** per decision; about **0.5 s** with the re-checked suggestions.

## Try it in two minutes
- **Trade:** enter **500 contracts at 50×** → WARNING + a safer trade → **Use this trade** → ALLOW.
- **Activity:** see each warning and the trade that was offered.
- **Night Watch:** *Replay a real night*, change the leverage, compare *without* and *with*.
- **Guard:** drag the volatility slider or press **Chaos alert**.

## How it works
- **AI on statistics, not an LLM:** market regimes, per-regime strategy edge (empirical-Bayes), CUSUM drift, EWMA risk. An optional LLM only words the numbers, and is labelled.
- **Delta's own APIs:** public market data and the live trade stream; signed (HMAC) account and order calls.
- **Easy to ship:** a small Python core (numpy, pandas) behind FastAPI and SQLite. Delta can import it, run it as a sidecar, or put it in front of the webhook.
- **Tested:** 90+ automated tests, live API checks and an end-to-end browser test.

## Run it
```bash
python -m pip install -e core -r requirements.txt
cp .env.example .env        # your Delta Demo API key and secret (never committed)
python -m uvicorn app.main:app --port 8000
```

## Honest limits
- **The live link is a demo:** live prices, checks and suggestions from any network; the account is a recorded testnet snapshot and new orders are off.
- **Simulated users** in the value model (labelled); prices and engine are real.
- **Suggestions mean better odds, not guaranteed profit.** All four strategy templates grade **D**, and we say so.

**More:** [Architecture](docs/ARCHITECTURE.md) · [Integration](docs/INTEGRATION.md) · [Demo script](docs/DEMO.md) · [Limitations](docs/LIMITATIONS.md)

<sub>Sentinel reduces risk; it does not guarantee profit and is not investment advice.</sub>
