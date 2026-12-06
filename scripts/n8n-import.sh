#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

echo "waiting for n8n..."
for _ in $(seq 1 60); do
  curl -sf http://localhost:5678/healthz >/dev/null && break
  sleep 2
done

docker compose exec -T n8n n8n import:workflow --separate --input=/workflows
for id in aiOncallAlert01 aiOncallApprove1; do
  docker compose exec -T n8n n8n publish:workflow --id="$id"
done
docker compose restart n8n >/dev/null
for _ in $(seq 1 60); do
  curl -sf http://localhost:5678/healthz >/dev/null && break
  sleep 2
done
echo "n8n workflows imported and active"
