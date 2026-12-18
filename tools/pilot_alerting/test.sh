#!/bin/sh
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/tools/testing/owned_teardown.sh"
. "$root/infra/locks/images.env"

project=${LEONAID_PILOT_ALERTING_PROJECT:-leonaid-pilot042-test}
workspace=$(mktemp -d)
events_dir="$workspace/events"
events_file="$events_dir/events.jsonl"
manifest="$workspace/backup-manifest.json"
compose_file="$root/infra/compose/compose.yml"
alerting_compose="$root/infra/observability/pilot/compose.test.yml"
canary_email=monitoring-canary-person@example.invalid
canary_token=monitoring-canary-secret-token-042

mkdir -p "$events_dir"

compose() {
  LEONAID_HTTP_PORT=18142 \
    LEONAID_HTTPS_PORT=18442 \
    LEONAID_ALERT_TEST_PROJECT="$project" \
    LEONAID_ALERT_TEST_USER="$(id -u):$(id -g)" \
    LEONAID_ALERT_TEST_EVENTS_DIR="$events_dir" \
    LEONAID_ALERT_TEST_BACKUP_MANIFEST="$manifest" \
    docker compose \
      --project-name "$project" \
      --env-file "$root/.env.local" \
      --file "$compose_file" \
      --file "$alerting_compose" \
      "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "pilot-alerting-test: diagnosis:" >&2
    compose --profile dev-mail --profile monitoring ps --all >&2 || true
    compose --profile dev-mail --profile monitoring logs --no-color --tail=120 \
      api worker pilot-exporter prometheus alertmanager alert-sink >&2 || true
  fi
  compose --profile dev-mail --profile monitoring \
    down --volumes --remove-orphans >/dev/null 2>&1 || true
  verify_owned_project_removed "$project" || status=1
  rm -rf "$workspace"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

contract() {
  docker run --rm --user "$(id -u):$(id -g)" \
    --volume "$root:/workspace:ro" \
    --volume "$workspace:/proof" \
    --workdir /workspace \
    "$PYTHON_IMAGE" \
    python tools/pilot_alerting/contract.py "$@"
}

monitor_contract() {
  docker run --rm \
    --network "${project}_telemetry" \
    --volume "$root:/workspace:ro" \
    --workdir /workspace \
    "$PYTHON_IMAGE" \
    python tools/pilot_alerting/contract.py "$@"
}

wait_event() {
  alert=$1
  status=$2
  dependency=${3:-}
  if [ -n "$dependency" ]; then
    contract wait-event /proof/events/events.jsonl --receiver-path /alerts \
      --alert "$alert" --status "$status" --dependency "$dependency"
  else
    contract wait-event /proof/events/events.jsonl --receiver-path /alerts \
      --alert "$alert" --status "$status"
  fi
}

dependency_cycle() {
  service=$1
  dependency=$2
  echo "pilot-alerting-test: stops $service and expects alert/recovery"
  compose stop "$service"
  wait_event LeonAidDependencyUnavailable firing "$dependency"
  compose start "$service"
  compose up --detach --wait --wait-timeout 180 "$service"
  wait_event LeonAidDependencyUnavailable resolved "$dependency"
}

if [ ! -f "$root/.env.local" ]; then
  echo "pilot-alerting-test: ERROR: .env.local is missing" >&2
  exit 1
fi

contract write-manifest /proof/backup-manifest.json --project "$project"

docker run --rm --entrypoint /bin/promtool \
  --volume "$root/infra/observability/pilot:/etc/prometheus:ro" \
  "$PROMETHEUS_IMAGE" \
  check config /etc/prometheus/prometheus.yml
docker run --rm --entrypoint /bin/promtool \
  --volume "$root/infra/observability/pilot:/etc/prometheus:ro" \
  "$PROMETHEUS_IMAGE" \
  test rules /etc/prometheus/rules.test.yml
amtool() {
  docker run --rm --entrypoint /bin/amtool \
    --volume "$root/infra/observability/pilot:/etc/alertmanager:ro" \
    --volume "$root/tests/fixtures/monitoring/alert-webhook-url:/run/secrets/alert-webhook-url:ro" \
    --volume "$root/tests/fixtures/monitoring/alert-heartbeat-url:/run/secrets/alert-heartbeat-url:ro" \
    "$ALERTMANAGER_IMAGE" \
    "$@"
}
amtool check-config /etc/alertmanager/alertmanager.yml
# The Watchdog reaches only the external heartbeat; incidents only the operator.
watchdog_receiver=$(amtool config routes test \
  --config.file=/etc/alertmanager/alertmanager.yml alertname=LeonAidWatchdog)
[ "$watchdog_receiver" = external-heartbeat ] || {
  echo "pilot-alerting-test: ERROR: Watchdog routes to '$watchdog_receiver'" >&2
  exit 1
}
incident_receiver=$(amtool config routes test \
  --config.file=/etc/alertmanager/alertmanager.yml \
  alertname=LeonAidBackupStale severity=P1 category=backup)
[ "$incident_receiver" = operator-webhook ] || {
  echo "pilot-alerting-test: ERROR: incidents route to '$incident_receiver'" >&2
  exit 1
}

compose --profile dev-mail --profile monitoring \
  down --volumes --remove-orphans >/dev/null 2>&1 || true
build_shared_images api alert-sink pilot-exporter
compose --profile dev-mail --profile monitoring up --detach \
  --wait --wait-timeout 420 \
  core-postgres rustfs mailpit twenty-server twenty-worker api worker tls-probe

compose --profile monitoring up --detach --wait --wait-timeout 180 \
  alert-sink pilot-exporter alertmanager prometheus

docker run --rm --network "${project}_telemetry" "$ALPINE_IMAGE" \
  wget -qO- http://prometheus:9090/-/ready >/dev/null
docker run --rm --network "${project}_telemetry" "$ALPINE_IMAGE" \
  wget -qO- http://alertmanager:9093/-/ready >/dev/null
for check in backup disk tls; do
  monitor_contract assert-monitoring-status \
    --url http://pilot-exporter:8020/status \
    --check "$check" \
    --status ready
done

echo "pilot-alerting-test: expects the always-firing Watchdog at the heartbeat receiver"
contract wait-event /proof/events/events.jsonl --receiver-path /heartbeat \
  --alert LeonAidWatchdog --status firing

dependency_cycle twenty-server twenty
dependency_cycle rustfs rustfs
dependency_cycle mailpit mail
dependency_cycle worker worker

echo "pilot-alerting-test: creates and heals a really stale backup"
contract write-manifest /proof/backup-manifest.json --project "$project" --stale
wait_event LeonAidBackupStale firing
monitor_contract assert-monitoring-status \
  --url http://pilot-exporter:8020/status \
  --check backup \
  --status critical
monitor_contract assert-alertmanager \
  --url http://alertmanager:9093/api/v2/alerts \
  --alert LeonAidBackupStale
contract write-manifest /proof/backup-manifest.json --project "$project"
wait_event LeonAidBackupStale resolved
monitor_contract assert-monitoring-status \
  --url http://pilot-exporter:8020/status \
  --check backup \
  --status ready

echo "pilot-alerting-test: fills a real 16 MiB tmpfs to below 10 percent free"
compose exec --no-TTY pilot-exporter \
  dd if=/dev/zero of=/run/leonaid-monitor/disk/capacity-test.bin \
  bs=1024 count=14800
wait_event LeonAidDiskLow firing
monitor_contract assert-monitoring-status \
  --url http://pilot-exporter:8020/status \
  --check disk \
  --status critical
monitor_contract assert-alertmanager \
  --url http://alertmanager:9093/api/v2/alerts \
  --alert LeonAidDiskLow
compose exec --no-TTY pilot-exporter \
  truncate --size 0 /run/leonaid-monitor/disk/capacity-test.bin
wait_event LeonAidDiskLow resolved
monitor_contract assert-monitoring-status \
  --url http://pilot-exporter:8020/status \
  --check disk \
  --status ready

echo "pilot-alerting-test: checks synthetic PII against the alert channel"
compose exec --no-TTY core-postgres sh -c \
  "psql -v ON_ERROR_STOP=1 -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -c \"
  INSERT INTO outbox_event (
    id, aggregate_type, aggregate_id, event_type, idempotency_key, payload,
    status, attempts, available_at, dead_lettered_at, last_error_code
  ) VALUES (
    '42000000-0000-4000-8000-000000000042',
    'pilot_canary',
    '42000000-0000-4000-8000-000000000042',
    'pilot.canary.v1',
    'pilot-alerting-canary-042',
    '{\\\"email\\\":\\\"$canary_email\\\",\\\"token\\\":\\\"$canary_token\\\"}'::jsonb,
    'dead_letter',
    1,
    now(),
    now(),
    'synthetic_canary'
  );\""
wait_event LeonAidDeadLetterPresent firing
contract assert-no-sensitive /proof/events/events.jsonl \
  "$canary_email" "$canary_token"
compose exec --no-TTY core-postgres sh -c \
  "psql -v ON_ERROR_STOP=1 -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -c \"
  DELETE FROM outbox_event
  WHERE id = '42000000-0000-4000-8000-000000000042';\""
wait_event LeonAidDeadLetterPresent resolved

if grep -E \
  'monitoring-canary-person|monitoring-canary-secret|\"payload\":\\{\"email\"' \
  "$events_file" >/dev/null 2>&1; then
  echo "pilot-alerting-test: ERROR: alert channel contains synthetic PII" >&2
  exit 1
fi

contract assert-no-event /proof/events/events.jsonl --receiver-path /alerts \
  --alert LeonAidWatchdog

echo "pilot-alerting-test: OK: Watchdog reached only the heartbeat receiver"
echo "pilot-alerting-test: OK: four real outages, backup, disk, recovery,"
echo "pilot-alerting-test:     maintenance boundary and PII-free webhook proven"
