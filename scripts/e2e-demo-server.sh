#!/usr/bin/env bash
# Starts the backend with deterministic DEMO data for the Playwright E2E suite (frontend/e2e).
#
# Development and CI only. The server refuses demo mode in production, and the demo database is a separate file.
# Dev auth bypass is enabled so the panel is reachable without a login; that flag is also refused in production.
#
# Usage: scripts/e2e-demo-server.sh <data-dir> <port>
#   PYTHON=/path/to/python (defaults to backend/.venv/bin/python when present, else python3)
set -euo pipefail

DATA_DIR="${1:?usage: e2e-demo-server.sh <data-dir> <port>}"
PORT="${2:?usage: e2e-demo-server.sh <data-dir> <port>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$ROOT/backend"

if [ -z "${PYTHON:-}" ]; then
  if [ -x "$BACKEND/.venv/bin/python" ]; then PYTHON="$BACKEND/.venv/bin/python"; else PYTHON="python3"; fi
fi
# The script changes directory below, so a relative interpreter path must be made absolute first.
case "$PYTHON" in
  */*) PYTHON="$(cd "$(dirname "$PYTHON")" && pwd)/$(basename "$PYTHON")" ;;
  *) PYTHON="$(command -v "$PYTHON")" ;;
esac

mkdir -p "$DATA_DIR"
export MESURAL_PRODUCTION=false
export MESURAL_ALLOW_DEMO=true
export MESURAL_DEMO_MODE=true
export MESURAL_PUBLIC_BASE_URL="http://127.0.0.1:$PORT"
export MESURAL_DEV_AUTH_BYPASS=true
export MESURAL_DEMO_DATABASE_PATH="$DATA_DIR/demo.sqlite3"
export MESURAL_DATABASE_PATH="$DATA_DIR/production.sqlite3"

cd "$BACKEND"
"$PYTHON" -c "
from datetime import UTC, datetime
from mesural.config import get_settings
from mesural.db import Database
from mesural.demo import generate
from mesural.server import run_migrations
s = get_settings()
run_migrations(s.demo_database_path)
generate(Database(s.demo_database_path, 'demo'), end=datetime.now(UTC).replace(tzinfo=None))
"

exec "$PYTHON" -m uvicorn mesural.server:application --factory --host 127.0.0.1 --port "$PORT"
