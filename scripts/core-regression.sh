#!/bin/sh
# RL Gym core regression suite: runs only the test files listed in services/backend/tests/CORE-REGRESSION.txt.
# See TEST-AUDIT.md at the repository root for why each file is in the list.
#
# Usage (from anywhere):  scripts/core-regression.sh [extra pytest args]
#   PYTHON=/path/to/python   interpreter with the backend's dependencies (default services/backend/.venv/bin/python)
#   ZEN_PATH=/path           extra PYTHONPATH entry holding zen_engine, when the venv does not have it
#
# No database, no running stack, no model calls: every database URL points at a closed port, live providers and real
# email are off. The list holds no e017/e021/integration files, which need a disposable PostgreSQL or a running stack.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
backend="$repo/services/backend"
list="$backend/tests/CORE-REGRESSION.txt"
py=${PYTHON:-"$backend/.venv/bin/python"}

files=$(sed -e 's/#.*//' -e 's/[[:space:]]*$//' "$list" | grep -v '^$')
missing=0
for f in $files; do
  [ -f "$backend/$f" ] || { echo "core-regression: listed file is missing: $f" >&2; missing=1; }
done
[ "$missing" = 0 ] || exit 2

export ANVIL_ROOT="$repo" ANVIL_ENV=local
export PYTHONPATH="$backend/src${ZEN_PATH:+:$ZEN_PATH}"
export WEB_ORIGIN=http://127.0.0.1:3202 OIDC_ISSUER=http://127.0.0.1:1/realms/anvil NEO4J_URI=bolt://127.0.0.1:1
export DATABASE_URL='postgresql://postgres@127.0.0.1:1/core_regression_test?connect_timeout=1'
export MIGRATION_DATABASE_URL="$DATABASE_URL" WORKER_DATABASE_URL="$DATABASE_URL"
export ANVIL_DB_APP_PASSWORD=core-regression ANVIL_LIVE_PROVIDERS_ENABLED=false ANVIL_REAL_EMAIL_ENABLED=false
export LANGSMITH_TRACING=false

cd "$backend"
# shellcheck disable=SC2086
exec "$py" -m pytest -q -p no:cacheprovider "$@" $files
