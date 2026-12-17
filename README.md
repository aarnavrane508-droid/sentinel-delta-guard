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
- Delta's Trading Bot executes TradingView alerts **blindly**: no check of the market, the leverage or the trader's risk.
- Traders find out from the loss, often a liquidation, then quit, and Delta loses their future fees.

## What Sentinel does
- **Checks every order before it reaches Delta.** It runs seven live checks on Delta data: the strategy's edge in today's market, live-vs-backtest drift, the account's risk budget, liquidation distance, order-book slippage, funding cost and duplicate or stale alerts.
- **Gives one clear answer: ALLOW, RESIZE or BLOCK.** It never sends more than you asked for, and a bot can never send a blocked order.
- **Explains every decision:** each failed check with its number and limit, plus what would make it ALLOW, in **English, Hindi or Hinglish**.
- **Trades for you on Delta:** buy or sell with market or limit orders and stop-loss / take-profit, then manage positions, open orders and fills, all through your own Delta API key.
- **Handles flips safely:** going from long to short closes the old position first (reduce-only), and only the new risk is checked.
- **Night Watch guards open positions:** every 30 s it measures how much a bad night could cost and how close liquidation is. It then warns you, prepares a reduce-only hedge or stop, or places it automatically, and leaves a **morning brief** of what it did.
- **Lets you override, safely:** you can send a blocked trade after a security notice that lists the exact risks. Overrides are logged and tracked, and are never allowed for safety blocks.
- **Grades strategies for Algo Builder:** a Health Contract gives each strategy an honest A–F grade and a map of where it makes and loses money.
- **Shows safe leverage for every coin:** the Beta Risk Scanner covers all **250** Delta perpetuals, live.
- **Rolls out safely:** each bot moves through Observe → Resize-only → Full guard, with a global kill switch. Any error fails safe.

## Proof, from the app on real Delta data
- **Liquidations prevented:** across every night of BTC and ETH history (May 2024 to Dec 2026, 11,040 positions), liquidations fell from **209 to 32 (−85%)**, keeping about **$47,000** of trader margin.
- **A real crash night** (4–5 Dec 2026, BTC −20.5%, 10×): **liquidated at −$514** without Sentinel, and **stopped out at −$45** with Night Watch.
- **Guard replay** on Delta history: P&L **−$898 → −$116**. The trades it blocked would have lost $742.
- **Value for Delta** (750 simulated users on real prices):
  - 90-day survival **59.5% → 77.1%**.
  - Lifetime fees per user **+42%**.
  - First-quarter volume is **−19.5%**. That's the cost, and the app shows it.
- **Verified live on Delta testnet:** real orders, resizes, reduce-only closes and hedges (e.g. #2182417382, #2182442067).
- **Fast:** about **0.5 ms** per decision.

## Try it in two minutes
- **Trade:** change the size or leverage and watch the verdict and its reasons change as you type.
- **Guard:** drag the volatility slider, pick the *Flash crash* replay, or press **Chaos alert**.
- **Night Watch:** in *Replay a real night*, change the leverage and compare *without* and *with*.
- **Beta:** safe leverage for every Delta perpetual, live.

## How it works
- **The decisions are AI built on statistics, not an LLM:**
  - market regimes computed from past data only
  - a per-regime strategy edge with empirical-Bayes shrinkage
  - CUSUM drift detection
  - EWMA risk estimates

  An optional LLM only puts the numbers into words, and is labelled when it does.
- **Built for Delta's own APIs:**
  - prices, order book, candles, tickers and the live trade stream, which need no key
  - wallet, positions and orders, signed with HMAC and sent to testnet
- **Easy for Delta to ship:** a small Python core (numpy and pandas only) behind FastAPI and SQLite, with no new infrastructure. Delta can import it, run it as a sidecar, or keep it in front of the webhook.
- **Tested:** 94 automated tests, live API checks, an end-to-end browser test, and CI on GitHub.

## Run it locally
```bash
python -m pip install -e core -r requirements.txt
cp .env.example .env        # add your Delta Demo-account API key and secret (never committed)
python -m uvicorn app.main:app --port 8000        # open http://127.0.0.1:8000
```
Without a key, everything except the account and orders still runs on live Delta data. Public link: `cloudflared tunnel --protocol http2 --url http://127.0.0.1:8000`. Fixed-IP server: [`deploy/setup_server.sh`](deploy/setup_server.sh).

## Honest limits
- **The live link is a demo:** it works from any network. Prices, charts and every check are live Delta data; the account (wallet, position, 46 orders, 41 fills, journal) is a recorded testnet snapshot, and placing new orders is turned off there.
- **Testnet only, from a whitelisted IP:** orders go to Delta testnet, and the trading key works only from a whitelisted Indian IP. On other networks, the app shows which IP to whitelist.
- **Simulated users:** user behaviour in the value model is simulated and labelled. The prices and the engine are real.
- **Weak strategy templates:** all four templates grade **D** on Delta's history, and we publish that.
- **No login:** the app has no sign-in yet.

**More:** [Architecture](docs/ARCHITECTURE.md) · [Integration into Delta](docs/INTEGRATION.md) · [Demo script](docs/DEMO.md) · [Assumptions](docs/ASSUMPTIONS.md) · [Limitations](docs/LIMITATIONS.md) · [Deployment](docs/DEPLOYMENT.md)

<sub>Sentinel reduces risk; it does not guarantee profit and is not investment advice.</sub>
