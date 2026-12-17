# Limitations (honest list)

## Evidence and modelling
- **All four reference strategies grade D** on Delta's history after fees. Sentinel guards them; it cannot make them profitable. In the replay, the guard reduces losses and drawdown but the P&L stays negative.
- The **replay and the value model apply only the regime-edge and drift checks** walk-forward. The risk-budget, liquidation, slippage and funding checks need live book and account state, so the simulated benefit is understated in some ways and overstated in others: there is no market impact and no behavioural response to resizing.
- **User behaviour in the cohort model is simulated.** The pain thresholds are assumptions, not Delta data, and lifetime assumes a constant quarterly churn rate. Treat the fee uplift as a hypothesis to validate in Observe mode.
- **The regime-edge prediction is weakly calibrated.** Walk-forward rank correlation between predicted and realised trade return is about 0.03 ± 0.05 (EMA 21/55 BTCUSD) and similar for the other templates, which is not significant. It is useful mainly at the low end (blocking the worst cells); the highest-predicted bucket did not outperform. The app shows this in the Health Contract.
- The regime model uses two features on hourly bars. It does not see news, order flow, open interest shifts or cross-asset moves.
- **The "live" drift window is the last 60 days of backtest trades.** In production, live fills per strategy id would replace it.
- Parametric normal VaR understates fat tails; we fatten it ×1.25 in the high-vol regime, which is a heuristic.
- The liquidation distance approximation ignores fees, funding accrual and Delta's exact bankruptcy-price formula.
- The slippage check sees only the visible L2 book at depth 50.

## Product and engineering
- Only BTCUSD and ETHUSD perpetuals and four strategy templates are supported. Options/Greeks are future work.
- The prototype is single-tenant in practice (one Delta key, `account_id = "demo"`), although the engine is multi-tenant safe.
- SQLite is the reference store. Concurrency is fine for a demo and a single node, not for Delta-scale write volume.
- The webhook rate limiter and caches are per process; horizontal scaling would need a shared limiter (or Delta's own gateway).
- The LLM narrator needs network access to Anthropic. When it is unavailable, the rule-based text is used and labelled.
- The UI is tested from 360 px wide upwards; 320 px still scrolls sideways slightly.
- Hindi and Hinglish receipts are templates for the main cases; rarer reason combinations fall back to a generic sentence.

- **The web API has no user login.** Anyone who can reach the server can run checks, send *testnet* orders, toggle the kill switch or change the webhook mode. This is deliberate for judging; for any wider exposure, put the UI and `/api/v1` behind an access gate (reverse-proxy basic auth or SSO) and leave only `/webhook/{token}` public. Orders are always capped by `MAX_ORDER_CONTRACTS`, and one alert can never produce two orders.

- **Night Watch** approximates liquidation as isolated margin with 0.5% maintenance when replaying history (live mode uses Delta's own liquidation price). Replay fills hedges at the hourly close and stops at the stop price, so intrabar gaps can be worse. VaR is normal-parametric EWMA. The live loop runs in the server process (every 30 s), so it stops if the server stops.

## Environment
- Orders go to Delta's **testnet** (Demo account) by default. A Demo key only works on testnet, and Delta accepts trading keys only from **whitelisted Indian IPs**, so the host's IP must be on the key's whitelist.
- Market data comes from production public endpoints and is subject to Delta's rate limits (20,000 weight per 5 minutes per IP).
