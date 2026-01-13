#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCHEDULE="${SCHEDULE:-0 2 * * *}"
LOG_DIR="${LOG_DIR:-$ROOT_DIR/logs}"
QUERY_FILE="${QUERY_FILE:-$ROOT_DIR/infra/queries/ingest_terms.txt}"

mkdir -p "$LOG_DIR"

CRON_LINE="${SCHEDULE} cd ${ROOT_DIR}/services/graph_ingest && export QUERY_FILE=${QUERY_FILE} SINCE_DAYS=1 && PATH=/usr/bin:/bin:${ROOT_DIR}/services/graph_ingest/.venv/bin ./scripts/run_incremental.sh >> ${LOG_DIR}/ingest_cron.log 2>&1"

if crontab -l 2>/dev/null | rg -q "run_incremental.sh"; then
  echo "Cron entry already exists."
  exit 0
fi

(crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
echo "Scheduled ingest cron: ${CRON_LINE}"
