#!/bin/sh
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/tools/testing/owned_teardown.sh"
. "$root/infra/locks/images.env"

suffix="$(printf %s "$root" | cksum | cut -d ' ' -f 1)-$$"
source_project=${LEONAID_UPGRADE_TEST_PROJECT:-leonaid-poc113-upgrade}-$suffix
rollback_project=${LEONAID_UPGRADE_ROLLBACK_PROJECT:-leonaid-restore-poc113-rollback}-$suffix
source_owned=false
rollback_owned=false
restore_generation=0
# CI runs the three parts on a runner each, every one from its own fresh
# source installation; without a part one installation serves all of them.
part=${LEONAID_UPGRADE_PART:-all}
case "$part" in
  all | upgrade | failure | rollback) ;;
  *) echo "upgrade-test: ERROR: unknown part: $part" >&2; exit 64 ;;
esac
runs() { [ "$part" = all ] || [ "$part" = "$1" ]; }
source_http_port=${LEONAID_UPGRADE_TEST_PORT:-18133}
source_https_port=${LEONAID_UPGRADE_TEST_HTTPS_PORT:-18493}
rollback_http_port=${LEONAID_UPGRADE_ROLLBACK_PORT:-18134}
rollback_https_port=${LEONAID_UPGRADE_ROLLBACK_HTTPS_PORT:-18494}
compose_file="$root/infra/compose/compose.yml"
source_overlay="$root/infra/upgrade/compose.source.yml"
rollback_network_template="$root/infra/upgrade/compose.rollback-network.yml"
env_file="$root/.env.local"
mkdir -p "$root/.artifacts"
proof=$(mktemp -d "$root/.artifacts/upgrade-regression.XXXXXX")
chmod 700 "$proof"
source_isolation="$proof/source.yml"
rollback_network_overlay="$proof/rollback.yml"
repository="$proof/repository"
password_file="$proof/restic-password"
artifact_directory=${LEONAID_UPGRADE_ARTIFACT_DIR:-"$root/.artifacts/poc113"}
integration_key=""
release_commit=$(git -C "$root" rev-parse HEAD)
release_v1="$proof/release-v1.json"
release_v2="$proof/release-v2.json"

source_old() {
  LEONAID_HTTP_PORT="$source_http_port" \
    LEONAID_HTTPS_PORT="$source_https_port" \
    TWENTY_INTEGRATION_API_KEY="$integration_key" \
    docker compose \
      --project-name "$source_project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$source_overlay" \
      --file "$source_isolation" \
      "$@"
}

source_target() {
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

rollback_old() {
  LEONAID_HTTP_PORT="$rollback_http_port" \
    LEONAID_HTTPS_PORT="$rollback_https_port" \
    TWENTY_INTEGRATION_API_KEY="$integration_key" \
    docker compose \
      --project-name "$rollback_project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$source_overlay" \
      --file "$rollback_network_overlay" \
      "$@"
}

rollback_target() {
  LEONAID_HTTP_PORT="$rollback_http_port" \
    LEONAID_HTTPS_PORT="$rollback_https_port" \
    TWENTY_INTEGRATION_API_KEY="$integration_key" \
    docker compose \
      --project-name "$rollback_project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$rollback_network_overlay" \
      "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    if [ "$source_owned" = true ] || [ "$rollback_owned" = true ]; then
      mkdir -p "$artifact_directory/failures"
      cp "$proof"/twenty-*.log "$artifact_directory/failures/" >/dev/null 2>&1 || true
    fi
    echo "upgrade-test: diagnostics for the failed owned services:" >&2
    if [ "$source_owned" = true ]; then
      source_target ps --all >&2 || true
      source_target logs --no-color --tail=240 api core-postgres rustfs twenty-postgres twenty-server proxy >&2 || true
    fi
    if [ "$rollback_owned" = true ]; then
      rollback_target ps --all >&2 || true
      rollback_target logs --no-color --tail=240 api core-postgres rustfs twenty-postgres twenty-server proxy >&2 || true
    fi
  fi
  # A CI runner is deleted after the job; nobody uses what is removed here. The
  # part upgrade still proves that the teardown leaves nothing behind.
  if [ "${LEONAID_DISCARDED_HOST:-}" = 1 ] && ! runs upgrade; then
    rm -rf "$proof"
    exit "$status"
  fi
  if [ "$rollback_owned" = true ]; then
    if ! rollback_target --profile '*' down --volumes --remove-orphans >/dev/null 2>&1; then status=1; fi
    if ! verify_owned_project_removed "$rollback_project"; then status=1; fi
  fi
  if [ "$source_owned" = true ]; then
    if [ "${LEONAID_UPGRADE_KEEP:-false}" != "true" ] || [ "$status" -ne 0 ]; then
      if ! source_target --profile '*' down --volumes --remove-orphans >/dev/null 2>&1; then status=1; fi
      if ! verify_owned_project_removed "$source_project"; then status=1; fi
    else
      echo "upgrade-test: Owned source project retained stopped without host ports: $source_project"
    fi
  fi
  if [ "$status" -eq 0 ] && [ "$source_owned" = true ] && [ "${LEONAID_UPGRADE_KEEP:-false}" != "true" ]; then
    echo "test-isolation: $source_project and $rollback_project passed and owned resources were removed"
  fi
  rm -rf "$proof"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

fail() {
  echo "upgrade-test: ERROR: $*" >&2
  exit 1
}

[ -f "$env_file" ] || fail ".env.local missing; run ./leonaid bootstrap first"

verify_image() {
  container=$1
  expected=$2
  actual=$(docker inspect --format '{{ .Config.Image }}' "$container")
  [ "$actual" = "$expected" ] ||
    fail "$container runs $actual instead of $expected"
}

create_release_manifest() {
  release_id=$1
  version=$2
  twenty_image=$3
  rustfs_image=$4
  queue_image=$5
  postgres_image=$6
  output=$7
  images="$proof/images-$release_id.json"
  api_id=$(docker image inspect --format '{{.Id}}' "${source_project}-api:latest")
  web_id=$(docker image inspect --format '{{.Id}}' "${source_project}-web:latest")
  pwa_id=$(docker image inspect --format '{{.Id}}' "${source_project}-pwa:latest")
  public_id=$(docker image inspect --format '{{.Id}}' "${source_project}-public:latest")
  proxy_id=$(docker image inspect --format '{{.Id}}' "${source_project}-proxy:latest")
  survey_validator_id=$(docker image inspect --format '{{.Id}}' "${source_project}-survey-validator:latest")
  docker run --rm \
    --user "$(id -u):$(id -g)" \
    --env "API_IMAGE=$api_id" \
    --env "WEB_IMAGE=$web_id" \
    --env "PWA_IMAGE=$pwa_id" \
    --env "PUBLIC_IMAGE=$public_id" \
    --env "SURVEY_VALIDATOR_IMAGE=$survey_validator_id" \
    --env "TWENTY_RELEASE_IMAGE=$twenty_image" \
    --env "RUSTFS_RELEASE_IMAGE=$rustfs_image" \
    --env "POSTGRES_RELEASE_IMAGE=$postgres_image" \
    --env "REDIS_RELEASE_IMAGE=$queue_image" \
    --env "CADDY_RELEASE_IMAGE=$proxy_id" \
    --env "IMAGE_OUTPUT=/proof/$(basename "$images")" \
    --volume "$proof:/proof" \
    "$PYTHON_IMAGE" \
    python -c 'import json,os,pathlib
pathlib.Path(os.environ["IMAGE_OUTPUT"]).write_text(json.dumps({
  "api":os.environ["API_IMAGE"],
  "worker":os.environ["API_IMAGE"],
  "web":os.environ["WEB_IMAGE"],
  "pwa":os.environ["PWA_IMAGE"],
  "public":os.environ["PUBLIC_IMAGE"],
  "survey-validator":os.environ["SURVEY_VALIDATOR_IMAGE"],
  "twenty-server":os.environ["TWENTY_RELEASE_IMAGE"],
  "twenty-worker":os.environ["TWENTY_RELEASE_IMAGE"],
  "rustfs":os.environ["RUSTFS_RELEASE_IMAGE"],
  "core-postgres":os.environ["POSTGRES_RELEASE_IMAGE"],
  "twenty-postgres":os.environ["POSTGRES_RELEASE_IMAGE"],
  "twenty-redis":os.environ["REDIS_RELEASE_IMAGE"],
  "proxy":os.environ["CADDY_RELEASE_IMAGE"]
},sort_keys=True)+"\n",encoding="utf-8")'
  docker run --rm \
    --user "$(id -u):$(id -g)" \
    --env PYTHONPATH=/workspace \
    --volume "$root:/workspace:ro" \
    --volume "$proof:/proof" \
    --workdir /workspace \
    "$PYTHON_IMAGE" \
    python tools/pilot_release/manifest.py create \
      --root /workspace \
      --release-id "$release_id" \
      --version "$version" \
      --git-commit "$release_commit" \
      --deployment-mode test \
      --images "/proof/$(basename "$images")" \
      --output "/proof/$(basename "$output")"
}

run_plan_gate() {
  docker run --rm \
    -v "$root:/workspace:ro" \
    -w /workspace \
    "$PYTHON_IMAGE" \
    python tools/upgrade/validate_plan.py \
    infra/upgrade/compatibility-matrix.json \
    infra/locks/external-systems.lock
  cp "$root/infra/upgrade/compatibility-matrix.json" "$proof/invalid-matrix.json"
  docker run --rm \
    --user "$(id -u):$(id -g)" \
    -v "$proof:/proof" \
    "$PYTHON_IMAGE" \
    python -c 'import json,pathlib
p=pathlib.Path("/proof/invalid-matrix.json")
v=json.loads(p.read_text())
v["components"][0]["releaseNotes"]=[]
p.write_text(json.dumps(v))'
  if docker run --rm \
    -v "$root:/workspace:ro" \
    -v "$proof:/proof:ro" \
    -w /workspace \
    "$PYTHON_IMAGE" \
    python tools/upgrade/validate_plan.py \
    /proof/invalid-matrix.json \
    infra/locks/external-systems.lock >/dev/null 2>&1; then
    fail "upgrade plan without release notes was accepted"
  fi
}

run_dashboard_contract() {
  mode=$1
  case "$mode" in
    source) runner=source_target ;;
    rollback) runner=rollback_target ;;
    *) fail "unknown contract mode: $mode" ;;
  esac
  $runner run --rm --user "$(id -u):$(id -g)" --no-deps \
    --env-from-file "$env_file" \
    --env API_BASE_URL=http://api:8000 \
    --env PYTHONPATH=/repo:/workspace/src \
    --volume "$root:/repo:ro" \
    --workdir /repo \
    --entrypoint python \
    api tools/dashboard/contract.py
  $runner run --rm --user "$(id -u):$(id -g)" --no-deps \
    --env-from-file "$env_file" \
    --env PYTHONPATH=/repo:/workspace/src \
    --volume "$root:/repo:ro" \
    --workdir /repo \
    --entrypoint python \
    api tools/upgrade/survey_contract.py
}

run_maintenance_contract() {
  mode=$1
  state=$2
  case "$mode" in
    source) runner=source_target ;;
    rollback) runner=rollback_target ;;
    *) fail "unknown maintenance mode: $mode" ;;
  esac
  $runner run --rm --user "$(id -u):$(id -g)" --no-deps \
    --env-from-file "$env_file" \
    --env API_BASE_URL=http://api:8000 \
    --env PYTHONPATH=/repo:/workspace/src \
    --volume "$root:/repo:ro" \
    --workdir /repo \
    --entrypoint python \
    api tools/upgrade/contract.py "$state"
}

run_twenty_upgrade() {
  mode=$1
  label=$2
  case "$mode" in
    source) runner=source_target ;;
    rollback) runner=rollback_target ;;
    *) fail "unknown Twenty upgrade mode: $mode" ;;
  esac
  # Twenty's supported entrypoint establishes any instance-level schema
  # prerequisites before it invokes the workspace upgrade. Let that bootstrap
  # finish once. The source installation then repeats the documented upgrade
  # command with a strict exit code instead of accepting the entrypoint's
  # warning-and-continue behavior; its clone holds the same data.
  $runner up --detach --force-recreate --wait --wait-timeout 420 \
    twenty-server
  if $runner logs --no-color twenty-server \
    | grep -F "Warning: Upgrade completed with errors" >/dev/null; then
    fail "Twenty entrypoint reports a failed upgrade run: $label"
  fi
  if [ "$mode" = source ]; then
    $runner stop twenty-server
    if ! $runner run --rm --no-deps \
      --entrypoint yarn \
      twenty-server command:prod run-instance-commands \
      >"$proof/twenty-instance-upgrade-$label.log" 2>&1; then
      tail -n 120 "$proof/twenty-instance-upgrade-$label.log" >&2
      fail "Twenty instance upgrade failed: $label"
    fi
    if ! $runner run --rm --no-deps \
      --entrypoint yarn \
      twenty-server command:prod upgrade --disable-database-pause \
      >"$proof/twenty-upgrade-$label.log" 2>&1; then
      tail -n 120 "$proof/twenty-upgrade-$label.log" >&2
      fail "Twenty upgrade command failed: $label"
    fi
    $runner up --detach --force-recreate --wait --wait-timeout 420 \
      twenty-server twenty-worker
  else
    $runner up --detach --wait --wait-timeout 420 twenty-worker
  fi
  # Exactly two of three columns: role.canAccessAllInboxChannels (2.76) and
  # workspace.isOAuthClientInstallRestricted (2.77) exist, view.visibility
  # (dropped in 2.65) not.
  $runner exec -T twenty-postgres psql \
    --username "${TWENTY_POSTGRES_USER:-twenty}" \
    --dbname "${TWENTY_POSTGRES_DB:-default}" \
    --tuples-only \
    --no-align \
    --command "SELECT count(*) FROM information_schema.columns WHERE table_schema='core' AND ((table_name='role' AND column_name='canAccessAllInboxChannels') OR (table_name='workspace' AND column_name='isOAuthClientInstallRestricted') OR (table_name='view' AND column_name='visibility'))" \
    | grep -Fx "2" >/dev/null ||
    fail "Twenty target schema missing after upgrade command: $label"
  echo "upgrade-test: Twenty upgrade command and target schema OK: $label"
  # ./leonaid upgrade applies the declaration to the migrated CRM next. Drift
  # here would stop a production upgrade in maintenance mode.
  $runner run --rm --no-deps \
    --user "$(id -u):$(id -g)" \
    --env-from-file "$env_file" \
    --env PYTHONPATH=/repo:/workspace/src \
    --volume "$root:/repo:ro" \
    --workdir /repo \
    --entrypoint python \
    api tools/twenty/provision.py apply ||
    fail "the CRM declaration does not apply to the upgraded Twenty: $label"
  echo "upgrade-test: CRM declaration applied to the upgraded Twenty: $label"
}

snapshot_and_verify() {
  mode=$1
  name=$2
  expectation=$3
  case "$mode" in
    source) runner=source_target ;;
    rollback) runner=rollback_target ;;
    *) fail "unknown snapshot mode: $mode" ;;
  esac
  $runner --profile dev-mail run --rm --user "$(id -u):$(id -g)" --no-deps \
    --env-from-file "$env_file" \
    --volume "$root:/repo:ro" \
    --volume "$proof:/proof" \
    --entrypoint python \
    api /repo/tools/seed/golden.py snapshot \
    /repo/tests/fixtures/golden/v1 \
    --output "/proof/$name.json"
  docker run --rm \
    -v "$root:/workspace:ro" \
    -v "$proof:/proof:ro" \
    "$PYTHON_IMAGE" \
    python /workspace/tools/seed/verify_snapshot.py "$expectation" \
    "/proof/$name.json" \
    /workspace/tests/fixtures/golden/v1
}

# Hash every object version in RustFS; used around the RustFS image swap.
object_inventory() {
  runner=$1
  name=$2
  $runner run --rm --user "$(id -u):$(id -g)" --no-deps \
    --env-from-file "$env_file" \
    --volume "$root:/repo:ro" \
    --volume "$proof:/proof" \
    --entrypoint python \
    api /repo/tools/upgrade/object_inventory.py "/proof/$name.json"
}

require_same_objects() {
  before=$1
  after=$2
  if ! cmp -s "$proof/$before.json" "$proof/$after.json"; then
    diff -u "$proof/$before.json" "$proof/$after.json" >&2 || true
    fail "RustFS upgrade changed stored object versions or bytes"
  fi
  echo "upgrade-test: RustFS upgrade preserved every object version and SHA-256"
}

run_e2e() {
  project=$1
  phase=$2
  case "$phase" in
    before)
      expected_order_count=6
      expected_quantity="25 Boxen · 600 Stück"
      expected_invoiced="504,00 €"
      expected_outstanding="360,00 €"
      ;;
    after|rollback)
      expected_order_count=12
      expected_quantity="34 Boxen · 816 Stück"
      expected_invoiced="720,00 €"
      expected_outstanding="360,00 €"
      ;;
    *) fail "unknown browser smoke phase: $phase" ;;
  esac
  docker run --rm \
    --network "${project}_edge" \
    --env CI=1 \
    --env HOME=/tmp \
    --env LEONAID_E2E_BASE_URL=https://proxy:8443 \
    --env LEONAID_E2E_ARTIFACT_DIR=/proof \
    --env "LEONAID_UPGRADE_PHASE=$phase" \
    --env "LEONAID_UPGRADE_EXPECTED_ORDER_COUNT=$expected_order_count" \
    --env "LEONAID_UPGRADE_EXPECTED_QUANTITY=$expected_quantity" \
    --env "LEONAID_UPGRADE_EXPECTED_INVOICED=$expected_invoiced" \
    --env "LEONAID_UPGRADE_EXPECTED_OUTSTANDING=$expected_outstanding" \
    --env KLARA_SESSION=poc101-10000000-0000-4000-8000-000000000002-server-session-token-value \
    --volume "$root:/workspace:ro" \
    --volume "$proof:/proof" \
    --workdir /workspace \
    --user "$(id -u):$(id -g)" \
    "$PLAYWRIGHT_IMAGE" \
    node_modules/.bin/playwright test \
    tests/e2e/upgrade.spec.mjs \
    --browser=chromium \
    --output="/proof/test-results-$phase" \
    --trace=retain-on-failure \
    --reporter=line
  [ -s "$proof/upgrade-$phase.png" ] ||
    fail "browser evidence missing: upgrade-$phase.png"
}

run_full_golden_journey() {
  mode=$1
  project=$2
  phase=$3
  round_name=$4
  case "$mode" in
    source) runner=source_target ;;
    rollback) runner=rollback_target ;;
    *) fail "unknown golden journey mode: $mode" ;;
  esac
  artifact_path="journey-$phase"
  session_file="sessions-$phase.env"
  summary_file="journey-$phase.json"
  normalized_file="journey-$phase.normalized.json"
  mkdir -p "$proof/$artifact_path"

  $runner run --rm --no-deps \
    --user "$(id -u):$(id -g)" \
    --env-from-file "$env_file" \
    --env API_BASE_URL=http://api:8000 \
    --env MAIL_TEST_API_URL=http://mailpit:8025/mail \
    --env TWENTY_BASE_URL=http://twenty-server:3000 \
    --env TWENTY_INTEGRATION_API_KEY="$integration_key" \
    --env PYTHONPATH=/repo:/workspace/src \
    --volume "$root:/repo:ro" \
    --volume "$proof:/proof" \
    --workdir /repo \
    --entrypoint python \
    api tools/golden_journey/contract.py \
    prepare-sessions "$round_name" "/proof/$session_file"

  session_mode=$(stat -c '%a' "$proof/$session_file" 2>/dev/null || \
    stat -f '%Lp' "$proof/$session_file")
  [ "$session_mode" = "600" ] ||
    fail "golden journey session file is not mode 600: $phase"

  docker run --rm \
    --network "${project}_edge" \
    --env CI=1 \
    --env HOME=/tmp \
    --env LEONAID_E2E_BASE_URL=https://proxy:8443 \
    --env LEONAID_E2E_MAILPIT_URL=http://mailpit:8025/mail \
    --env LEONAID_E2E_ARTIFACT_DIR="/proof/$artifact_path" \
    --env LEONAID_GOLDEN_JOURNEY_ROUND="$round_name" \
    --env-file "$proof/$session_file" \
    --volume "$root:/workspace:ro" \
    --volume "$proof:/proof" \
    --workdir /workspace \
    --user "$(id -u):$(id -g)" \
    "$PLAYWRIGHT_IMAGE" \
    node_modules/.bin/playwright test \
    --config=tests/e2e/pwa.config.mjs \
    golden-journey.spec.mjs \
    --project=chromium-390 \
    --project=firefox-390 \
    --project=webkit-390 \
    --workers=3 \
    --output="/proof/results-journey-$phase" \
    --trace=retain-on-failure \
    --reporter=line

  $runner run --rm --no-deps \
    --user "$(id -u):$(id -g)" \
    --env-from-file "$env_file" \
    --env API_BASE_URL=http://api:8000 \
    --env MAIL_TEST_API_URL=http://mailpit:8025/mail \
    --env TWENTY_BASE_URL=http://twenty-server:3000 \
    --env TWENTY_INTEGRATION_API_KEY="$integration_key" \
    --env PYTHONPATH=/repo:/workspace/src \
    --volume "$root:/repo:ro" \
    --volume "$proof:/proof" \
    --workdir /repo \
    --entrypoint python \
    api tools/golden_journey/contract.py \
    verify "$round_name" "/proof/$artifact_path" \
    "/proof/$summary_file" "/proof/$normalized_file"

  $runner run --rm --no-deps \
    --env-from-file "$env_file" \
    --entrypoint python \
    api -c 'import httpx
response=httpx.delete("http://mailpit:8025/mail/api/v1/messages",timeout=20)
response.raise_for_status()'

  echo "upgrade-test: full golden journey OK: $phase ($round_name)"
}

# The old release ran Redis 7.4 (RDB format 12), which Valkey refuses to load.
# Prove that the old volume really has that format, then migrate it exactly
# like upgrade does: drain with the old containers and reset.
migrate_queue_store() {
  migrated_project=$1
  docker exec "${migrated_project}-twenty-redis-1" redis-cli SAVE >/dev/null
  header=$(docker run --rm --network none \
    --volume "${migrated_project}_twenty-redis-data:/data:ro" \
    "$ALPINE_IMAGE" head -c 9 /data/dump.rdb)
  [ "$header" = REDIS0012 ] ||
    fail "old queue volume of $migrated_project is not a Redis 7.4 RDB: $header"
  state=$(LEONAID_COMPOSE_PROJECT="$migrated_project" \
    /bin/sh "$root/infra/upgrade/twenty-queue-store.sh" status "$root")
  [ "$state" = legacy-redis ] ||
    fail "queue store of $migrated_project not detected as Redis 7.4: $state"
  if LEONAID_COMPOSE_PROJECT="$migrated_project" \
    /bin/sh "$root/infra/upgrade/twenty-queue-store.sh" require-current "$root" \
    >/dev/null 2>&1; then
    fail "pilot-deploy guard accepted the Redis 7.4 queue store"
  fi
  LEONAID_COMPOSE_PROJECT="$migrated_project" \
    /bin/sh "$root/infra/upgrade/twenty-queue-store.sh" migrate "$root"
  state=$(LEONAID_COMPOSE_PROJECT="$migrated_project" \
    /bin/sh "$root/infra/upgrade/twenty-queue-store.sh" status "$root")
  [ "$state" = empty ] ||
    fail "queue store of $migrated_project not reset: $state"
}

verify_valkey() {
  checked_project=$1
  container="${checked_project}-twenty-redis-1"
  verify_image "$container" "$VALKEY_IMAGE"
  docker exec "$container" valkey-cli INFO server | tr -d '\r' |
    grep -Fx server_name:valkey >/dev/null ||
    fail "$container does not run Valkey"
  [ "$(docker inspect --format '{{.RestartCount}}' "$container")" = 0 ] ||
    fail "$container restarted on the migrated volume"
  docker exec "$container" valkey-cli CONFIG GET maxmemory-policy | tr -d '\r' |
    grep -Fx noeviction >/dev/null ||
    fail "$container lost maxmemory-policy noeviction"
  if docker logs "${checked_project}-twenty-worker-1" 2>&1 |
    grep -i -e 'eviction policy' -e 'minimum redis version' >/dev/null; then
    fail "twenty-worker warns about the Valkey store"
  fi
  state=$(LEONAID_COMPOSE_PROJECT="$checked_project" \
    /bin/sh "$root/infra/upgrade/twenty-queue-store.sh" status "$root")
  [ "$state" = valkey ] || fail "queue store of $checked_project is $state"
  echo "upgrade-test: Redis 7.4 queue volume migrated; Valkey runs without restarts: $checked_project"
}

verify_postgres() {
  checked_project=$1
  expected_version=${POSTGRES_IMAGE#*:}
  expected_version=${expected_version%%-*}
  for service in core-postgres twenty-postgres; do
    container="${checked_project}-${service}-1"
    verify_image "$container" "$POSTGRES_IMAGE"
    [ "$(docker inspect --format '{{.RestartCount}}' "$container")" = 0 ] ||
      fail "$container restarted on the data directory of the previous release"
    actual_version=$(docker exec "$container" sh -c \
      'psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --tuples-only --no-align --command "SHOW server_version"' |
      tr -d '\r' | cut -d ' ' -f 1)
    [ "$actual_version" = "$expected_version" ] ||
      fail "$container serves PostgreSQL $actual_version instead of $expected_version"
    # A libc/ICU change between Alpine releases must not leave a database
    # whose recorded collation version differs from the runtime library.
    mismatched=$(docker exec "$container" sh -c \
      'psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --tuples-only --no-align --command "SELECT datname FROM pg_database WHERE datallowconn AND datcollversion IS DISTINCT FROM pg_database_collation_actual_version(oid)"' |
      tr -d '\r')
    [ -z "$mismatched" ] ||
      fail "$container reports collation version mismatches: $mismatched"
    if docker logs "$container" 2>&1 | grep -i 'collation version mismatch' >/dev/null; then
      fail "$container logs a collation version mismatch"
    fi
  done
  echo "upgrade-test: PostgreSQL $expected_version runs on the previous data directories: $checked_project"
}

restore_source_version() {
  verify_owned_project_removed "$rollback_project" --keep-images
  restore_generation=$((restore_generation + 1))
  python3 "$root/tools/surveys/network_override.py" "$rollback_network_overlay"
  python3 - "$rollback_network_template" "$rollback_network_overlay" <<'PY_OVERLAY'
from pathlib import Path
import sys
original = Path(sys.argv[1]).read_text()
path = Path(sys.argv[2])
selected = path.read_text()
assert original.startswith("services:\n  proxy:\n")
original = original.replace("services:\n  proxy:\n", "services:\n  proxy:\n    ports: !reset []\n", 1)
path.write_text(original + selected[selected.index("networks:\n"):])
PY_OVERLAY
  rollback_owned=true
  rollback_old --profile '*' config --format json | python3 "$root/tools/testing/reserve_compose_networks.py" "$rollback_project" "$rollback_network_overlay"
  LEONAID_HTTP_PORT="$rollback_http_port" \
    LEONAID_HTTPS_PORT="$rollback_https_port" \
    TWENTY_INTEGRATION_API_KEY="$integration_key" \
    LEONAID_BACKUP_SOURCE_PROJECT="$source_project" \
    LEONAID_RESTORE_PROJECT="$rollback_project" \
    LEONAID_RESTORE_CONFIRM="RESTORE:$rollback_project" \
    LEONAID_BACKUP_REPOSITORY="$repository" \
    LEONAID_BACKUP_PASSWORD_FILE="$password_file" \
    LEONAID_BACKUP_ALLOW_LOCAL_TEST=true \
    LEONAID_RESTORE_NETWORKS_PRERESERVED=true \
    LEONAID_RESTORE_START_APP=false \
    LEONAID_RESTORE_STATE_FILE="$proof/restore-state-$restore_generation.json" \
    LEONAID_RESTORE_COMPOSE_OVERLAY="$source_overlay" \
    LEONAID_RESTORE_COMPOSE_OVERLAY_SECONDARY="$rollback_network_overlay" \
    /bin/sh "$root/tools/backup/restore.sh" "$root"
}

# A disposable clone of the source release, restored from its backup.
clone_source_version() {
  restore_source_version
  build_shared_images_as rollback_old "$rollback_project" \
    api public pwa web survey-validator proxy
  rollback_old --profile dev-mail up --detach --wait --wait-timeout 420
  run_dashboard_contract rollback
  snapshot_and_verify rollback "$1" golden
}

discard_clone() {
  rollback_target --profile '*' down --volumes --remove-orphans
}

# Refuse either occupied identity before acquiring any source resources.
for checked_project in "$source_project" "$rollback_project"; do
  existing=$(docker ps -aq --filter "label=com.docker.compose.project=$checked_project")
  [ -z "$existing" ]
  existing=$(docker volume ls -q --filter "label=com.docker.compose.project=$checked_project")
  [ -z "$existing" ]
  existing=$(docker network ls -q --filter "label=com.docker.compose.project=$checked_project")
  [ -z "$existing" ]
done
python3 "$root/tools/surveys/network_override.py" "$source_isolation"
source_owned=true
source_old --profile '*' config --format json | python3 "$root/tools/testing/reserve_compose_networks.py" "$source_project" "$source_isolation"
# Optional dump of "tools/pilot_install/blank_twenty_database.sh build FILE
# source": the source installation then starts on a database its Twenty already
# migrated. What this proof upgrades and restores is the same either way.
if [ -n "${LEONAID_TWENTY_BLANK_DATABASE:-}" ]; then
  [ -s "$LEONAID_TWENTY_BLANK_DATABASE" ] ||
    fail "LEONAID_TWENTY_BLANK_DATABASE is no dump: $LEONAID_TWENTY_BLANK_DATABASE"
  python3 - "$source_isolation" "$LEONAID_TWENTY_BLANK_DATABASE" <<'PY_BLANK'
from pathlib import Path
import sys

path = Path(sys.argv[1])
text = path.read_text()
assert text.startswith("services:\n") and "\nconfigs:" not in text
path.write_text(
    "services:\n"
    "  twenty-postgres:\n"
    "    configs:\n"
    "      - source: twenty-blank\n"
    "        target: /docker-entrypoint-initdb.d/twenty.sql\n"
    + text.removeprefix("services:\n")
    + f"\nconfigs:\n  twenty-blank:\n    file: {sys.argv[2]}\n"
)
PY_BLANK
fi
mkdir -p "$repository"
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$proof:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import pathlib,secrets
pathlib.Path("/proof/restic-password").write_text(secrets.token_urlsafe(48)+"\n")'
chmod 600 "$password_file"

run_plan_gate
build_shared_images_as source_old "$source_project" \
  api public pwa web survey-validator proxy
create_release_manifest \
  pilot-release-v1 1.0.0 \
  "$TWENTY_UPGRADE_SOURCE_IMAGE" "$RUSTFS_UPGRADE_SOURCE_IMAGE" \
  "$REDIS_UPGRADE_SOURCE_IMAGE" "$POSTGRES_UPGRADE_SOURCE_IMAGE" "$release_v1"
create_release_manifest \
  pilot-release-v2 2.0.0 \
  "$TWENTY_IMAGE" "$RUSTFS_IMAGE" \
  "$VALKEY_IMAGE" "$POSTGRES_IMAGE" "$release_v2"
source_old --profile dev-mail up --detach --wait --wait-timeout 420 \
  core-postgres rustfs mailpit twenty-server twenty-worker
verify_image "${source_project}-twenty-server-1" "$TWENTY_UPGRADE_SOURCE_IMAGE"
verify_image "${source_project}-rustfs-1" "$RUSTFS_UPGRADE_SOURCE_IMAGE"
verify_image "${source_project}-core-postgres-1" "$POSTGRES_UPGRADE_SOURCE_IMAGE"
verify_image "${source_project}-twenty-postgres-1" "$POSTGRES_UPGRADE_SOURCE_IMAGE"

source_old run --rm --no-deps \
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
[ "${#integration_key}" -ge 32 ] || fail "restricted Twenty key missing"

source_old up --detach --wait --wait-timeout 420 api
/bin/sh "$root/tools/typst/render_golden.sh" \
  "$root" "$proof/pdfs" "${source_project}-api"
source_old --profile dev-mail run --rm --user "$(id -u):$(id -g)" --no-deps \
  --env-from-file "$env_file" \
  --volume "$root:/repo:ro" \
  --volume "$proof/pdfs:/proof/pdfs:ro" \
  --entrypoint python \
  api /repo/tools/seed/golden.py seed \
  /repo/tests/fixtures/golden/v1 \
  /proof/pdfs
run_dashboard_contract source
snapshot_and_verify source pre-upgrade golden
source_old up --detach --wait --wait-timeout 420 worker public pwa web proxy
if runs upgrade; then
  run_e2e "$source_project" before
fi
if runs upgrade || runs rollback; then
  # The backup carries these orders; the rollback has to bring them back.
  run_full_golden_journey source "$source_project" before round-1
fi

LEONAID_COMPOSE_PROJECT="$source_project" \
  LEONAID_HTTP_PORT="$source_http_port" \
  LEONAID_HTTPS_PORT="$source_https_port" \
  TWENTY_INTEGRATION_API_KEY="$integration_key" \
  LEONAID_BACKUP_REPOSITORY="$repository" \
  LEONAID_BACKUP_PASSWORD_FILE="$password_file" \
  LEONAID_BACKUP_ALLOW_LOCAL_TEST=true \
  LEONAID_BACKUP_COMPOSE_OVERLAY="$source_overlay" \
  LEONAID_BACKUP_COMPOSE_OVERLAY_SECONDARY="$source_isolation" \
  /bin/sh "$root/tools/backup/backup.sh" "$root"

. "$root/tools/backup/survey-recovery-fixture.sh"
prepare_survey_recovery_fixture source_old "$proof"

if runs upgrade; then
LEONAID_COMPOSE_PROJECT="$source_project" \
  LEONAID_HTTP_PORT="$source_http_port" \
  LEONAID_HTTPS_PORT="$source_https_port" \
  TWENTY_INTEGRATION_API_KEY="$integration_key" \
  LEONAID_MAINTENANCE_COMPOSE_OVERLAY="$source_isolation" \
  /bin/sh "$root/infra/upgrade/maintenance.sh" enable "$root"
run_maintenance_contract source maintenance
running_writers=$(source_target ps --services --filter status=running)
for writer in worker twenty-server twenty-worker; do
  if echo "$running_writers" | grep -Fx "$writer" >/dev/null; then
    fail "writer keeps running in maintenance mode: $writer"
  fi
done

# Releases before the non-root core image wrote the survey erasure archive as
# root. Turn the source archive into exactly that state; the upgrade must hand
# it to the core uid before api/worker write to it again.
archive_volume="${source_project}_survey-erasure-archive"
docker run --rm --network none --volume "$archive_volume:/archive" \
  "$ALPINE_IMAGE" sh -eu -c '
    : >/archive/.lock
    : >/archive/root-era-marker
    chown -R 0:0 /archive
    chmod 0700 /archive
    chmod 0600 /archive/.lock /archive/root-era-marker'

object_inventory source_old objects-before-upgrade
migrate_queue_store "$source_project"
source_target up --detach --force-recreate --wait --wait-timeout 420 \
  rustfs
verify_image "${source_project}-rustfs-1" "$RUSTFS_IMAGE"
object_inventory source_target objects-after-upgrade
require_same_objects objects-before-upgrade objects-after-upgrade
run_twenty_upgrade source primary
verify_valkey "$source_project"
verify_image "${source_project}-twenty-server-1" "$TWENTY_IMAGE"
LEONAID_COMPOSE_PROJECT="$source_project" \
  LEONAID_HTTP_PORT="$source_http_port" \
  LEONAID_HTTPS_PORT="$source_https_port" \
  TWENTY_INTEGRATION_API_KEY="$integration_key" \
  LEONAID_MAINTENANCE_COMPOSE_OVERLAY="$source_isolation" \
  /bin/sh "$root/infra/upgrade/maintenance.sh" disable "$root"
source_target --profile dev-mail up --detach --wait --wait-timeout 420
# The full release start recreates the data services on the target image.
verify_postgres "$source_project"
# Restart both writers like a release does: their startup publishes the
# erasure checkpoint into the handed-over archive.
source_target up --detach --force-recreate --no-deps --wait --wait-timeout 420 \
  core-volume-init api worker
archive_owners=$(docker run --rm --network none \
  --volume "$archive_volume:/archive:ro" "$ALPINE_IMAGE" \
  stat -c '%u:%g' /archive /archive/.lock /archive/root-era-marker | sort -u)
[ "$archive_owners" = "10001:10001" ] ||
  fail "root-era survey erasure archive was not handed to the core uid: $archive_owners"
for service in api worker; do
  source_target exec -T "$service" python -c 'import os
os.close(os.open("/recovery/survey-erasure/.lock", os.O_RDWR))' ||
    fail "$service cannot lock the upgraded survey erasure archive"
done
source_target exec -T api rm /recovery/survey-erasure/root-era-marker
echo "upgrade-test: root-era survey erasure archive handed to the core uid"
run_maintenance_contract source available
run_dashboard_contract source
snapshot_and_verify source post-upgrade golden
run_e2e "$source_project" after
run_full_golden_journey source "$source_project" after round-2
elif runs rollback; then
  # The journey the rolled-back installation has to repeat.
  run_full_golden_journey source "$source_project" after round-2
fi

# Retain source data but run only one full owned stack at a time.
source_target --profile '*' stop

if runs failure; then
# A release that goes wrong on a clone: the core migration fails, the repeated
# upgrade succeeds but leaves wrong data, and the backup brings the source
# version back.
clone_source_version failure-clone-before

LEONAID_COMPOSE_PROJECT="$rollback_project" \
  LEONAID_HTTP_PORT="$rollback_http_port" \
  LEONAID_HTTPS_PORT="$rollback_https_port" \
  TWENTY_INTEGRATION_API_KEY="$integration_key" \
  LEONAID_MAINTENANCE_COMPOSE_OVERLAY="$rollback_network_overlay" \
  /bin/sh "$root/infra/upgrade/maintenance.sh" enable "$root"
if rollback_target run --rm --no-deps \
  --entrypoint uv \
  api run --frozen --no-sync alembic upgrade pilot_missing_revision \
  >"$proof/core-migration-failure.log" 2>&1; then
  fail "intentionally invalid core migration was accepted"
fi
run_maintenance_contract rollback maintenance

object_inventory rollback_old objects-before-production
migrate_queue_store "$rollback_project"
rollback_target up --detach --force-recreate --wait --wait-timeout 420 \
  rustfs
verify_image "${rollback_project}-rustfs-1" "$RUSTFS_IMAGE"
object_inventory rollback_target objects-after-production
require_same_objects objects-before-production objects-after-production
run_twenty_upgrade rollback failure-clone
verify_valkey "$rollback_project"
LEONAID_COMPOSE_PROJECT="$rollback_project" \
  LEONAID_HTTP_PORT="$rollback_http_port" \
  LEONAID_HTTPS_PORT="$rollback_https_port" \
  TWENTY_INTEGRATION_API_KEY="$integration_key" \
  LEONAID_MAINTENANCE_COMPOSE_OVERLAY="$rollback_network_overlay" \
  /bin/sh "$root/infra/upgrade/maintenance.sh" disable "$root"
rollback_target --profile dev-mail up --detach --wait --wait-timeout 420
verify_postgres "$rollback_project"
run_dashboard_contract rollback
snapshot_and_verify rollback production-v2 golden
rollback_target --profile dev-mail run --rm --user "$(id -u):$(id -g)" --no-deps \
  --env-from-file "$env_file" \
  --env MAIL_SMTP_HOST=mailpit \
  --env MAIL_SMTP_PORT=1025 \
  --volume "$root:/repo:ro" \
  --entrypoint python \
  api /repo/tools/seed/golden.py mutate \
  /repo/tests/fixtures/golden/v1
snapshot_and_verify rollback failed-upgrade mutated
if docker run --rm \
  -v "$root:/workspace:ro" \
  -v "$proof:/proof:ro" \
  "$PYTHON_IMAGE" \
  python /workspace/tools/seed/verify_snapshot.py golden \
  /proof/failed-upgrade.json \
  /workspace/tests/fixtures/golden/v1 >/dev/null 2>&1; then
  fail "intentionally broken upgrade passed the golden contract"
fi

discard_clone
clone_source_version migration-failure-restored
fi

if runs rollback; then
if runs failure; then
  # The clone just restored after the failed release is the one to use.
  cp "$proof/migration-failure-restored.json" "$proof/rollback-restored.json"
else
  clone_source_version rollback-restored
fi
run_e2e "$rollback_project" rollback
run_full_golden_journey rollback "$rollback_project" rollback round-2
if ! cmp -s \
  "$proof/journey-after.normalized.json" \
  "$proof/journey-rollback.normalized.json"; then
  diff -u \
    "$proof/journey-after.normalized.json" \
    "$proof/journey-rollback.normalized.json" >&2 || true
  fail "golden journey is not functionally identical after rollback"
fi

fi

mkdir -p "$artifact_directory"
passed=
evidence() {
  for name in "$@"; do cp -R "$proof/$name" "$artifact_directory/"; done
}
evidence release-v1.json release-v2.json pre-upgrade.json
cp "$root/infra/upgrade/compatibility-matrix.json" "$artifact_directory/"
if runs upgrade; then
  evidence upgrade-before.png upgrade-after.png post-upgrade.json \
    objects-before-upgrade.json objects-after-upgrade.json \
    twenty-instance-upgrade-primary.log twenty-upgrade-primary.log \
    journey-before.json journey-before.normalized.json journey-before
  passed="$passed queueStoreMigration objectStoreUpgrade postgresMinorUpgrade
    preContract preE2e preGoldenJourney maintenanceWriteBoundary
    postContract postE2e postGoldenJourney"
fi
if runs failure; then
  evidence migration-failure-restored.json core-migration-failure.log \
    production-v2.json failed-upgrade.json objects-before-production.json \
    objects-after-production.json
  passed="$passed coreMigrationFailureDetected failedUpgradeDetected"
fi
if runs rollback; then
  evidence upgrade-rollback.png rollback-restored.json journey-rollback.json \
    journey-rollback.normalized.json journey-rollback
  passed="$passed backupRollback rollbackGoldenJourney rollbackJourneyEquivalent"
fi
if runs upgrade || runs rollback; then
  evidence journey-after.json journey-after.normalized.json journey-after
fi
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$artifact_directory:/artifacts" \
  "$PYTHON_IMAGE" \
  python -c 'import json,pathlib,sys
pathlib.Path("/artifacts/result.json").write_text(json.dumps({
  "schemaVersion":1,
  "result":"passed",
  "part":sys.argv[1],
  "source":{"twenty":"2.54.0","rustfs":"1.0.4","queueStore":"redis-7.4.12","postgres":"16.9"},
  "target":{"twenty":"2.77.0","rustfs":"1.1.0","queueStore":"valkey-9.1.5","postgres":"16.16"},
  **{name:"passed" for name in sys.argv[2].split()}
},sort_keys=True,indent=2)+"\n")' "$part" "$passed"

echo "upgrade-test: OK: part $part against real Twenty, RustFS and PostgreSQL:"
echo "upgrade-test:    " $passed
