#!/usr/bin/env bash
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "usage: scripts/deploy.sh <version>" >&2
  exit 1
fi

version="$1"
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
mkdir -p data

echo "$version" > data/current_version
APP_VERSION="$version" docker compose up -d --no-deps --force-recreate demo-api

time_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf '{"version": "%s", "time": "%s"}\n' "$version" "$time_utc" >> data/deploys.jsonl
echo "deployed demo-api $version at $time_utc"
