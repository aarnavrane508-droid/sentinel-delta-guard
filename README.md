<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/static/brand/sentinel-wordmark-light.svg">
    <img src="app/static/brand/sentinel-wordmark.svg" alt="Sentinel" width="380">
  </picture>
</p>

<h3 align="center">The AI risk guard between a trading signal and Delta Exchange.</h3>
<p align="center">It checks every order before it reaches the exchange, and guards your open positions after.</p>

<p align="center">
  <b>Live demo:</b> <a href="https://hostels-durham-agreement-address.trycloudflare.com">hostels-durham-agreement-address.trycloudflare.com</a> ·
  <b>Team SuperOX</b> (TM-5C50B34F38E) · Delta Exchange × Techfest IIT Bombay · <b>Trading Bot + Algo Builder</b>
</p>

---

## The problem
SEBI found that **87.7% of individual equity-derivatives traders made net losses in FY26**. On Delta, a TradingView alert reaches the Trading Bot as just `symbol`, `side`, `qty`, and the bot **executes it blindly**. Nothing asks whether today's market is the one the strategy was built for, whether 20× survives an ordinary day, or whether the position is drifting toward liquidation overnight. Traders find out from the loss, then leave, and Delta loses their lifetime fees.

## What Sentinel does
| The trader… | Sentinel detects (live Delta data) | Decision | Why (shown on screen) | Action on Delta |
|---|---|---|---|---|
| sends an order or a TradingView alert | regime, strategy edge, drift, risk budget, liquidation distance, order-book slippage, funding, duplicates | **ALLOW · RESIZE · BLOCK** | each failed check with its number vs its limit, plus *"To get ALLOW"* fixes, in English, हिन्दी or Hinglish | sends the **approved** size, **never more** |
| flips long → short | the existing opposite position | close first, then check the rest | closing always lowers risk | reduce-only close, then the guarded entry |
| holds a position overnight | 95% loss risk (EWMA VaR) and distance to liquidation, every 30 s | **HOLD · ALERT · HEDGE · STOP** | *"A 1-in-20 move could cost $99, over your $50 limit"* | reduce-only hedge or protective stop, one click or automatic |
| disagrees with a BLOCK | the exact risks being accepted | **override** after a security notice | logged, rate-limited, P&L tracked | the original order, never for safety blocks |

**Hard guarantees, enforced in code and tests:** Sentinel never sends more than requested · hedges are always reduce-only · a bot can never send a blocked order · one alert can never create two orders.

## The numbers (produced by the app on real Delta data)
| What we measured | Result |
|---|---|
| **Night Watch on every night of Delta history** (BTC + ETH, May 2024 → Dec 2026, long and short, 5× / 10× / 20×, 11,040 positions) | liquidations **209 → 32 (−85%)**; about **$47,000** of trader margin that would have been wiped out |
| **The real Dec 4–5 2026 crash night** (BTC −20.5%, 100 contracts at 10×) | without Sentinel: **liquidated, −$514** · with Night Watch: stopped out early at **−$45** |
| **Pre-trade guard replayed** on Delta history (EMA 21/55, walk-forward) | P&L **−$898 → −$116**; the 48 trades it blocked would have lost **$742** |
| **Value for Delta** (750 simulated bot users on real Delta prices, every assumption a slider) | 90-day survival **59.5% → 77.1%**, lifetime **2.5 → 4.4 quarters**, lifetime fees per user **+42%**, at the cost of **−19.5%** first-quarter volume (harsh case: +3.4%) |
| Decision speed | **~0.5 ms** per decision in the engine |
| Verified live on Delta testnet | real orders, resizes, reduce-only closes and hedges, e.g. order ids #2182417382, #2182417414, #2182442067 |

**Why it pays Delta:** fees = volume × time on platform. A trader who isn't liquidated keeps trading, and every protective hedge or stop is itself a real order on Delta.

## Try it in two minutes (judges can take the keyboard)
1. **Trade:** pick Buy or Sell, a size and a leverage. The verdict and its reasons update as you type. Change the size and watch RESIZE turn into ALLOW or BLOCK.
2. **Guard:** drag the *volatility* slider, pick a *Flash crash* replay, or press **Chaos alert** for a random risky alert. Switch the Trust Ladder: *Observe → Resize-only → Full guard*.
3. **Night Watch:** press *Check now* on the live account. In *Replay a real night*, change leverage or the loss limit and compare *without* and *with*.
4. **Contract:** the strategy's honest grade, with a heat map of where it makes and loses money.
5. **Beta:** safe leverage for all **250** Delta perpetuals, live.

## The AI, and why you can trust it
Sentinel's decisions come from statistics computed live on Delta's own data, not from an LLM:
- **Market regime:** the market is sorted into 9 regimes (volatility × trend), using only past data.
- **Strategy edge:** the strategy's edge in each regime is estimated walk-forward with empirical-Bayes shrinkage, so a cell with few trades can't look heroic.
- **Drift:** a CUSUM test watches live results against the backtest and halves or pauses the strategy when they diverge.
- **Overnight risk:** EWMA VaR estimates how much a bad night could cost.
- **Leverage:** liquidation must sit at least 3 ordinary daily moves away.

The receipts are generated from these numbers. An optional LLM only puts them into words and is labelled when it does. We publish our weak spots too: all four template strategies grade **D** on Delta's history, and the regime signal is weakly predictive on its own (shown in the app's self-calibration chart). The guard earns its keep mainly through position size, leverage and liquidation protection.

## Built to ship inside Delta
- **Only Delta's public APIs:** tickers, L2 order book, candles, products, wallet, positions, orders (market, limit, brackets, reduce-only), order history and fills, plus the public WebSocket for live trades. Requests are HMAC-signed, with retries, a circuit breaker and rate-limit handling. Orders go to testnet with our own key.
- **No heavy infrastructure:** a framework-free Python core (`core/sentinel_core`, numpy and pandas only) behind a FastAPI app with SQLite. There's no queue, no cache server and no new service Delta must build. Delta can import the core, run it as a sidecar, or keep it in front of the webhook.
- **Safe rollout:** each webhook moves through **Observe → Resize-only → Full guard**, with a global kill switch. Any error or stale data fails closed.
- **Quality:**
  - **93 automated tests:** safety-rule fuzzing, no-look-ahead checks, golden test vectors, and a fake Delta exchange that verifies signatures.
  - **Live checks:** live API smoke tests and an end-to-end browser test.
  - **CI and contracts:** CI on GitHub, plus an OpenAPI spec and JSON Schemas in `contracts/`.

```
TradingView / web UI ─▶ FastAPI /api/v1 ─▶ sentinel_core (pure engine) ─▶ Delta REST + WebSocket
                                         └─▶ SQLite audit log (every decision, its inputs and config version)
```

## Run it locally
```bash
python -m pip install -e core -r requirements.txt
cp .env.example .env        # add your Delta Demo-account API key and secret (.env is never committed)
python -m uvicorn app.main:app --port 8000        # open http://127.0.0.1:8000
```
Without a key, everything except order sending runs on live Delta market data. Tests: `python -m pytest`. Docker: `docker compose up --build`. Public link: `cloudflared tunnel --protocol http2 --url http://127.0.0.1:8000` (see [DEPLOYMENT.md](docs/DEPLOYMENT.md)).

## Honest limits
- Orders go to Delta **testnet**, and a trading key works only from a **whitelisted Indian IP**. Market data needs no key, so the app works from any network; on a non-whitelisted one the account panels say which IP to whitelist. For a fixed IP, `deploy/setup_server.sh` sets Sentinel up on a Mumbai server in one command.
- The value model's user behaviour is **simulated** and labelled as such. The price history and the engine are real.
- Night Watch replays approximate liquidation as isolated margin. In live use, it reads Delta's own liquidation price.
- The app has no login yet: anyone with the link can place testnet orders.

**More:** [Architecture](docs/ARCHITECTURE.md) · [Integration into Delta](docs/INTEGRATION.md) · [Why Delta](docs/WHY_DELTA.md) · [Demo script + Q&A](docs/DEMO.md) · [Assumptions](docs/ASSUMPTIONS.md) · [Limitations](docs/LIMITATIONS.md) · [Delta API research](docs/RESEARCH.md) · [Changelog](CHANGELOG.md)

<sub>Sentinel reduces risk; it does not guarantee profit and is not investment advice. Backtests, simulations and testnet orders are labelled as such.</sub>
