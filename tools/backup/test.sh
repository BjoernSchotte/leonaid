#!/bin/sh
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/tools/testing/owned_teardown.sh"
. "$root/infra/locks/images.env"

suffix="$(printf %s "$root" | cksum | cut -d ' ' -f 1)-$$"
source_project=${LEONAID_BACKUP_TEST_SOURCE_PROJECT:-leonaid-poc112-source}-$suffix
target_project=${LEONAID_BACKUP_TEST_TARGET_PROJECT:-leonaid-restore-poc112}-$suffix
# A second target that only runs the TLS step of a plain restore (N2).
plain_project="${target_project}-plain"
source_owned=false
target_owned=false
source_http_port=${LEONAID_BACKUP_TEST_SOURCE_PORT:-18122}
source_https_port=${LEONAID_BACKUP_TEST_SOURCE_HTTPS_PORT:-18482}
target_http_port=${LEONAID_BACKUP_TEST_TARGET_PORT:-18123}
target_https_port=${LEONAID_BACKUP_TEST_TARGET_HTTPS_PORT:-18483}
compose_file="$root/infra/compose/compose.yml"
env_file="$root/.env.local"
mkdir -p "$root/.artifacts"
proof=$(mktemp -d "$root/.artifacts/backup-regression.XXXXXX")
chmod 700 "$proof"
source_isolation="$proof/source.yml"
target_isolation="$proof/target.yml"
repository="$proof/repository"
password_file="$proof/restic-password"
artifact_directory="$root/.artifacts/poc112"
integration_key=""
twenty_password=""

source_compose() {
  LEONAID_HTTP_PORT="$source_http_port" \
    LEONAID_HTTPS_PORT="$source_https_port" \
    TWENTY_INTEGRATION_API_KEY="$integration_key" \
    docker compose \
      --project-name "$source_project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$source_isolation" \
      "$@"
}

target_compose() {
  LEONAID_HTTP_PORT="$target_http_port" \
    LEONAID_HTTPS_PORT="$target_https_port" \
    TWENTY_INTEGRATION_API_KEY="$integration_key" \
    docker compose \
      --project-name "$target_project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$target_isolation" \
      "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "backup-test: diagnostics for the failed owned services:" >&2
    if [ "$source_owned" = true ]; then
      source_compose ps --all >&2 || true
      source_compose logs --no-color --tail=240 api core-postgres rustfs twenty-postgres twenty-server proxy >&2 || true
    fi
    if [ "$target_owned" = true ]; then
      target_compose ps --all >&2 || true
      target_compose logs --no-color --tail=240 api core-postgres rustfs twenty-postgres twenty-server proxy >&2 || true
    fi
  fi
  # The pilot certificate volume is not part of the dev compose file.
  docker volume rm -f "${source_project}_caddy-data" "${target_project}_caddy-data" \
    "${plain_project}_caddy-data" >/dev/null 2>&1 || true
  if [ "$source_owned" = true ]; then
    if ! source_compose --profile '*' down --volumes --remove-orphans >/dev/null 2>&1; then status=1; fi
    if ! verify_owned_project_removed "$source_project"; then status=1; fi
  fi
  if [ "$target_owned" = true ]; then
    if [ "${LEONAID_BACKUP_KEEP:-false}" != "true" ] || [ "$status" -ne 0 ]; then
      if ! target_compose --profile '*' down --volumes --remove-orphans >/dev/null 2>&1; then status=1; fi
      if ! verify_owned_project_removed "$target_project"; then status=1; fi
    else
      echo "backup-test: Owned restore project retained without host ports: $target_project"
    fi
  fi
  if [ "$status" -eq 0 ] && [ "$source_owned" = true ] && [ "${LEONAID_BACKUP_KEEP:-false}" != "true" ]; then
    echo "test-isolation: $source_project and $target_project passed and owned resources were removed"
  fi
  rm -rf "$proof"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

[ -f "$env_file" ] || {
  echo "backup-test: ERROR: .env.local missing; run ./leonaid bootstrap first" >&2
  exit 1
}
# Check both resource identities before acquiring either one.
for checked_project in "$source_project" "$target_project"; do
  existing=$(docker ps -aq --filter "label=com.docker.compose.project=$checked_project")
  [ -z "$existing" ]
  existing=$(docker volume ls -q --filter "label=com.docker.compose.project=$checked_project")
  [ -z "$existing" ]
  existing=$(docker network ls -q --filter "label=com.docker.compose.project=$checked_project")
  [ -z "$existing" ]
done
python3 "$root/tools/surveys/network_override.py" "$source_isolation"
source_owned=true
source_compose --profile '*' config --format json | python3 "$root/tools/testing/reserve_compose_networks.py" "$source_project" "$source_isolation"
docker run --rm --network none --volume "$root:/workspace:ro" --workdir /workspace \
  "$PYTHON_IMAGE" python tools/backup/resume_test.py
docker run --rm \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  python tools/backup/manifest_test.py
twenty_password=$(sed -n 's/^TWENTY_POSTGRES_PASSWORD=//p' "$env_file" | tail -n 1)
[ -n "$twenty_password" ] || {
  echo "backup-test: ERROR: TWENTY_POSTGRES_PASSWORD missing" >&2
  exit 1
}

mkdir -p "$repository"
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$proof:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import secrets,pathlib
pathlib.Path("/proof/restic-password").write_text(secrets.token_urlsafe(48)+"\n")'
chmod 600 "$password_file"

build_shared_images_as source_compose "$source_project" api public pwa web
source_compose --profile dev-mail up --detach --wait --wait-timeout 420 \
  core-postgres rustfs mailpit twenty-server twenty-worker
source_compose run --rm --no-deps \
  --user "$(id -u):$(id -g)" \
  --env-from-file "$env_file" \
  --env PYTHONPATH=/repo:/workspace/src \
  --volume "$root:/repo:ro" \
  --volume "$proof:/proof" \
  --workdir /repo \
  --entrypoint python \
  api tools/twenty/provision.py apply \
  --token-output /proof/integration.env
integration_key=$(sed -n 's/^TWENTY_INTEGRATION_API_KEY=//p' \
  "$proof/integration.env")
[ "${#integration_key}" -ge 32 ] || {
  echo "backup-test: ERROR: restricted Twenty key missing" >&2
  exit 1
}
source_compose up --detach --wait --wait-timeout 420 api

/bin/sh "$root/tools/typst/render_golden.sh" \
  "$root" "$proof/pdfs" "${source_project}-api"
source_compose --profile dev-mail run --rm --user "$(id -u):$(id -g)" --no-deps \
  --env-from-file "$env_file" \
  --volume "$root:/repo:ro" \
  --volume "$proof/pdfs:/proof/pdfs:ro" \
  --entrypoint python \
  api /repo/tools/seed/golden.py seed \
  /repo/tests/fixtures/golden/v1 \
  /proof/pdfs
source_compose run --rm --user "$(id -u):$(id -g)" --no-deps \
  --env-from-file "$env_file" \
  --env API_BASE_URL=http://api:8000 \
  --env PYTHONPATH=/repo:/workspace/src \
  --volume "$root:/repo:ro" \
  --workdir /repo \
  --entrypoint python \
  api tools/dashboard/contract.py

source_compose stop \
  proxy api worker public pwa web twenty-worker twenty-server \
  >/dev/null
source_compose run --rm --user "$(id -u):$(id -g)" --no-deps \
  --env-from-file "$env_file" \
  --env "TWENTY_DATABASE_URL=postgresql://twenty:${twenty_password}@twenty-postgres:5432/default" \
  --env PYTHONPATH=/repo:/workspace/src \
  --volume "$root:/repo:ro" \
  --volume "$proof:/proof" \
  --volume "${source_project}_twenty-server-data:/twenty-storage:ro" \
  --workdir /repo \
  --entrypoint python \
  api tools/backup/inventory.py capture \
  --output /proof/before.json \
  --twenty-storage /twenty-storage

# A pilot proxy keeps its certificates in caddy-data; the backup must carry
# them to the restored target (specs/multi-domain §10.1).
docker volume create \
  --label "com.docker.compose.project=$source_project" \
  --label "com.docker.compose.volume=caddy-data" \
  "${source_project}_caddy-data" >/dev/null
docker run --rm --network none -v "${source_project}_caddy-data:/data" "$ALPINE_IMAGE" \
  sh -c 'mkdir -p /data/caddy/certificates/acme && printf proof-certificate >/data/caddy/certificates/acme/app.leonaid.invalid.crt'

recovery_checkpoint=$(date +%s)
LEONAID_COMPOSE_PROJECT="$source_project" \
  LEONAID_BACKUP_COMPOSE_OVERLAY="$source_isolation" \
  LEONAID_HTTP_PORT="$source_http_port" \
  LEONAID_HTTPS_PORT="$source_https_port" \
  TWENTY_INTEGRATION_API_KEY="$integration_key" \
  LEONAID_BACKUP_REPOSITORY="$repository" \
  LEONAID_BACKUP_PASSWORD_FILE="$password_file" \
  LEONAID_BACKUP_ALLOW_LOCAL_TEST=true \
  /bin/sh "$root/tools/backup/backup.sh" "$root"
backup_finished=$(date +%s)

docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$proof:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import pathlib
pathlib.Path("/proof/wrong-password").write_text("wrong-password-that-is-long-enough\n")'
chmod 600 "$proof/wrong-password"
if docker run --rm \
  -e RESTIC_REPOSITORY=/repository \
  -e RESTIC_PASSWORD_FILE=/run/secrets/password \
  -v "$repository:/repository:ro" \
  -v "$proof/wrong-password:/run/secrets/password:ro" \
  "$RESTIC_IMAGE" snapshots >/dev/null 2>&1; then
  echo "backup-test: ERROR: wrong Restic password was accepted" >&2
  exit 1
fi
if docker run --rm \
  -v "$repository:/repository:ro" \
  "$ALPINE_IMAGE" \
  grep -R -a -F "Lions Club LeonAid Golden" /repository >/dev/null 2>&1; then
  echo "backup-test: ERROR: plaintext from golden data found in the repository" >&2
  exit 1
fi
if docker run --rm \
  -v "$root:/workspace:ro" \
  -v "$password_file:/run/secrets/password:ro" \
  "$PYTHON_IMAGE" \
  python /workspace/tools/backup/safety.py backup \
  --project leonaid \
  --repository "$repository" \
  --password-file /run/secrets/password >/dev/null 2>&1; then
  echo "backup-test: ERROR: production accepts a local backup target" >&2
  exit 1
fi
if docker run --rm \
  -v "$root:/workspace:ro" \
  -v "$password_file:/run/secrets/password:ro" \
  "$PYTHON_IMAGE" \
  python /workspace/tools/backup/safety.py restore \
  --source-project "$source_project" \
  --target-project "$target_project" \
  --repository "$repository" \
  --password-file /run/secrets/password \
  --confirm RESTORE:irgendwo \
  --allow-local-test >/dev/null 2>&1; then
  echo "backup-test: ERROR: ambiguous restore confirmation was accepted" >&2
  exit 1
fi

. "$root/tools/backup/survey-recovery-fixture.sh"
prepare_survey_recovery_fixture source_compose "$proof"
source_compose --profile '*' down --volumes --remove-orphans
# Not part of the dev compose file, so `down --volumes` leaves it.
docker volume rm "${source_project}_caddy-data" >/dev/null
verify_owned_project_removed "$source_project"
python3 "$root/tools/surveys/network_override.py" "$target_isolation"
target_owned=true
restore_started=$(date +%s)
LEONAID_HTTP_PORT="$target_http_port" \
  LEONAID_HTTPS_PORT="$target_https_port" \
  TWENTY_INTEGRATION_API_KEY="$integration_key" \
  LEONAID_BACKUP_SOURCE_PROJECT="$source_project" \
  LEONAID_RESTORE_PROJECT="$target_project" \
  LEONAID_RESTORE_CONFIRM="RESTORE:$target_project" \
  LEONAID_BACKUP_REPOSITORY="$repository" \
  LEONAID_BACKUP_PASSWORD_FILE="$password_file" \
  LEONAID_BACKUP_ALLOW_LOCAL_TEST=true \
  LEONAID_RESTORE_START_APP=false \
  LEONAID_RESTORE_RESERVE_TEST_NETWORKS=true \
  LEONAID_RESTORE_COMPOSE_OVERLAY="$target_isolation" \
  LEONAID_RESTORE_STATE_FILE="$proof/restore-state.json" \
  LEONAID_RESTORE_TLS_STATE=true \
  /bin/sh "$root/tools/backup/restore.sh" "$root"

certificate=$(docker run --rm --network none \
  -v "${target_project}_caddy-data:/data:ro" "$ALPINE_IMAGE" \
  cat /data/caddy/certificates/acme/app.leonaid.invalid.crt)
[ "$certificate" = proof-certificate ] || {
  echo "backup-test: ERROR: caddy-data was not restored" >&2
  exit 1
}
echo "backup-test: caddy-data (certificates of every host) restored"

# A plain restore (no --with-tls-state) takes no production TLS keys: the
# same archive, the same restore step, and the target gets no caddy-data.
mkdir -p "$proof/tls-root"
# host-write-user: root reads the volume, then hands the archive to the host user
docker run --rm --network none \
  -v "${target_project}_caddy-data:/data:ro" \
  -v "$proof/tls-root:/out" "$ALPINE_IMAGE" \
  sh -ec "tar -C /data -cf /out/caddy-data.tar . && chown $(id -u):$(id -g) /out/caddy-data.tar"
. "$root/tools/backup/restore-tls-state.sh"
plain_output=$(export LEONAID_RESTORE_TLS_STATE=false; restore_tls_state "$proof/tls-root" "$plain_project")
case "$plain_output" in
  *"TLS certificates of the source not restored"*) ;;
  *)
    echo "backup-test: ERROR: a plain restore did not report the skipped TLS state" >&2
    exit 1
    ;;
esac
if docker volume inspect "${plain_project}_caddy-data" >/dev/null 2>&1; then
  echo "backup-test: ERROR: a plain restore created caddy-data" >&2
  exit 1
fi
if (unset LEONAID_RESTORE_TLS_STATE; restore_tls_state "$proof/tls-root" "$plain_project" >/dev/null) &&
  docker volume inspect "${plain_project}_caddy-data" >/dev/null 2>&1; then
  echo "backup-test: ERROR: the default restore took the TLS state" >&2
  exit 1
fi
if (export LEONAID_RESTORE_TLS_STATE=yes; restore_tls_state "$proof/tls-root" "$plain_project" 2>/dev/null); then
  echo "backup-test: ERROR: an unknown LEONAID_RESTORE_TLS_STATE was accepted" >&2
  exit 1
fi
echo "backup-test: a plain restore leaves the production TLS state behind"

build_shared_images_as target_compose "$target_project" api public pwa web
target_compose run --rm --user "$(id -u):$(id -g)" --no-deps \
  --env-from-file "$env_file" \
  --env "TWENTY_DATABASE_URL=postgresql://twenty:${twenty_password}@twenty-postgres:5432/default" \
  --env PYTHONPATH=/repo:/workspace/src \
  --volume "$root:/repo:ro" \
  --volume "$proof:/proof" \
  --volume "${target_project}_twenty-server-data:/twenty-storage:ro" \
  --workdir /repo \
  --entrypoint python \
  api tools/backup/inventory.py capture \
  --output /proof/after.json \
  --twenty-storage /twenty-storage
target_compose run --rm --user "$(id -u):$(id -g)" --no-deps \
  --volume "$root:/repo:ro" \
  --volume "$proof:/proof:ro" \
  --workdir /repo \
  --entrypoint python \
  api tools/backup/inventory.py compare \
  --before /proof/before.json \
  --after /proof/after.json

target_compose --profile dev-mail up --detach --wait --wait-timeout 420
target_compose --profile dev-mail run --rm --user "$(id -u):$(id -g)" --no-deps \
  --env-from-file "$env_file" \
  --volume "$root:/repo:ro" \
  --volume "$proof:/proof" \
  --entrypoint python \
  api /repo/tools/seed/golden.py snapshot \
  /repo/tests/fixtures/golden/v1 \
  --output /proof/restored-golden.json
docker run --rm \
  -v "$root:/workspace:ro" \
  -v "$proof:/proof:ro" \
  "$PYTHON_IMAGE" \
  python /workspace/tools/seed/verify_snapshot.py golden \
  /proof/restored-golden.json \
  /workspace/tests/fixtures/golden/v1

docker run --rm \
  --network "${target_project}_edge" \
  --env CI=1 \
  --env HOME=/tmp \
  --env LEONAID_E2E_BASE_URL=https://proxy:8443 \
  --env LEONAID_E2E_ARTIFACT_DIR=/proof \
  --env KLARA_SESSION=poc101-10000000-0000-4000-8000-000000000002-server-session-token-value \
  --volume "$root:/workspace:ro" \
  --volume "$proof:/proof" \
  --workdir /workspace \
  --user "$(id -u):$(id -g)" \
  "$PLAYWRIGHT_IMAGE" \
  node_modules/.bin/playwright test \
  tests/e2e/backup_restore.spec.mjs \
  --browser=chromium \
  --output=/proof/test-results \
  --trace=retain-on-failure \
  --reporter=line

restore_verified=$(date +%s)
rpo_seconds=$((backup_finished - recovery_checkpoint))
rto_seconds=$((restore_verified - restore_started))
[ "$rpo_seconds" -le 86400 ] || {
  echo "backup-test: ERROR: RPO target of 24 hours missed" >&2
  exit 1
}
[ "$rto_seconds" -le 7200 ] || {
  echo "backup-test: ERROR: RTO target of 2 hours missed" >&2
  exit 1
}
docker run --rm --user "$(id -u):$(id -g)" \
  -e "RPO_SECONDS=$rpo_seconds" \
  -e "RTO_SECONDS=$rto_seconds" \
  -v "$proof:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import json,os,pathlib
pathlib.Path("/proof/recovery-report.json").write_text(json.dumps({
  "schemaVersion":1,
  "rpoTargetSeconds":86400,
  "rpoMeasuredSeconds":int(os.environ["RPO_SECONDS"]),
  "rtoTargetSeconds":7200,
  "rtoMeasuredSeconds":int(os.environ["RTO_SECONDS"]),
  "result":"passed",
},sort_keys=True,indent=2)+"\n")'

mkdir -p "$artifact_directory"
cp "$proof/backup-restored-admin.png" \
  "$proof/recovery-report.json" \
  "$proof/before.json" \
  "$proof/after.json" \
  "$artifact_directory/"

echo "backup-test: OK: encrypted external target contract, full"
echo "backup-test:     fresh-volume restore, PDF SHAs, sessions, audit,"
echo "backup-test:     outbox, Twenty and RPO=$rpo_seconds s/RTO=$rto_seconds s proven"
