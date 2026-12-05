#!/usr/bin/env bash
# Production Compose wrapper for an immutable Python release.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! ${YUXI_ENGINE_IMAGE:-} =~ ^[^[:space:]@]+@sha256:[0-9a-f]{64}$ ]]; then
  echo "YUXI_ENGINE_IMAGE must be a registry image pinned with @sha256:<64 hex characters>" >&2
  exit 2
fi
export YUXI_ENV_FILE=${YUXI_ENV_FILE:-.env.prod}
exec docker compose --env-file "$YUXI_ENV_FILE" -f docker-compose.prod.yml -f docker-compose.release.yml "$@"
