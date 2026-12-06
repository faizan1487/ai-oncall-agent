#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

wait_ready() {
  for _ in $(seq 1 90); do
    curl -sf http://localhost:5678/healthz/readiness >/dev/null && return 0
    sleep 2
  done
  echo "n8n did not become ready" >&2
  return 1
}

retry() {
  for attempt in 1 2 3 4 5 6; do
    "$@" && return 0
    echo "retrying in 5s (attempt $attempt failed)" >&2
    sleep 5
  done
  return 1
}

echo "waiting for n8n..."
wait_ready
retry docker compose exec -T n8n n8n import:workflow --separate --input=/workflows
for id in aiOncallAlert01 aiOncallApprove1; do
  retry docker compose exec -T n8n n8n publish:workflow --id="$id"
done
docker compose restart n8n >/dev/null
wait_ready
echo "n8n workflows imported and active"
