# Why Sentinel fits Delta Exchange (one page)

**The gap.** Delta's Trading Bot turns TradingView alerts into orders. It does that well, and blindly. The alert carries symbol, side and quantity, but nothing checks whether the strategy still works in today's market, whether 20× leverage survives an ordinary day, or whether the book can absorb the size. Retail traders discover this through losses, then leave. SEBI found 87.7% of individual equity-derivatives traders made net losses in FY26.

**What Sentinel adds.** A pre-trade decision on every alert: **ALLOW, RESIZE or BLOCK** (plus **HEDGE** for open positions), with a receipt in English, Hindi or Hinglish and stable reason codes. Each Algo Builder strategy gets a **Health Contract** (grade, regime edge map, drift state) that can become a verified Marketplace badge.

**Trading Bot and Algo Builder problems it fixes** (each verified live on Delta testnet, 17 Dec 2026):

| Problem today | What Sentinel does |
|---|---|
| Every alert is executed blindly | Seven pre-trade checks on live Delta data → ALLOW / RESIZE / BLOCK with a receipt |
| TradingView re-sends alerts → double orders | One alert id → one order intent, claimed before sending; repeats are hard-blocked |
| Strategy flips long→short by sending a big opposite order | Opposite-side orders close first (reduce-only, always allowed), and only the new exposure is checked (orders 2182418544 + 2182418547) |
| Repeated same-side alerts stack risk silently | Existing position counts against the risk budget (`POSITION_STACKING`) |
| No protection after entry | Stop-loss / take-profit attached to the order, or to an existing position via Delta's position bracket (verified); VaR-based reduce-only hedge |
| Fat-finger limit prices, wrong-side stops | Limit > 10% from mark and wrong-side brackets are blocked before Delta sees them |
| Backtests look good, live results drift | Health Contract grade + CUSUM drift → automatic half-size / paper-only, auto-resume |
| One bad day can liquidate a high-leverage bot | Leverage capped so liquidation sits ≥ 3 daily σ away; kill switch still allows closing |
| Overfitted Marketplace strategies | Multiple-testing-adjusted grade and a public self-calibration chart |

**Why Delta can ship it.**
- **Small and portable.** A framework-free Python core (numpy/pandas only), pure functions, about 0.5 ms per decision, with ports for Delta's own services. It also ships an OpenAPI spec, JSON Schemas and golden vectors for a port to another language.
- **Only public data.** It uses tickers, L2 book, candles, products, positions and wallet. There is no new infrastructure: no queue, no cache server, no mandatory database.
- **Safe rollout.** Each webhook moves through **Observe → Resize-only → Full guard**, with a global kill switch, and it fails closed on any error.
- **Hard guarantees.** It never sizes up, hedges are reduce-only, bots can never send a blocked order (people can override only with an explicit, logged, rate-limited acknowledgement, never for safety blocks), and one alert produces one order. These are enforced in code at the gateway and in tests.

**Why it pays.** Fees = volume × time on platform. In our cohort model on Delta's real history (750 simulated bot users, every assumption adjustable in the app):

| Metric (defaults) | Without | With Sentinel |
|---|---|---|
| 90-day survival | 59.7% | 76.9% |
| Expected lifetime | 2.5 quarters | 4.3 quarters |
| First-quarter volume per user | $135.8k | $109.3k (−19.5%, the cost) |
| Lifetime fees per user | $169 | $237 (+40.5%) |
| Weak case (quit at 30% loss) | $77 | $82 (+5.7%) |

The upside depends on how quickly losing users quit, which Delta can measure risk-free in **Observe** mode before enforcing anything. User behaviour is simulated; the price history and the engine are real.

**What makes it more than backtesting.** Delta is building NL strategy creation and backtesting. Sentinel uses a backtest only as an input; the product is the live decision at the moment of the order, plus continuous drift monitoring after a strategy goes live.

**Next steps with Delta.** (1) Confirm the per-alert strategy id and access to strategy backtests and fills. (2) Run in Observe mode on a cohort of bot users for one month. (3) Compare churn and fees, then turn on Resize-only.
