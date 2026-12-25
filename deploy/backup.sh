#!/usr/bin/env bash
# Consistent online SQLite backup; MUST be run with the app online before deploy.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
docker compose -f docker-compose.yml exec -T mesural python -m mesural.backup backup \
  /data/mesural.sqlite3 "/backups/mesural-$stamp.sqlite3"
echo "Backup verified: mesural-$stamp.sqlite3"
