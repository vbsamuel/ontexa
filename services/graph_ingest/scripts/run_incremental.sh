#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STATE_DIR="${STATE_DIR:-$ROOT_DIR/infra/state}"
STATE_FILE="${STATE_FILE:-$STATE_DIR/graph_ingest_state.json}"
QUERY_FILE="${QUERY_FILE:-$ROOT_DIR/infra/queries/ingest_terms.txt}"
LIMIT="${LIMIT:-200}"
SOURCES="${SOURCES:-pubmed,geo,sra}"
SINCE_DAYS="${SINCE_DAYS:-7}"

mkdir -p "$STATE_DIR"

if [[ ! -f "$QUERY_FILE" ]]; then
  echo "Missing query file: $QUERY_FILE"
  exit 1
fi

export $(grep -v '^#' "$ROOT_DIR/.env" | xargs)

while IFS= read -r term; do
  term_trimmed="$(echo "$term" | xargs)"
  if [[ -z "$term_trimmed" ]]; then
    continue
  fi
  python "$ROOT_DIR/services/graph_ingest/main.py" \
    --term "$term_trimmed" \
    --limit "$LIMIT" \
    --sources "$SOURCES" \
    --since-days "$SINCE_DAYS" \
    --state-file "$STATE_FILE"
done < "$QUERY_FILE"
