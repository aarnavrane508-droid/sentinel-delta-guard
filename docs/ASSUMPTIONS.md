# Model assumptions

Every threshold lives in `core/sentinel_core/config.py` (`SentinelConfig`, version `2026.12.1`), is validated at construction, and is stored with each decision through the config fingerprint.

| Area | Assumption | Default | Why / source |
|---|---|---|---|
| Regime | volatility = std of 1h log returns over 168 bars (7 days); trend efficiency = \|ΔP over 168\| / Σ\|ΔP\| | 168 bars | Kaufman efficiency ratio; a weekly window smooths intraday noise |
| Regime | terciles from **expanding, past-only** quantiles, shifted one bar; trusted after 720 bars (30 days) | 720 | avoids look-ahead (tested by `test_regime_cutoffs_have_no_lookahead`) |
| Backtest | signal on bar close, fill at next bar open; cost per side = taker 0.05% + slippage 2 bps | 0.07%/side | Delta India taker rate (live `taker_commission_rate` 0.0005); 2 bps matches a typical L2 walk for small size |
| Regime edge | empirical-Bayes blend `(n·cell + k·overall)/(n + k)`, k = 15; SE = sd/√(n + k) | k = 15 | Efron–Morris shrinkage; stops thin cells from dominating |
| Regime edge | edge > 0 → ×1; within −1 SE → ×0.5; below → block. Fewer than 40 closed trades → warm-up ×0.5 | 40 | conservative until evidence exists |
| Drift | one-sided CUSUM on trade returns, slack k = 0.25·sd, alarm h = 4·sd; ladder 1 → 0.5 → 0, steps back up when S returns to 0 | 0.25 / 4 | Page (1954); h ≈ 4–5 sd is the standard ARL trade-off |
| Drift | "contract" baseline = trades closed before the last 60 days | 60 days | the last 60 days stand in for "live" in the prototype |
| Risk budget | normal bad day = 2 × today's daily σ; size cap = (equity × risk%) / (contract value × price × 2σ) | 2σ, 1% | a common retail stop distance |
| Liquidation | liquidation distance ≈ 1/leverage − maintenance margin (per-product margin from `/v2/products`); must be ≥ 3 daily σ | 3σ | an ordinary day should not liquidate; ignores fees and funding in the distance |
| Slippage | walk the live L2 book (depth 50) and compare the average fill to mid; binary-search the largest size within the limit | 10 bps | uses only the visible book (hidden liquidity ignored) |
| Funding | `funding_rate` is **% per 8 h** (inferred, not documented); paying > 0.05%/8 h → ×0.75 | 0.05% | ≈ 55% a year at the threshold |
| Hygiene | alert older than 60 s is stale; same alert id within 7 days is a duplicate | 60 s | TradingView retries within seconds |
| Data | live market data older than 30 s → fail closed | 30 s | |
| Trust Ladder | resize-only keeps 25% of size when the full guard would block | 25% | |
| Protector | EWMA λ = 0.94 on hourly returns, seeded with the first 24 squared returns; σ = max(EWMA, regime σ); × 1.25 in the high-vol regime; VaR95 = 1.65 · σ_h · √horizon · notional | λ 0.94, z 1.65 | RiskMetrics (1996); parametric normal VaR understates fat tails, hence the high-vol multiplier |
| Grade | t-stat of mean trade return, Bonferroni-adjusted for the 4 strategies tried; A > 0.95, B > 0.80, C > 0.50, F if t ≤ −2, else D | | simple, transparent stand-in for the deflated Sharpe ratio |

## Value model (separable; every item is a UI slider)
| Assumption | Default | Notes |
|---|---|---|
| Users simulated | 750, seeded (seed 7) | random strategy × coin path, random start date in the history |
| Horizon | one quarter (90 days) | |
| Exposure | 3 × equity per trade | |
| Pain threshold | personal, ~ Normal(50%, 10%), clipped to 5–90% of starting capital | **behavioural assumption, not data**; Delta's real churn data should replace it |
| Harsher case | Normal(30%, 10%) | shown as the "weak case" |
| Fees | volume × 0.05% taker | volume counts entry and exit notional |
| Lifetime | 1 / quarterly churn probability (geometric) | assumes churn is constant across quarters |
| Lifetime fees | first-quarter fees / churn | fees = volume × time on platform |
| Guard in the simulation | regime-edge × drift multipliers, walk-forward | risk/liquidation/slippage caps are not simulated, which understates the guard |

Brief sanity reference (never hard-coded): survival 55% → 79%, lifetime 2.2 → 4.8 quarters, first-quarter volume about −17%, lifetime fees +77%. **What the model currently produces** at defaults on live Delta history (17 Dec 2026): survival 59.7% → 76.9%, lifetime 2.5 → 4.3 quarters, first-quarter volume −19.5%, lifetime fees per user $169 → $237 (+40.5%); at a 30% quit threshold, only +5.7%. These are lower than the brief's reference and we report them as computed.

## Beta: Live Risk Scanner
| Assumption | Value | Notes |
|---|---|---|
| Daily volatility | Parkinson σ = ln(H/L) / √(4 ln 2) from Delta's 24h **mark** high/low | single-day estimate; noisy; crypto trades 24/7 so gap bias is small |
| Safe leverage | ⌊1 / (3σ + mm)⌋, capped at 100× | mm = 0.5% assumed for every product (real maintenance margins vary per product) |
| Tiers | calm σ < 2%, elevated < 5%, extreme ≥ 5%; thin if spread > 25 bps or 24h volume < $50k | |
| Funding | Delta `funding_rate` (% per 8 h) × 3 × 365 | inferred units (see RESEARCH.md) |

The guard's own liquidation check uses 7-day hourly volatility, so its safe leverage for BTC can differ from the scanner's 24h-range figure; both are labelled.

## Risk Radar (simulated population)
Equity log-uniform $200–20,000; leverage drawn from {2, 3, 5, 5, 10, 10, 10, 20, 20, 25, 50, 100}; size 20–100% of equity × leverage; 70% of orders follow the strategy's current signal; daily seed. Market data and engine are real; the population is not.
