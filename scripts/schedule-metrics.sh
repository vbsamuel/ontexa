#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCHEDULE="${SCHEDULE:-*/10 * * * *}"
LOG_DIR="${LOG_DIR:-$ROOT_DIR/logs}"
THRESHOLD_MS="${THRESHOLD_MS:-1000}"
PATH_TO_CHECK="${PATH_TO_CHECK:-/discovery/execute}"

mkdir -p "$LOG_DIR"

CRON_LINE="${SCHEDULE} python ${ROOT_DIR}/scripts/check-latency.py --threshold-ms ${THRESHOLD_MS} --path ${PATH_TO_CHECK} >> ${LOG_DIR}/latency_check.log 2>&1"

if crontab -l 2>/dev/null | rg -q "check-latency.py"; then
  echo "Cron entry already exists."
  exit 0
fi

(crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
echo "Scheduled latency check cron: ${CRON_LINE}"
