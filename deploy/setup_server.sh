#!/usr/bin/env bash
# Sentinel: one-command setup on a fresh Ubuntu server in India (e.g. AWS Lightsail, Mumbai ap-south-1,
# with a static IP attached). Run on the server:
#
#   curl -fsSL https://raw.githubusercontent.com/aarnavrane508-droid/sentinel-delta-guard/main/deploy/setup_server.sh -o setup.sh
#   bash setup.sh
#
# It installs Docker, builds Sentinel, asks for your Delta Demo-account key (typed on the server, never
# echoed, stored in ~/sentinel/.env with mode 600), starts the app with auto-restart, and gives it a public
# HTTPS link through a Cloudflare tunnel. Re-run it any time to update to the latest code.
set -euo pipefail

REPO="https://github.com/aarnavrane508-droid/sentinel-delta-guard.git"
DIR="$HOME/sentinel"

echo "==> Installing Docker and git"
sudo apt-get update -y -qq
sudo apt-get install -y -qq docker.io git curl openssl
sudo systemctl enable --now docker

echo "==> Getting the code"
if [ -d "$DIR/.git" ]; then git -C "$DIR" pull --ff-only; else git clone --depth 1 "$REPO" "$DIR"; fi
cd "$DIR"

if [ ! -f .env ]; then
  echo "==> Delta Demo-account API key (typed here on the server only; the secret is not shown)"
  read -r -p "DELTA_API_KEY: " KEY
  read -r -s -p "DELTA_API_SECRET: " SECRET; echo
  umask 077
  {
    echo "DELTA_API_KEY=$KEY"
    echo "DELTA_API_SECRET=$SECRET"
    echo "DELTA_ENV=testnet"
    echo "WEBHOOK_TOKEN=$(openssl rand -hex 24)"
    echo "AUTO_EXECUTE=0"
  } > .env
  unset KEY SECRET
fi

echo "==> Building and starting Sentinel"
sudo docker build -q -t sentinel .
if sudo docker ps -a --format '{{.Names}}' | grep -qx sentinel; then sudo docker stop sentinel >/dev/null; sudo docker container rm sentinel >/dev/null; fi
sudo docker run -d --name sentinel --restart unless-stopped --env-file .env \
  -p 127.0.0.1:8000:8000 -v sentinel-data:/data sentinel >/dev/null

echo "==> Waiting for live Delta data to load"
for _ in $(seq 1 60); do curl -fs http://127.0.0.1:8000/ready | grep -q '"ready":true' && break; sleep 3; done

echo "==> Public HTTPS link (Cloudflare tunnel, runs as a service)"
if ! command -v cloudflared >/dev/null; then
  curl -fsSL -o /tmp/cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
  sudo dpkg -i /tmp/cloudflared.deb >/dev/null
fi
sudo tee /etc/systemd/system/sentinel-tunnel.service >/dev/null <<'UNIT'
[Unit]
Description=Cloudflare tunnel for Sentinel
After=network-online.target docker.service
[Service]
ExecStart=/usr/bin/cloudflared tunnel --no-autoupdate --protocol http2 --url http://127.0.0.1:8000
Restart=always
RestartSec=5
[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now sentinel-tunnel >/dev/null
sudo systemctl restart sentinel-tunnel
URL=""
for _ in $(seq 1 30); do
  URL=$(sudo journalctl -u sentinel-tunnel --since "2 minutes ago" --no-pager | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' | tail -1 || true)
  [ -n "$URL" ] && break; sleep 2
done

IP=$(curl -fs https://api.ipify.org || echo "unknown")
ACCESS=$(curl -fs http://127.0.0.1:8000/api/v1/status | python3 -c "import json,sys; a=json.load(sys.stdin)['account_access']; print('connected' if a['ok'] else a['message'])" || echo "unknown")
echo
echo "============================================================"
echo " Sentinel is running."
echo " Public link:          ${URL:-check: sudo journalctl -u sentinel-tunnel | grep trycloudflare}"
echo " Server IP:            $IP   <- whitelist THIS on your Delta API key"
echo " Delta account:        $ACCESS"
echo "============================================================"
