#!/bin/sh
set -eu

# On a shared stack (shared_stack.py) whose Twenty is already provisioned:
# the CI fixture or the shared template. Provisioning an empty Twenty is
# proven by building either of them and by the cold `./leonaid reset` in
# tools/seed/test.sh.
root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/infra/locks/images.env"

if [ -z "${LEONAID_TEST_STACK:-}" ]; then
  echo "twenty-test: ERROR: run through tools/testing/shared_stack.py" >&2
  exit 64
fi
env_file="$root/.env.local"
proof=$(mktemp -d)
host_user_id=$(id -u)
host_group_id=$(id -g)

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "twenty-test: diagnostics for the failed real services:" >&2
    compose ps >&2 || true
    compose logs --no-color --tail=120 twenty-server twenty-worker >&2 || true
  fi
  if [ "${shared_leaf_owned:-false}" = true ]; then
    rmdir "$LEONAID_TEST_STACK/in-use" || status=1
  fi
  rm -rf "$proof"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

shared_services="twenty-server twenty-worker"
. "$root/tools/testing/borrow_stack.sh"

run_tool() {
  compose run --rm --no-deps \
    --user "$host_user_id:$host_group_id" \
    --env-from-file "$env_file" \
    --env PYTHONPATH=/repo:/workspace/src \
    --volume "$root:/repo:ro" \
    --volume "$proof:/proof" \
    --workdir /repo \
    --entrypoint python \
    api tools/twenty/provision.py "$@"
}

echo "twenty-test: repeats provisioning without duplicates or drift"
run_tool check --snapshot-output /proof/first.json
run_tool apply \
  --token-output /proof/integration.env \
  --snapshot-output /proof/second.json
docker run --rm \
  --volume "$proof:/proof:ro" \
  "$ALPINE_IMAGE" \
  cmp /proof/first.json /proof/second.json

echo "twenty-test: drops the workspace cache on purpose; Twenty rebuilds it"
# The stale-cache repair of provision.py deletes exactly Twenty's
# engine:workspace namespace; queues and other namespaces stay untouched.
workspace_keys() {
  compose exec -T twenty-redis redis-cli --scan --pattern 'engine:workspace:*' | wc -l
}
[ "$(workspace_keys)" -gt 0 ]
compose exec -T twenty-redis redis-cli SET engine:lock:leonaid-cache-probe kept >/dev/null
queue_keys_before=$(compose exec -T twenty-redis redis-cli --scan --pattern 'bull:*' | wc -l)
run_tool flush-workspace-cache
[ "$(workspace_keys)" -eq 0 ]
[ "$(compose exec -T twenty-redis redis-cli GET engine:lock:leonaid-cache-probe)" = kept ]
[ "$(compose exec -T twenty-redis redis-cli --scan --pattern 'bull:*' | wc -l)" -ge "$queue_keys_before" ]
compose exec -T twenty-redis redis-cli DEL engine:lock:leonaid-cache-probe >/dev/null
run_tool check --snapshot-output /proof/after-cache-flush.json
docker run --rm \
  --volume "$proof:/proof:ro" \
  "$ALPINE_IMAGE" \
  cmp /proof/first.json /proof/after-cache-flush.json
[ "$(workspace_keys)" -gt 0 ]

echo "twenty-test: proves allowed and denied integration key permissions"
run_tool verify-key --token-file /proof/integration.env

echo "twenty-test: changes a real field and expects a clear drift report"
run_tool mutate-field \
  --object charityAction \
  --field goalValue \
  --label "ABSICHTLICHER POC-030 DRIFT"
run_tool mutate-field \
  --object company \
  --field leonaidMatchKey \
  --label "ABSICHTLICHER MATCH-KEY DRIFT"
if run_tool check >"$proof/drift.log" 2>&1; then
  echo "twenty-test: ERROR: intentional field drift was not detected" >&2
  exit 1
fi
if ! grep -F "objects.charityAction.fields.goalValue.label" "$proof/drift.log" >/dev/null; then
  echo "twenty-test: ERROR: drift diagnostics do not name the field path" >&2
  sed -n '1,120p' "$proof/drift.log" >&2
  exit 1
fi
if ! grep -F "objects.company.fields.leonaidMatchKey.label" "$proof/drift.log" >/dev/null; then
  echo "twenty-test: ERROR: drift on the standard object field was not detected" >&2
  sed -n '1,120p' "$proof/drift.log" >&2
  exit 1
fi
if ! grep -F "ABSICHTLICHER POC-030 DRIFT" "$proof/drift.log" >/dev/null; then
  echo "twenty-test: ERROR: drift diagnostics do not name the current value" >&2
  sed -n '1,120p' "$proof/drift.log" >&2
  exit 1
fi

# infra/twenty/start.sh records the migrations in Twenty's database and the
# cron registration in the queue store. The shared stack switches both off;
# this overlay starts the server as in production.
cat >"$proof/production-start.yml" <<'YML'
services:
  twenty-server:
    environment:
      DISABLE_DB_MIGRATIONS: "false"
      DISABLE_CRON_JOBS_REGISTRATION: "false"
YML
twenty_sql() {
  compose exec -T twenty-postgres sh -c \
    'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -qtAc "$1"' sh "$1"
}
# The release of the pinned image, for example v2.77.0.
twenty_version() {
  compose exec -T twenty-server sh -c 'printf %s "$APP_VERSION"'
}
start_record() {
  twenty_sql "SELECT obj_description(to_regnamespace('core'), 'pg_namespace')"
}
# Starts a new server container; its log holds that start only.
start_server() {
  compose --file "$proof/production-start.yml" up --detach --no-deps \
    --force-recreate --wait --wait-timeout 420 twenty-server >/dev/null 2>&1
  docker logs "$(compose ps --quiet twenty-server)" >"$proof/start.log" 2>&1
}
expect_start() {
  for text in "$@"; do
    grep -q "$text" "$proof/start.log" && continue
    echo "twenty-test: ERROR: the start did not report: $text" >&2
    grep -E "^twenty-start:|^Warning|Upgrade summary" "$proof/start.log" >&2 || true
    exit 1
  done
}

echo "twenty-test: an older database and an empty queue store get the full start"
compose stop twenty-worker twenty-server >/dev/null 2>&1
twenty_sql "COMMENT ON SCHEMA core IS 'leonaid: started by Twenty v0.0.0'"
compose exec -T twenty-redis redis-cli FLUSHALL >/dev/null
start_server
expect_start "Upgrade summary: 1 workspace(s) succeeded, 0 workspace(s) failed" \
  "Successfully registered all background sync jobs!"
[ "$(start_record)" = "leonaid: started by Twenty $(twenty_version)" ]
cron_keys=$(compose exec -T twenty-redis redis-cli --scan --pattern 'bull:*repeat*' | wc -l)
[ "$cron_keys" -gt 0 ]

echo "twenty-test: a restart skips what this release has already done"
compose exec -T twenty-redis redis-cli SET engine:workspace:leonaid-stale-probe stale >/dev/null
start_server
expect_start "database already migrated by this release, skipping" \
  "cron jobs already registered by this release, skipping"
if grep -q "Upgrade summary" "$proof/start.log"; then
  echo "twenty-test: ERROR: the restart ran the upgrade again" >&2
  exit 1
fi
[ "$(compose exec -T twenty-redis redis-cli EXISTS engine:workspace:leonaid-stale-probe)" = 0 ]
[ "$(compose exec -T twenty-redis redis-cli --scan --pattern 'bull:*repeat*' | wc -l)" -ge "$cron_keys" ]
run_tool verify-key --token-file /proof/integration.env

echo "twenty-test: OK: idempotency, drift, least privilege and restarts proven for real"
