# Deployment plan

> **STATUS (17 Dec 2026): Option 2 is live.** A Cloudflare quick tunnel serves the app from the team laptop, whose IP is whitelisted on the Delta key. It runs over HTTP/2 (`--protocol http2`) because the campus network blocks QUIC/UDP. The `*.trycloudflare.com` link changes whenever the tunnel restarts. Option 1 (a static-IP server in India) is not executed.

## Why hosting needs care
Delta trading keys work only from **whitelisted Indian IP addresses**. The host must have a **static Indian IP**, and that IP must be added to the Delta key's whitelist. Free PaaS hosts (Render, Railway, Fly free tier) have shared or changing non-Indian IPs and will not work for orders.

## Works on any network (built in)
Market data (prices, order book, candles, all tickers, the live trade stream) uses Delta's **public** API with no key, so it works from any Wi-Fi or server region. Only account features (wallet, positions, orders, hedges, Night Watch live) need the key and therefore a whitelisted IP. On a non-whitelisted network Sentinel keeps everything else running and shows a banner with **the exact IP Delta sees** (`GET /api/v1/status` → `account_access.client_ip`): add it on demo.delta.exchange → API Keys → Edit, and the account works within a minute. Delta allows several IPs per key, so you can whitelist your home, hotspot and campus IPs together.

## Option 1 (recommended): static-IP VPS in India: one command
1. AWS Lightsail → Create instance → region **Mumbai (ap-south-1)** → Linux/Ubuntu 24.04 → the $5–7/month plan.
2. Networking → **Create static IP** → attach it to the instance.
3. Add that static IP to your Delta key's whitelist (demo.delta.exchange → API Keys → Edit).
4. Make the GitHub repo public (or clone with a token), open the instance's browser SSH, and run:
   `curl -fsSL https://raw.githubusercontent.com/aarnavrane508-droid/sentinel-delta-guard/main/deploy/setup_server.sh -o setup.sh && bash setup.sh`
   It installs Docker, asks for the Delta key on the server (never shown), starts Sentinel with auto-restart, starts a Cloudflare tunnel as a service, and prints the **public link**, the **server IP** and whether the Delta account is connected. Re-run it to update.

### Manual steps (reference)
1. Create a small VM in Mumbai or Bangalore (e.g. AWS Lightsail Mumbai, or DigitalOcean BLR1; 1 vCPU / 1–2 GB RAM is enough) and attach a **static IP**.
2. Add that static IP to the Delta key's IP whitelist (demo.delta.exchange → API keys).
3. Install Docker. Copy `.env` to the server over SSH (never commit it), with `chmod 600 .env`. Set:
   - `APP_ENV=prod`
   - `WEBHOOK_TOKEN=$(python -c "import secrets;print(secrets.token_urlsafe(32))")`
   - `DELTA_ENV=testnet`
   - `AUTO_EXECUTE=1` only if the demo should auto-send webhook orders
4. `docker build -t sentinel . && docker run -d --name sentinel --restart unless-stopped --env-file .env -p 127.0.0.1:8000:8000 -v sentinel-data:/data sentinel`
5. HTTPS: put Caddy (automatic Let's Encrypt) or nginx + certbot in front. Example Caddyfile: `sentinel.example.in { reverse_proxy 127.0.0.1:8000 }`. Open only ports 80/443 in the firewall, plus SSH restricted to your IP.
5b. Access gate: the API has no login (see LIMITATIONS.md). For anything beyond a judged demo, add reverse-proxy auth for `/` and `/api/*` (e.g. Caddy `basicauth`) and leave `/webhook/*` and `/health` open.
6. Point a DNS A record at the static IP.
7. Migrations: `docker exec sentinel python scripts/migrate.py /data/sentinel.db` (they also run automatically at startup).
8. Backups: nightly `sqlite3 /data/sentinel.db ".backup /backup/sentinel-$(date +%F).db"`, copied off the box; keep 14 days.
9. Rollback: tag every image (`sentinel:<git-sha>`). To roll back, `docker stop sentinel && docker run … sentinel:<previous-sha>`. The schema is additive-only, so old images still run.
10. Secrets: environment only. Rotate the Delta key if the server is ever shared. Never print the env in logs or CI.

## Option 2 (fallback): laptop + Cloudflare Tunnel
- `cloudflared tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:8000` gives a public HTTPS URL with no open ports (install: `winget install Cloudflare.cloudflared`). Use `--protocol http2` on networks that block UDP.
- **The laptop's public IP must be whitelisted on the Delta key**, and it changes with the network. **Campus Wi-Fi is not a reliable IP**: it may be shared, NATed, or rotate. Use a phone hotspot with a known IP, and re-check the whitelist on the day. (Observed during the build: this laptop's public IP changed from 1.39.30.168 to 103.21.125.86 within a few hours on the same campus.)
- The laptop must stay awake and online.

## Pre-demo checklist
- [ ] `/health` returns 200 and `/ready` returns `ready: true` (candles warmed for both coins, 8 contracts built)
- [ ] The UI pill shows "TESTNET orders · LIVE data" and the freshness stamp is under 30 s old
- [ ] `GET /api/v1/account` shows the wallet, with no IP error
- [ ] One test order sent from step 4 and visible in the activity log with a Delta order id
- [ ] One reduce-only hedge sent from step 5
- [ ] Kill switch tested on, then off again
- [ ] TradingView alert URL updated with the current `WEBHOOK_TOKEN`; one alert fired end to end
- [ ] Browser zoom at 100%, dark/light theme chosen, phone tested
- [ ] Backup plan: screen recording of the full journey in case venue Wi-Fi fails

## Dev vs prod config
| Setting | dev | prod |
|---|---|---|
| `APP_ENV` | dev | prod (requires `WEBHOOK_TOKEN` of 24+ chars) |
| `WEBHOOK_TOKEN` | random per process if unset | required |
| `DELTA_ENV` | testnet | testnet (production also needs `ALLOW_PRODUCTION_ORDERS=1`) |
| `AUTO_EXECUTE` | 0 | 0 or 1 |
| `CORS_ORIGINS` | unset | unset (same-origin UI) |
