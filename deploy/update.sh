#!/usr/bin/env bash
# Pull the latest code and restart. Your data, settings and backups (in ./data) are kept.
set -euo pipefail
cd "$(dirname "$0")/.."
git pull --ff-only
docker compose up -d --build
docker image prune -f >/dev/null
echo "Updated."
