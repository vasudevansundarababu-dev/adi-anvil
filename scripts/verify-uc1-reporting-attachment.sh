#!/bin/zsh
# Usage: zsh scripts/verify-uc1-reporting-attachment.sh /path/to/locked/python /absolute/path/to/pdf
set -euo pipefail
[[ $# == 2 && -x "$1" && "$2" == /* ]]
python_bin="$1"
export UC1_ATTACHMENT_QA_PDF="$2"
cd "${0:A:h:h}"
qa_pass=$(openssl rand -hex 16)
qa_container="uc1-report-qa-${qa_pass[1,10]}"
qa_root=$(mktemp -d /private/tmp/uc1-attachment-qa-XXXXXX)
docker run -d --rm --pull never --name "$qa_container" -e POSTGRES_PASSWORD="$qa_pass" \
  -e POSTGRES_DB=anvil_local -p 127.0.0.1::5432 postgres:16-alpine >/dev/null
trap 'docker stop "$qa_container" >/dev/null 2>&1 || true' EXIT
for attempt in {1..30}; do
  if docker exec "$qa_container" pg_isready -h 127.0.0.1 -U postgres -d anvil_local >/dev/null 2>&1; then break; fi
  sleep 1
done
qa_addr=$(docker port "$qa_container" 5432/tcp)
export ANVIL_ENV=local WEB_ORIGIN=http://127.0.0.1:3202 PYTHONPATH="$PWD/services/backend/src" ANVIL_ROOT="$PWD"
export ANVIL_LIVE_PROVIDERS_ENABLED=false RLGYM_RUNNER=off RLGYM_DISPATCHER=off
export ANVIL_DB_APP_PASSWORD="$qa_pass" ANVIL_DB_WORKER_PASSWORD="$qa_pass"
export MIGRATION_DATABASE_URL="postgresql://postgres:$qa_pass@$qa_addr/anvil_local"
export DATABASE_URL="postgresql://anvil_app:$qa_pass@$qa_addr/anvil_local"
export WORKER_DATABASE_URL="postgresql://anvil_worker:$qa_pass@$qa_addr/anvil_local"
export UC1_SCHEDULER_QA_DSN="$MIGRATION_DATABASE_URL"
"$python_bin" -Bm anvil.cli migrate >&2
ln -s "$PWD/scripts" "$qa_root/scripts"
export ANVIL_ROOT="$qa_root"
"$python_bin" -IB -c 'import runpy,sys; sys.path.insert(0,"services/backend/src"); runpy.run_path("scripts/verify-uc1-reporting-attachment.py",run_name="__main__")'
