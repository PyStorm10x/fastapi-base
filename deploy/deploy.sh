#!/usr/bin/env bash
# Deploy «Голос → задача» behind an existing Traefik instance.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="$SCRIPT_DIR/.env"

for arg in "$@"; do
  case "$arg" in
    -h|--help)
      echo "Usage: $0"
      echo "  Builds images locally and starts the stack behind existing Traefik."
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 1
      ;;
  esac
done

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing $ENV_FILE. Copy .env.example to deploy/.env and fill secrets." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

if [[ -z "${DOMAIN:-}" ]]; then
  echo "DOMAIN is not set in deploy/.env" >&2
  exit 1
fi

TRAEFIK_NETWORK="${TRAEFIK_NETWORK:-web}"
if ! docker network inspect "$TRAEFIK_NETWORK" >/dev/null 2>&1; then
  echo "Traefik network '$TRAEFIK_NETWORK' not found. Set TRAEFIK_NETWORK in deploy/.env." >&2
  exit 1
fi

cd "$REPO_ROOT"

COMPOSE=(
  docker compose
  -f deploy/docker-compose.yml
  --env-file "$ENV_FILE"
)

echo "Starting Voice → Task..."
"${COMPOSE[@]}" up -d --build

HEALTH_URL="https://${DOMAIN}/health"
echo "Waiting for $HEALTH_URL ..."
HEALTHY=false
for _ in $(seq 1 90); do
  if curl -fsS --max-time 5 "$HEALTH_URL" >/dev/null 2>&1; then
    HEALTHY=true
    break
  fi
  sleep 1
done

if [[ "$HEALTHY" != "true" ]]; then
  echo "Health check failed after 90s. Current containers:" >&2
  "${COMPOSE[@]}" ps >&2
  exit 1
fi

echo "Voice → Task is up:"
echo "  Portal: https://${DOMAIN}/portal/tasks"
echo "  Docs:   https://${DOMAIN}/docs"
echo "  Health: https://${DOMAIN}/health"
