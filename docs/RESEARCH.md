# Delta API research notes (verified 2026-12-17)

Source: https://docs.delta.exchange (single-page reference), plus live calls to the public endpoints. "LIVE" = confirmed by calling the endpoint ourselves.

## What we use and how it is verified

| Need | Endpoint | Fields used | Verified |
|---|---|---|---|
| Hourly history | `GET /v2/history/candles?resolution=1h&symbol=&start=&end=` | time, open, high, low, close, volume | docs + LIVE (max 2,000 candles per call; we page in 1,990-hour chunks) |
| Mark price, funding | `GET /v2/tickers/{symbol}` | mark_price, funding_rate, timestamp (µs), mark_change_24h, oi_value_usd, turnover_usd | LIVE |
| Order book | `GET /v2/l2orderbook/{symbol}?depth=50` | buy[], sell[] → price (string), size (int contracts); last_updated_at | docs + LIVE |
| Contract specs | `GET /v2/products/{symbol}` | id, contract_value, maintenance_margin (**percent**) | docs + LIVE |
| Wallet | `GET /v2/wallet/balances` | asset_symbol, balance, available_balance | docs |
| Positions | `GET /v2/positions/margined` | product_symbol, size, entry_price, liquidation_price | docs |
| Leverage | `POST /v2/products/{product_id}/orders/leverage` `{"leverage": n}` | leverage | docs |
| Place order | `POST /v2/orders` | product_id, size (int), side, order_type=market_order, reduce_only, client_order_id (≤ 32 chars) | docs; fake-exchange tests |
| Reconcile | `GET /v2/orders/client_order_id/{id}` | id, state, unfilled_size, average_fill_price | docs |

- Hosts: production India `https://api.india.delta.exchange`; testnet (Demo account) `https://cdn-ind.testnet.deltaex.org`. Keys do not cross environments. `api.delta.exchange` is Delta Global, not India.
- **Product ids differ between testnet and production** (BTCUSD id 27 on production, 84 on testnet; tick sizes differ too). Sentinel resolves the product id on the trading host and never hard-codes it.
- Contract value: BTCUSD 0.001 BTC, ETHUSD 0.01 ETH (LIVE). Taker 0.05%, maker 0.02% (LIVE `taker_commission_rate`). Funding every 8 h.
- Auth: headers `api-key`, `timestamp` (Unix **seconds**), `signature` = hex HMAC-SHA256 of `method + timestamp + path + query_string + body`, where the query string **includes the leading `?`** (or is empty). A `User-Agent` header is required (the CDN returns 403 without it). Signatures older than 5 s are rejected.
- Rate limits: 20,000 weight per fixed 5-minute window; the endpoints above weigh 3 (orders 5). A 429 carries `X-RATE-LIMIT-RESET` in **milliseconds**. Sentinel honours it, caps the wait at 5 s, and caches tickers for 2 s, the book for 1 s and products for 1 h.
- Trading keys need whitelisted IPs, and only **Indian** IPs can be whitelisted. Errors include `invalid_api_key`, `ip_not_whitelisted_for_api_key`, `Signature Mismatch`, `SignatureExpired` and `UnauthorizedApiAccess`; Sentinel maps each to a plain-English fix.
- TradingView: Delta's documented alert message is `{"symbol":"{{ticker}}","side":"{{strategy.order.action}}","qty":"{{strategy.order.contracts}}","trigger_time":"{{timenow}}","strategy_id":"..."}`. The symbol uses TradingView's `BTCUSD.P` form; Sentinel strips `.P`.

## Where the docs (or our brief) were contradicted
1. **The docs' signature example does not reproduce.** For secret `7b6f…228f` and message `GET1542110948/v2/orders?product_id=1&state=open`, the docs state `ad767fea…e3db`, but HMAC-SHA256 gives `4e38dda3…877a` (checked with both Python and openssl). Our test pins the documented message format and the true HMAC.
2. **Our brief said Delta's native alert has no strategy field. It does: `strategy_id`.** Sentinel accepts either `strategy` or `strategy_id` and needs it set to a Health-Contract key.
3. The expired-signature error is `SignatureExpired`, not `expired_signature`.
4. `GET /v2/positions` needs `product_id` or `underlying_asset_symbol`, so we use `/v2/positions/margined`. It can lag up to about 10 s, and the protector treats it as advisory.
5. Margins in `/v2/products` are **percent** strings (`"0.25"` = 0.25%), not fractions.
6. `funding_rate` units are not stated in the docs. From the live value and the annual cap (10.95% / 1,095 periods ≈ 0.01), it is **percent per 8 h**. This is inferred, not documented, and flagged in ASSUMPTIONS.md.
7. One doc table says BTC/ETH perps are "margined and settled in INR"; the live product description says USD. We treat contracts as USD-quoted.

## Methods research (sources for the maths)
- Regime terciles with expanding, past-only cut-offs: standard walk-forward practice; see López de Prado, *Advances in Financial Machine Learning* (2018), ch. 7 on leakage.
- Trend efficiency ratio: Kaufman, *Trading Systems and Methods* (efficiency ratio).
- Empirical-Bayes shrinkage `(n·x̄ + k·μ)/(n + k)`: Efron & Morris (1975), *JASA* 70; Bühlmann credibility.
- CUSUM: Page (1954), *Biometrika* 41(1–2).
- EWMA volatility λ = 0.94: J.P. Morgan/Reuters, *RiskMetrics Technical Document* (1996).
- Multiple-testing-aware grading: Bailey & López de Prado (2012, 2014), probabilistic and deflated Sharpe ratios; we use a Bonferroni-adjusted t-statistic as a simpler, transparent stand-in.
- Retail churn after losses: SEBI study on F&O traders (FY22–FY26 updates) motivates the pain-threshold model; thresholds are assumptions and exposed as sliders.

## Originality check
Existing TradingView→exchange relays (Delta's own Trading Bot, 3Commas, Alertatron, PineConnector, WunderTrading) **forward** alerts, sometimes with static per-bot limits (max position, max leverage). None of the ones we found combines (a) a per-strategy, per-regime edge learned walk-forward on the venue's own data, (b) live drift detection against the strategy's own backtest, (c) live order-book and liquidation-distance sizing, (d) an auditable receipt per decision, and (e) a staged Trust Ladder rollout. Sentinel is a **decision layer**, not a relay.
