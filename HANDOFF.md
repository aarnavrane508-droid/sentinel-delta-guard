# Handoff: Sentinel (Team SuperOX), Delta Exchange × Techfest Algo Trading Challenge

Paste or attach this file at the start of a new chat to continue the work.

## Who / what
- **Team SuperOX**, leader **Ronit Raheja**, Team ID `TM-5C50B34F38E`, Competition ID `ATI-17440DE5D84E`.
- Competition: *The Algo Trading Innovation Challenge* (Delta Exchange × Techfest 2026-27, IIT Bombay).
- **Round 1 (6-slide deck): cleared.** We are in the **Round 2 hackathon**.
- Repo: `ronraheja00-gif/TradingChallenege-`, branch **`claude/brave-cray-autug1`** (all work is there).

## Our idea in one line each
- **Problem:** Delta's Trading Bot executes every TradingView alert blindly; nothing checks whether today's market still matches the conditions the strategy was backtested in, so traders find out only after the losses.
- **Solution, "Sentinel":** an AI guard between the alert and the order. It checks each alert against live Delta data and the strategy's own track record, then **allows, resizes, blocks or hedges** the order with a plain-English explanation. It cuts risk automatically when live results drift from the backtest, and can never make a trade bigger.
- Features chosen: **Trading Bot + Algo Builder** (one unified solution).

## Round 2 rules (from the organisers' Prototype Guidelines)
- Dates: build and judging of all 50 prototypes on **17 Dec 2026**; top 10 demo live on **18 Dec** (7-minute demo + 3 minutes Q&A). Judges may take the keyboard.
- **Submission:** (1) a live web-app link judges can open and use, (2) a code repo link, (3) a **2-page README**.
- **Six must-haves:** runs on Delta's real APIs with our own key on live market data; one complete user journey end to end; the AI really works (nothing scripted); the page is interactive (changed inputs give new results); a clear case for Delta backed by numbers the app produces; code repo + README.
- Must show the app can **place, resize, hedge or block** orders. Real money is not required; testnet/demo orders are fine (organisers confirmed). Live Delta data may be shown publicly.
- **Scoring (100):** working demo 25 · value for Delta 25 · AI quality 15 · trader experience 15 · could Delta ship it 10 · presentation/Q&A 10.
- Not accepted: static pages, mock-ups, scripted outputs, CLI or mobile-only apps, anything needing heavy Delta infrastructure.
- Delta provides a **point of contact for API questions** during the hackathon.

## What is built (all in the repo)
- `app/`: the **prototype**, a FastAPI backend plus a single-page web UI.
  - `app/delta.py`: Delta REST client. Market data comes from **production** (`api.india.delta.exchange`); orders are HMAC-signed to **testnet** (`cdn-ind.testnet.deltaex.org`) by default. The signature was verified against Delta's documented example.
  - `app/engine/market.py`: 1h candles (about 950 days) and 9-cell regime classification (volatility tercile × trend-efficiency tercile, past-only cut-offs).
  - `app/engine/contract.py`: 4 strategies (EMA 21/55, EMA 50/200, Donchian 48h, Supertrend 10/3), backtest, walk-forward guard (empirical-Bayes regime expectancy), CUSUM drift monitor, go-live grade.
  - `app/engine/guard.py`: 7 pre-trade checks (regime edge, drift, risk budget, liquidation distance, L2 slippage, funding, duplicate/stale alert) → ALLOW/RESIZE/BLOCK plus an explanation; position protector (EWMA VaR → reduce-only HEDGE).
  - `app/engine/value.py`: cohort simulation of bot users, with and without Sentinel (survival, lifetime, volume, fees).
  - `app/main.py`: API routes `/api/check`, `/api/execute`, `/api/account`, `/api/protect`, `/api/hedge`, `/api/value`, `/api/log`, `/api/scenarios`, and the TradingView webhook `POST /webhook/{WEBHOOK_TOKEN}`.
  - `app/static/`: the UI. Journey: strategy Health Contract → alert → decision receipt → send order → protect/hedge position → value for Delta → activity log.
- `README.md`: the 2-page README for submission. **Still needs the live URL filled in** (placeholder `<your deployed URL>`).
- `Dockerfile` and `render.yaml`: deploy configs.
- Round 1 material: `deck/` (6-slide PPTX/PDF plus generator) and `sentinel/` (walk-forward proof-of-concept).

## Tested so far
- All endpoints work on live Delta data. The UI was driven end to end in headless Chromium.
- Changing inputs (coin, strategy, size, leverage, equity, scenario) gives different decisions.
- The order path reaches Delta's testnet (a dummy key returned `invalid_api_key`, as expected). **A real order with the team's key has not been confirmed yet.**
- Value model with default inputs: bot-user survival over 90 days **55% → 79%**; expected lifetime 2.2 → 4.8 quarters; first-quarter volume about −17%; **lifetime fees per user about +77%** ($160 → $284). With a 30% churn threshold the gain is about +17%; this is shown honestly.
- Honest caveats: all 4 strategies get grade D (they really lose money on Delta's history). The market is currently high-volatility, so many alerts are blocked; scenario replays show other decisions.

## Current status / where we stopped
- A **Demo-account API key has been created** on demo.delta.exchange (Trading permission, 2FA on). The demo wallet holds about ₹8.5K of virtual money.
- Delta rule: **Trading keys only work from whitelisted IPs, and only Indian IPs are allowed.** The user's home IP is whitelisted; third-party IPs (Algotest, Tradetron) were removed.
- The user is on **Windows/PowerShell**, running the app locally. `py -3.12` failed (Python 3.12 is not installed), so requirements were loosened to `>=` versions. Next local steps:
  ```
  py --list
  git pull
  py -m pip install -r requirements.txt
  $env:DELTA_API_KEY="..."; $env:DELTA_API_SECRET="..."; $env:DELTA_ENV="testnet"
  py -m uvicorn app.main:app --port 8000      # open http://localhost:8000
  ```
- **Never paste the key or secret into chat.**

## Next steps (to do)
1. Get the app running locally, then **place a real demo order** (step 3 of the UI) and **send a hedge** (step 4) to confirm place/resize/hedge on Delta.
2. **Hosting for the judges' link:** it needs a **fixed Indian IP** to whitelist, so Render won't work. Options: a Mumbai/Bangalore cloud server (AWS Lightsail Mumbai, DigitalOcean Bangalore; about $5 a month) with a static IP added to the key's whitelist, **or** the laptop plus a Cloudflare Tunnel (free, but the laptop must stay on). Set `WEBHOOK_TOKEN` to a random value when deploying.
3. Put the live URL in `README.md`; submit the link, repo and README.
4. Prepare the 7-minute demo script and Q&A answers. Optional polish: options/Greeks pre-trade check, Telegram alerts, LLM-written explanations.
5. Optionally ask Delta's point of contact whether testnet keys need IP whitelisting or KYC.
