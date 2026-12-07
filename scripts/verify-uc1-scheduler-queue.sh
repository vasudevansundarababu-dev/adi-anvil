#!/bin/zsh
# Usage: zsh scripts/verify-uc1-scheduler-queue.sh /absolute/path/to/locked/python /absolute/path/to/studio-proof.json
set -euo pipefail
if [[ $# != 2 || ! -x "$1" || ! -f "$2" ]]; then
  print -u2 'Pass the locked backend Python interpreter and the pinned Studio proof path.'
  exit 2
fi
python_bin="$1"
export UC1_SCHEDULER_STUDIO_PROOF="$2"
cd "${0:A:h:h}"
scheduler_secret=$(openssl rand -hex 16)
scheduler_container="uc1-scheduler-qa-${scheduler_secret[1,10]}"
docker run -d --rm --pull never --name "$scheduler_container" -e POSTGRES_PASSWORD="$scheduler_secret" \
  -e POSTGRES_DB=anvil_local -p 127.0.0.1::5432 postgres:16-alpine >/dev/null
trap 'docker stop "$scheduler_container" >/dev/null 2>&1 || true' EXIT
for attempt in {1..40}; do
  if docker exec "$scheduler_container" pg_isready -h 127.0.0.1 -U postgres -d anvil_local >/dev/null 2>&1; then break; fi
  sleep 1
done
scheduler_addr=$(docker port "$scheduler_container" 5432/tcp)
export ANVIL_ENV=local WEB_ORIGIN=http://127.0.0.1:3202 PYTHONPATH="$PWD/services/backend/src"
export ANVIL_LIVE_PROVIDERS_ENABLED=false ANVIL_DB_APP_PASSWORD="$scheduler_secret" ANVIL_DB_WORKER_PASSWORD="$scheduler_secret"
export MIGRATION_DATABASE_URL="postgresql://postgres:$scheduler_secret@$scheduler_addr/anvil_local"
export DATABASE_URL="postgresql://anvil_app:$scheduler_secret@$scheduler_addr/anvil_local"
export WORKER_DATABASE_URL="postgresql://anvil_worker:$scheduler_secret@$scheduler_addr/anvil_local"
export UC1_SCHEDULER_QA_DSN="$MIGRATION_DATABASE_URL"
"$python_bin" -Bm anvil.cli migrate >&2
"$python_bin" -IB -c 'import runpy,sys; sys.path.insert(0,"services/backend/src"); runpy.run_path("scripts/verify-uc1-scheduler-queue.py",run_name="__main__")'
