# Sentinel: an AI guard-rail for Delta Exchange's Trading Bot + Algo Builder

Submission for **Delta Exchange × Techfest 2026-27: The Algo Trading Innovation Challenge** (Round 1).

## Deliverable
- `deck/Sentinel_DeltaExchange_Techfest_Round1.pptx`: 6-slide presentation (the required format)
- `deck/Sentinel_DeltaExchange_Techfest_Round1.pdf`: PDF export of the same deck
- `deck/build_deck.js`: generator for the deck (pptxgenjs)

| Slide | Covers (per the problem statement) |
|---|---|
| 1 | Selected features (Trading Bot + Algo Builder), workflows, how they help F&O traders, why chosen |
| 2 | Product gap + evidence (SEBI FY26, backtest-vs-live studies, our own test on Delta data) |
| 3 | The AI innovation (Health Contract, Regime Radar, Pre-Trade Guard, Drift Monitor), how it differs, guardrails |
| 4 | Step-by-step user journey with a real trade receipt from the PoC |
| 5 | Architecture, data, models, fit in Delta's ecosystem, dependencies and limitations |
| 6 | PoC results, measurable KPIs, adoption path |

## Proof-of-concept (`sentinel/`)
```
cd sentinel
python fetch_data.py BTCUSD && python fetch_data.py ETHUSD   # Delta India public candles API
python poc2.py                                               # walk-forward evaluation -> out/results_v2.csv
```
- 4 common TradingView strategies (EMA 21/55, EMA 50/200, Donchian 48h, Supertrend 10/3) on the 1h BTCUSD/ETHUSD perps, with 0.07% cost per side.
- **Strictly walk-forward.** Each guard decision uses only trades that had closed before the alert. Regime terciles use expanding, past-only quantiles.
- Results: max drawdown fell in 8 of 8 combos (average −16 pp), and total return improved in 7 of 8. Against a random-skip control with the same skip rate, the guard was clearly better on 3 of 4 ETH strategies but only at par on BTC.
- `poc_v1_classifier.py` was a first attempt with a plain win/loss classifier. It mostly cut exposure rather than picking bad trades, so it was replaced by the regime-expectancy guard (v2).
