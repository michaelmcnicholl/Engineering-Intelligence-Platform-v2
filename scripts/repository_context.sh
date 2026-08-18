#!/usr/bin/env bash
set -euo pipefail

REPOSITORY="${1:-${CI_PROJECT_DIR:-$PWD}}"
: "${CONTEXT_ENGINE_ENDPOINT:?CONTEXT_ENGINE_ENDPOINT must be set}"

exec engineering-intelligence bootstrap \
  --repo "$REPOSITORY" \
  --publish \
  --endpoint "$CONTEXT_ENGINE_ENDPOINT" \
  --hmac-key-id "${CONTEXT_ENGINE_KEY_ID:-}" \
  --hmac-secret "${CONTEXT_ENGINE_HMAC_SECRET:-}"
