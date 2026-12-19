#!/bin/sh
# Render deploy/k8s/base/stack.yaml from the pilot Compose stack
# (tools/deploy/k8s_render.py). --check fails when the committed file is stale.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
mode=${1:-}
case "$mode" in ''|--check) ;; *) echo "usage: render.sh [--check]" >&2; exit 64 ;; esac
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# The profile staging-mail is what LEONAID_STAGING_MAILPIT=true selects.
docker compose \
  --project-name leonaid-staging \
  --project-directory "$root/infra/compose" \
  --env-file "$root/deploy/k8s/edge.env" \
  --file "$root/infra/compose/compose.yml" \
  --file "$root/infra/pilot/compose.yml" \
  --profile staging-mail \
  --profile emdash \
  config --format json >"$work/config.json"
# Bind-mount sources are absolute host paths; the renderer maps them back
# into the repository it gets as ROOT.
python3 "$root/tools/deploy/k8s_render.py" "$work/config.json" "$root" \
  "$root/deploy/k8s/base/stack.yaml" $mode
