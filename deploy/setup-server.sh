#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu server (22.04 or 24.04, 2 GB RAM or more).
# Run from the project folder:   ./deploy/setup-server.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v docker >/dev/null 2>&1; then
  echo "Installing Docker…"
  curl -fsSL https://get.docker.com | sh
fi

[ -f .env ] || cp .env.example .env

set_env() {   # set_env KEY VALUE: replace or add a line in .env without sed (passwords can hold any symbol)
  grep -vE "^$1=" .env > .env.tmp || true
  printf '%s=%s\n' "$1" "$2" >> .env.tmp
  mv .env.tmp .env
}
current() { grep -E "^$1=" .env | head -1 | cut -d= -f2-; }

if [ -z "$(current TS_AUTHKEY)" ]; then
  echo
  echo "Tailscale auth key: open https://login.tailscale.com/admin/settings/keys → Generate auth key."
  read -rsp "Paste it here (tskey-auth-…): " key; echo
  set_env TS_AUTHKEY "$key"
fi
if [ -z "$(current DASHBOARD_PASSWORD)" ]; then
  while true; do
    read -rsp "Choose a password for the app: " pw; echo
    if [[ ${#pw} -lt 8 ]]; then echo "Use at least 8 characters."; continue; fi
    if [[ "$pw" == *[\$\"\'\\]* ]]; then echo "Please avoid \$ \" ' and \\ in the password."; continue; fi
    read -rsp "Type it again: " pw2; echo
    [[ "$pw" == "$pw2" ]] && break || echo "They didn't match."
  done
  set_env DASHBOARD_PASSWORD "$pw"
fi
chmod 600 .env

mkdir -p data tailscale-state
if [ -f config.yaml ] && [ ! -f data/config.yaml ]; then cp config.yaml data/config.yaml; fi

docker compose up -d --build
echo
echo "Started. The first update pulls 30 days of permits and takes 30–45 minutes."
echo "In a minute, your app will be at:  https://debris-leads.<your-tailnet>.ts.net"
echo "(find the exact name at https://login.tailscale.com/admin/machines)."
echo "Logs:  docker compose logs -f leads"
