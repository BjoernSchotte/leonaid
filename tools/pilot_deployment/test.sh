#!/bin/sh
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/tools/testing/owned_teardown.sh"
. "$root/infra/locks/images.env"
mode=${2:-baseline}
case "$mode" in baseline|surveys) ;; *) echo "Expected baseline or surveys mode" >&2; exit 64 ;; esac
# CI runs the two parts on a runner each, both from their own installation:
#   deploy    contract, doctor, deploy, its refusals, and the upgrades that
#             leave everything unchanged running
#   recovery  the full upgrade path without its offsite copy, the nightly
#             backup that catches it up, and the restore
part=${LEONAID_PILOT_DEPLOYMENT_PART:-all}
case "$part" in
  all | deploy | recovery) ;;
  *) echo "pilot-deployment-test: ERROR: unknown part: $part" >&2; exit 64 ;;
esac
[ "$mode" = baseline ] || part=all
runs() { [ "$part" = all ] || [ "$part" = "$1" ]; }
suffix="$(printf %s "$root" | cksum | cut -d ' ' -f 1)-$$"
project="${LEONAID_PILOT_DEPLOYMENT_PROJECT:-leonaid-production-test}-$suffix"
runtime_project="$project"
build_project="leonaid-pilot-release-$suffix"
# Bind all requested ports together before releasing them. Docker still fails
# safely if another process wins a port before startup; existing stacks stay put.
set -- $(python3 - "${LEONAID_PILOT_TEST_HTTP_PORT:-0}" \
  "${LEONAID_PILOT_TEST_HTTPS_PORT:-0}" \
  "${LEONAID_PILOT_RESTORE_TEST_HTTP_PORT:-0}" \
  "${LEONAID_PILOT_RESTORE_TEST_HTTPS_PORT:-0}" \
  "${LEONAID_PILOT_TEST_ADMIN_PORT:-0}" \
  "${LEONAID_PILOT_RESTORE_TEST_ADMIN_PORT:-0}" <<'PORTS'
import socket, sys
sockets = []
for value in sys.argv[1:]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", int(value)))
    sockets.append(sock)
print(" ".join(str(sock.getsockname()[1]) for sock in sockets))
PORTS
)
[ "$#" -eq 6 ] || { echo 'Pilot test port allocation failed' >&2; exit 1; }
http_port=$1
https_port=$2
restore_http_port=$3
restore_https_port=$4
# Loopback ports of the admin-only Twenty UI (TWENTY_ADMIN_PORT).
admin_port=$5
restore_admin_port=$6
export LEONAID_PILOT_TEST_HTTP_PORT="$http_port"
export LEONAID_PILOT_TEST_HTTPS_PORT="$https_port"
workspace=$(mktemp -d)
# backup, upgrade and restore share one lock (default /var/lib/leonaid).
LEONAID_STACK_LOCK="$workspace/stack.lock"
export LEONAID_STACK_LOCK
manifest_proof_directory=$(mktemp -d)
config="$workspace/compose.json"
env_file="$workspace/production.env"
backup_manifest="$workspace/backup-manifest.json"
release_manifest="$workspace/release-manifest.json"
drifted_release_manifest="$workspace/drifted-release-manifest.json"
accepted_decisions="$workspace/accepted-decisions.md"
target_env_file="$workspace/restore.env"
restic_password_file="$workspace/restic-password"
wrong_restic_password_file="$workspace/wrong-restic-password"
backup_credentials_file="$workspace/backup-s3.env"
ca_file="$workspace/caddy-root.crt"
alert_webhook_file="$workspace/alert-webhook-url"
alert_heartbeat_file="$workspace/alert-heartbeat-url"
operator_backup_project="leonaid-pilot-backup-$suffix"
operator_backup_container="$operator_backup_project-rustfs"
operator_backup_volume="$operator_backup_project-rustfs-data"
operator_backup_bucket=leonaid-pilot-operator
restore_project="leonaid-restore-pilot-$suffix"
core_image_tag="$build_project-api:latest"
web_image_tag="$build_project-web:latest"
pwa_image_tag="$build_project-pwa:latest"
public_image_tag="$build_project-public:latest"
survey_validator_image_tag="$build_project-survey-validator:latest"
export LEONAID_TEST_SURVEY_VALIDATOR_IMAGE="$survey_validator_image_tag"
proxy_image_tag="$build_project-proxy:latest"
export LEONAID_TEST_PROXY_IMAGE="$proxy_image_tag"
core_image="$core_image_tag"
web_image="$web_image_tag"
pwa_image="$pwa_image_tag"
public_image="$public_image_tag"
release_commit=$(git -C "$root" rev-parse HEAD)
mkdir -p "$root/.artifacts"
overlay_directory=$(mktemp -d "$root/.artifacts/pilot-isolation.XXXXXX")
source_overlay="$overlay_directory/source.yml"
target_overlay="$overlay_directory/target.yml"
runtime_owned=false
restore_owned=false
backup_owned=false
build_owned=false
make_overlay() {
  destination=$1
  LEONAID_TEST_EXTRA_NETWORKS=mail-egress,crm-admin \
  python3 "$root/tools/surveys/network_override.py" "$overlay_directory/networks.yml"
  python3 - "$root/infra/pilot/compose.test.yml" "$overlay_directory/networks.yml" "$destination" <<'OVERLAY'
from pathlib import Path
import sys
base, network, target = map(Path, sys.argv[1:])
target.write_text(base.read_text() + "\nnetworks:\n" + network.read_text().split("\nnetworks:\n", 1)[1])
OVERLAY
}


runtime_compose() {
  LEONAID_PILOT_TEST_HTTP_PORT="$http_port" \
  LEONAID_PILOT_TEST_HTTPS_PORT="$https_port" \
  LEONAID_TEST_CORE_IMAGE="$core_image" \
  LEONAID_TEST_WEB_IMAGE="$web_image" \
  LEONAID_TEST_PWA_IMAGE="$pwa_image" \
  LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
  docker compose \
    --project-name "$runtime_project" \
    --env-file "$env_file" \
    --file "$root/infra/compose/compose.yml" \
    --file "$root/infra/pilot/compose.yml" \
    --file "$source_overlay" \
    "$@"
}

restore_compose() {
  LEONAID_PILOT_TEST_HTTP_PORT="$restore_http_port" \
  LEONAID_PILOT_TEST_HTTPS_PORT="$restore_https_port" \
  LEONAID_TEST_CORE_IMAGE="$core_image" \
  LEONAID_TEST_WEB_IMAGE="$web_image" \
  LEONAID_TEST_PWA_IMAGE="$pwa_image" \
  LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
  docker compose \
    --project-name "$restore_project" \
    --env-file "$target_env_file" \
    --file "$root/infra/compose/compose.yml" \
    --file "$root/infra/pilot/compose.yml" \
    --file "$target_overlay" \
    "$@"
}

survey_probe() {
  compose_runner=$1
  shift
  "$compose_runner" run --rm --user "$(id -u):$(id -g)" --no-deps --volume "$root:/repo:ro" \
    --volume "$workspace:/proof" --workdir /repo --entrypoint python api \
    tools/surveys/recovery_live.py "$@"
}

verify_project_absent() {
  checked_project=$1
  remaining=$(docker ps -aq --filter "label=com.docker.compose.project=$checked_project") || return 1
  [ -z "$remaining" ] || return 1
  remaining=$(docker volume ls -q --filter "label=com.docker.compose.project=$checked_project") || return 1
  [ -z "$remaining" ] || return 1
  remaining=$(docker network ls -q --filter "label=com.docker.compose.project=$checked_project") || return 1
  [ -z "$remaining" ] || return 1
}

verify_backup_absent() {
  remaining=$(docker ps -aq --filter "name=^/${operator_backup_container}$") || return 1
  [ -z "$remaining" ] || return 1
  remaining=$(docker volume ls -q --filter "name=^${operator_backup_volume}$") || return 1
  [ -z "$remaining" ] || return 1
}

verify_images_absent() {
  for image in "$core_image_tag" "$web_image_tag" "$pwa_image_tag" "$public_image_tag" "$survey_validator_image_tag" "$proxy_image_tag"; do
    remaining=$(docker image ls -q --filter "reference=$image") || return 1
    [ -z "$remaining" ] || return 1
  done
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    echo "pilot-deployment-test: diagnosis of the failed services:" >&2
    if [ "$runtime_owned" = true ]; then
      runtime_compose ps >&2 || true
      runtime_compose logs --no-color --tail=80 api worker proxy >&2 || true
    fi
    if [ -f "$backup_manifest" ]; then
      docker run --rm \
        --volume "$backup_manifest:/proof/manifest.json:ro" \
        "$PYTHON_IMAGE" \
        python -c 'import hashlib,json,pathlib
p=pathlib.Path("/proof/manifest.json")
data=p.read_bytes()
try:
    value=json.loads(data)
    result="valid" if isinstance(value,dict) else "not-object"
except (UnicodeDecodeError,json.JSONDecodeError):
    result="invalid-json"
print(
    "pilot-deployment-test: backup-manifest "
    f"bytes={len(data)} sha256={hashlib.sha256(data).hexdigest()} json={result}"
)' >&2 || true
    fi
  fi
  # A CI runner is deleted after the job; nobody uses what is removed here. The
  # part deploy still proves that the teardown leaves nothing behind.
  if [ "${LEONAID_DISCARDED_HOST:-}" = 1 ] && ! runs deploy; then
    exit "$status"
  fi
  if [ "$runtime_owned" = true ]; then
    runtime_compose --profile '*' down --volumes --remove-orphans >/dev/null 2>&1 || status=1
    verify_owned_project_removed "$project" || status=1
  fi
  if [ "$restore_owned" = true ]; then
    restore_compose --profile '*' down --volumes --remove-orphans >/dev/null 2>&1 || status=1
    verify_owned_project_removed "$restore_project" || status=1
  fi
  if [ "$backup_owned" = true ]; then
    docker rm --force "$operator_backup_container" >/dev/null 2>&1 || status=1
    docker volume rm "$operator_backup_volume" >/dev/null 2>&1 || status=1
    verify_backup_absent || status=1
    verify_owned_project_removed "$operator_backup_project" || status=1
  fi
  if [ "$build_owned" = true ]; then
    docker image rm "$core_image_tag" "$web_image_tag" "$pwa_image_tag" "$public_image_tag" "$survey_validator_image_tag" "$proxy_image_tag" >/dev/null 2>&1 || status=1
    # Built only when the one-image upgrade ran.
    docker image rm "$build_project-web:changed" >/dev/null 2>&1 || true
    verify_images_absent || status=1
    verify_owned_project_removed "$build_project" || status=1
  fi
  rm -rf "$overlay_directory"
  rm -rf "$manifest_proof_directory"
  rm -rf "$workspace"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

for owned_project in "$project" "$restore_project" "$build_project" "$operator_backup_project"; do
  verify_project_absent "$owned_project"
done
verify_backup_absent
verify_images_absent
make_overlay "$source_overlay"
backup_owned=true
docker volume create \
  --label "com.docker.compose.project=$operator_backup_project" \
  "$operator_backup_volume" >/dev/null
backup_access_key=pilot-operator-backup-access-001
backup_secret_key=pilot-operator-backup-secret-002
docker run --detach \
  --name "$operator_backup_container" \
  --label "com.docker.compose.project=$operator_backup_project" \
  --env "RUSTFS_ACCESS_KEY=$backup_access_key" \
  --env "RUSTFS_SECRET_KEY=$backup_secret_key" \
  --volume "$operator_backup_volume:/data" \
  --health-cmd 'curl --fail http://localhost:9000/health' \
  --health-interval 2s \
  --health-timeout 2s \
  --health-retries 30 \
  "$RUSTFS_IMAGE" /data >/dev/null
attempts=0
while [ "$attempts" -lt 60 ]; do
  backup_health=$(
    docker inspect --format '{{.State.Health.Status}}' \
      "$operator_backup_container" 2>/dev/null || true
  )
  [ "$backup_health" = "healthy" ] && break
  attempts=$((attempts + 1))
  sleep 1
done
[ "$backup_health" = "healthy" ] || {
  echo "pilot-deployment-test: ERROR: operator backup target did not become ready" >&2
  exit 1
}
backup_ip=$(
  docker inspect \
    --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' \
    "$operator_backup_container"
)
[ -n "$backup_ip" ] || {
  echo "pilot-deployment-test: ERROR: operator backup target has no IP" >&2
  exit 1
}
backup_repository="s3:http://$backup_ip:9000/$operator_backup_bucket"
docker run --rm \
  --user "$(id -u):$(id -g)" \
  --volume "$workspace:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import pathlib,secrets
pathlib.Path("/proof/restic-password").write_text(secrets.token_urlsafe(48)+"\n")
pathlib.Path("/proof/wrong-restic-password").write_text("too-short\n")
pathlib.Path("/proof/backup-s3.env").write_text(
  "AWS_ACCESS_KEY_ID=pilot-operator-backup-access-001\n"
  "AWS_SECRET_ACCESS_KEY=pilot-operator-backup-secret-002\n"
  "AWS_DEFAULT_REGION=us-east-1\n"
  "AWS_REGION=us-east-1\n"
)'
chmod 600 \
  "$restic_password_file" \
  "$wrong_restic_password_file" \
  "$backup_credentials_file"
docker run --rm \
  --env "AWS_ACCESS_KEY_ID=$backup_access_key" \
  --env "AWS_SECRET_ACCESS_KEY=$backup_secret_key" \
  --volume "$root:/workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  /workspace/.venv/bin/python -c "import boto3
s3=boto3.client(
  's3',
  endpoint_url='http://$backup_ip:9000',
  aws_access_key_id='$backup_access_key',
  aws_secret_access_key='$backup_secret_key',
  region_name='us-east-1',
)
s3.create_bucket(Bucket='$operator_backup_bucket')"

cp "$root/.env.local" "$env_file"
printf '%s\n' "https://alerts.leonaid.org/pilot" >"$alert_webhook_file"
chmod 600 "$alert_webhook_file"
printf '%s\n' "https://heartbeat.leonaid.org/pilot" >"$alert_heartbeat_file"
chmod 600 "$alert_heartbeat_file"
digest=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
{
  printf '%s\n' \
    "LEONAID_ENV=production" \
    "LEONAID_DEPLOYMENT_STAGE=production" \
    "LEONAID_COMPOSE_PROJECT=$project" \
    "LEONAID_SERVICE_VERSION=0.1.0" \
    "LEONAID_RELEASE_COMMIT=$release_commit" \
    "LEONAID_CORE_IMAGE=registry.example.org/leonaid/core@sha256:$digest" \
    "LEONAID_WEB_IMAGE=registry.example.org/leonaid/web@sha256:$digest" \
    "LEONAID_PWA_IMAGE=registry.example.org/leonaid/pwa@sha256:$digest" \
    "LEONAID_PUBLIC_IMAGE=registry.example.org/leonaid/public@sha256:$digest" \
    "LEONAID_PROXY_IMAGE=registry.example.org/leonaid/proxy@sha256:$digest" \
    "LEONAID_SURVEY_VALIDATOR_IMAGE=registry.example.org/leonaid/survey-validator@sha256:$digest" \
    "LEONAID_CLUB_NAME=Lions Club Beispielstadt" \
    "LEONAID_PUBLIC_DOMAIN=portal.leonaid.org" \
    "LEONAID_PUBLIC_BASE_URL=https://portal.leonaid.org" \
    "LEONAID_ALLOWED_ORIGINS=https://portal.leonaid.org" \
    "TWENTY_ADMIN_PORT=$admin_port" \
    "CADDY_ACME_EMAIL=operations@leonaid.org" \
    "RUSTFS_BUCKET=leonaid-production-club-111" \
    "MAIL_HEALTH_URL=https://portal.leonaid.org/_health" \
    "MAIL_SMTP_HOST=smtp.leonaid.org" \
    "MAIL_SMTP_PORT=587" \
    "MAIL_FROM=LeonAid <noreply@leonaid.org>" \
    "MAIL_ENVELOPE_FROM=bounces@leonaid.org" \
    "MAIL_REPLY_TO=support@leonaid.org" \
    "MAIL_SMTP_MODE=starttls" \
    "MAIL_SMTP_USERNAME=pilot-smtp" \
    "TWENTY_MAIL_FROM_ADDRESS=crm@leonaid.org" \
    "TWENTY_MAIL_FROM_NAME=LeonAid CRM" \
    "RESTIC_REPOSITORY=$backup_repository" \
    "LEONAID_BACKUP_MANIFEST_PATH=$backup_manifest" \
    "LEONAID_MONITORED_DISK_PATH=$workspace" \
    "LEONAID_ALERT_WEBHOOK_URL_FILE=$alert_webhook_file" \
    "LEONAID_ALERT_HEARTBEAT_URL_FILE=$alert_heartbeat_file" \
    "CORE_POSTGRES_PASSWORD=core-postgres-production-test-001" \
    "LEONAID_SECRET_KEY=leonaid-application-production-test-002" \
    "LEONAID_SESSION_ENCRYPTION_KEY=leonaid-session-production-test-003" \
    "MAIL_SMTP_PASSWORD=leonaid-smtp-production-test-004" \
    "RUSTFS_ACCESS_KEY=leonaid-rustfs-access-production-test-005" \
    "RUSTFS_SECRET_KEY=leonaid-rustfs-secret-production-test-006" \
    "TWENTY_ACCESS_TOKEN_SECRET=twenty-access-production-test-007" \
    "TWENTY_INTEGRATION_API_KEY=twenty-integration-production-test-008" \
    "TWENTY_LOGIN_TOKEN_SECRET=twenty-login-production-test-009" \
    "LEONAID_VAPID_PRIVATE_KEY=yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw" \
    "LEONAID_VAPID_SUBJECT=mailto:betrieb@leonaid.org"
} >>"$env_file"
chmod 600 "$env_file"

docker compose \
  --project-name "$project" \
  --env-file "$env_file" \
  --file "$root/infra/compose/compose.yml" \
  --file "$root/infra/pilot/compose.yml" \
  config --format json >"$config"

if runs deploy; then
docker run --rm \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --volume "$workspace:/proof:ro" \
  --volume "$workspace:$workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  python tools/pilot_deployment/validate.py /proof/compose.json
# The same installation with an admin host, a public host with one alias and
# the CMS (specs/multi-domain stages 0 and 1).
split_env_file="$workspace/production-split.env"
cp "$env_file" "$split_env_file"
{
  printf '%s\n' \
    "LEONAID_CMS_ENABLED=true" \
    "LEONAID_CAMPAIGN_SITE_IMAGE=registry.example.org/leonaid/campaign-site@sha256:$digest" \
    "LEONAID_PROXY_CADDYFILE=Caddyfile.split" \
    "LEONAID_ADMIN_DOMAIN=app.leonaid.org" \
    "LEONAID_PUBLIC_DOMAIN=leonaid.org" \
    "LEONAID_PUBLIC_DOMAIN_ALIASES=www.leonaid.org" \
    "LEONAID_PUBLIC_BASE_URL=https://app.leonaid.org" \
    "LEONAID_SITE_BASE_URL=https://leonaid.org" \
    "LEONAID_ALLOWED_ORIGINS=https://app.leonaid.org" \
    "LEONAID_PUBLIC_ORIGINS=https://leonaid.org" \
    "CMS_POSTGRES_PASSWORD=cms-postgres-production-test-010" \
    "CMS_S3_SECRET_ACCESS_KEY=cms-media-production-test-011" \
    "CMS_ENCRYPTION_KEY=emdash_enc_v1_cms-production-test-012-abcdefgh"
} >>"$split_env_file"
chmod 600 "$split_env_file"
docker compose \
  --project-name "$project" \
  --env-file "$split_env_file" \
  --file "$root/infra/compose/compose.yml" \
  --file "$root/infra/pilot/compose.yml" \
  --profile emdash \
  config --format json >"$workspace/compose-split.json"

# A staging installation behind a TLS-terminating edge with the Mailpit relay
# (LEONAID_EDGE_TLS, LEONAID_STAGING_MAILPIT; profile staging-mail).
staging_env_file="$workspace/staging-mail.env"
cp "$env_file" "$staging_env_file"
{
  printf '%s\n' \
    "LEONAID_DEPLOYMENT_STAGE=staging" \
    "LEONAID_EDGE_TLS=true" \
    "LEONAID_STAGING_MAILPIT=true" \
    "LEONAID_STAGING_MAILPIT_UI_AUTH=operator:staging-mailpit-ui-test-013" \
    "MAIL_SMTP_HOST=mailpit" \
    "MAIL_SMTP_PORT=465" \
    "MAIL_SMTP_MODE=tls" \
    "MAIL_SMTP_CA_FILE=/run/leonaid-staging-mail/ca.pem"
} >>"$staging_env_file"
chmod 600 "$staging_env_file"
docker compose \
  --project-name "$project" \
  --env-file "$staging_env_file" \
  --file "$root/infra/compose/compose.yml" \
  --file "$root/infra/pilot/compose.yml" \
  --profile staging-mail \
  config --format json >"$workspace/compose-staging-mail.json"

docker run --rm \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --volume "$workspace:/proof:ro" \
  --volume "$workspace:$workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  python tools/pilot_deployment/test.py /proof/compose.json /proof/compose-split.json \
    /proof/compose-staging-mail.json
fi

echo "pilot-deployment-test: prepares six release images before the deployment"
build_owned=true
images_compose() {
  docker compose \
    --project-name "$build_project" \
    --env-file "$root/.env.local" \
    --file "$root/infra/compose/compose.yml" \
    "$@"
}
build_shared_images_as images_compose "$build_project" \
  api web pwa public survey-validator proxy

# The pilot-deploy and upgrade gates ask the running API whether Twenty
# accepts its integration key and has the match key field. Provision Twenty
# exactly as pilot-install does: bootstrap overlay (no verification, no
# proxy), real schema, roles and key; then the real key replaces the
# placeholder in the env file before the production topology starts.
echo "pilot-deployment-test: provisions Twenty like pilot-install"
runtime_owned=true
runtime_compose --profile '*' config --format json |
  python3 "$root/tools/testing/reserve_compose_networks.py" "$project" "$source_overlay"
bootstrap_compose() {
  runtime_compose --file "$root/infra/pilot/compose.bootstrap.yml" "$@"
}
bootstrap_file="$workspace/twenty-bootstrap.env"
provision_directory="$workspace/provision"
mkdir -p "$provision_directory"
docker run --rm \
  --user "$(id -u):$(id -g)" \
  --volume "$workspace:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import pathlib, secrets, string
alphabet = string.ascii_letters + string.digits
path = pathlib.Path("/proof/twenty-bootstrap.env")
path.write_text(
    "TWENTY_BOOTSTRAP_EMAIL=deploy-admin@leonaid.org\n"
    "TWENTY_BOOTSTRAP_PASSWORD="
    + "".join(secrets.choice(alphabet) for _ in range(32)) + "\n",
    encoding="utf-8",
)
path.chmod(0o600)'
# With a dump of tools/pilot_install/blank_twenty_database.sh Twenty starts on a
# database it already migrated; test-pilot-install install proves the real
# first start. Only this start sees it, not the production topology below.
if [ -n "${LEONAID_TWENTY_BLANK_DATABASE:-}" ]; then
  [ -s "$LEONAID_TWENTY_BLANK_DATABASE" ] || {
    echo "pilot-deployment-test: ERROR: LEONAID_TWENTY_BLANK_DATABASE is no dump: $LEONAID_TWENTY_BLANK_DATABASE" >&2
    exit 64
  }
  blank_overlay="$workspace/twenty-blank.yml"
  printf '%s\n' \
    'services:' \
    '  twenty-postgres:' \
    '    configs:' \
    '      - source: twenty-blank' \
    '        target: /docker-entrypoint-initdb.d/twenty.sql' \
    'configs:' \
    '  twenty-blank:' \
    "    file: $LEONAID_TWENTY_BLANK_DATABASE" >"$blank_overlay"
  set -- --file "$blank_overlay"
else
  set --
fi
bootstrap_compose "$@" up --detach --no-build --wait --wait-timeout 420 \
  twenty-postgres twenty-redis twenty-server twenty-worker
for action in "apply --token-output" "verify-key --token-file"; do
  # shellcheck disable=SC2086 # the action carries the subcommand and flag
  bootstrap_compose run --rm --no-deps \
    --user "$(id -u):$(id -g)" --env HOME=/tmp \
    --env-from-file "$bootstrap_file" \
    --env PYTHONPATH=/repo:/workspace/src \
    --volume "$root:/repo:ro" \
    --volume "$provision_directory:/install" \
    --workdir /repo --entrypoint python \
    api tools/twenty/provision.py $action /install/integration.env
done
grep -q '^TWENTY_INTEGRATION_API_KEY=[A-Za-z0-9._-]\{32,\}$' \
  "$provision_directory/integration.env" || {
  echo "pilot-deployment-test: ERROR: Twenty returned no valid key" >&2
  exit 1
}
provisioned_env="$workspace/production.env.provisioned"
grep -v '^TWENTY_INTEGRATION_API_KEY=' "$env_file" >"$provisioned_env"
cat "$provision_directory/integration.env" >>"$provisioned_env"
chmod 600 "$provisioned_env"
mv -f "$provisioned_env" "$env_file"
rm -rf "$provision_directory"

echo "pilot-deployment-test: starts the production topology without a build"
runtime_compose up --detach --wait --wait-timeout 420

expected_services=$(printf '%s\n' \
  api core-postgres proxy public pwa rustfs survey-validator twenty-postgres twenty-redis \
  twenty-server twenty-worker web worker | sort)
actual_services=$(runtime_compose ps --services --filter status=running | sort)
if [ "$actual_services" != "$expected_services" ]; then
  echo "pilot-deployment-test: ERROR: pilot core is not fully running" >&2
  exit 1
fi

for service in $expected_services; do
  container_id=$(runtime_compose ps --quiet "$service")
  health=$(docker inspect --format '{{.State.Health.Status}}' "$container_id")
  if [ "$health" != "healthy" ]; then
    echo "pilot-deployment-test: ERROR: $service is $health" >&2
    exit 1
  fi
done

base_url="portal.leonaid.org"
if runs deploy; then
curl --fail --silent --insecure \
  --resolve "$base_url:$https_port:127.0.0.1" \
  "https://$base_url:$https_port/_health" | grep -q "ready"
curl --fail --silent --insecure \
  --resolve "$base_url:$https_port:127.0.0.1" \
  "https://$base_url:$https_port/admin/" | grep -q "Charity-Aktionen"
curl --fail --silent --insecure \
  --resolve "$base_url:$https_port:127.0.0.1" \
  "https://$base_url:$https_port/api/health/ready" | grep -q '"status"'
# The CRM UI is admin-only: Twenty answers on the loopback port with its
# tunnel URL, and the proxy serves no CRM host at all.
curl --fail --silent "http://127.0.0.1:$admin_port/healthz" | grep -q '"status":"ok"'
twenty_publish=$(docker port "$(runtime_compose ps --quiet twenty-server)" 3000/tcp)
[ "$twenty_publish" = "127.0.0.1:$admin_port" ] || {
  echo "pilot-deployment-test: ERROR: twenty-server publishes '$twenty_publish'" >&2
  exit 1
}
if curl --silent --insecure --max-time 10 \
  --resolve "crm.leonaid.org:$https_port:127.0.0.1" \
  "https://crm.leonaid.org:$https_port/healthz" | grep -q '"status"'; then
  echo "pilot-deployment-test: ERROR: the proxy still serves the CRM" >&2
  exit 1
fi
crm_admin_output=$("$root/leonaid" crm-admin --env-file "$env_file" \
  --ssh-target operator@portal.leonaid.org)
printf '%s\n' "$crm_admin_output" |
  grep -Fq "ssh -N -L $admin_port:127.0.0.1:$admin_port operator@portal.leonaid.org" || {
  echo "pilot-deployment-test: ERROR: crm-admin printed no tunnel command" >&2
  printf '%s\n' "$crm_admin_output" >&2
  exit 1
}
printf '%s\n' "$crm_admin_output" |
  grep -Fq "listens on 127.0.0.1:$admin_port of this host only" || {
  echo "pilot-deployment-test: ERROR: crm-admin did not verify the loopback port" >&2
  exit 1
}
fi

proxy_id=$(runtime_compose ps --quiet proxy)
# Compose may recreate the proxy during immutable-image deployment. Resolve its
# stable name once; Docker resolves the current container at each Doctor launch.
proxy_container=$(docker inspect --format '{{.Name}}' "$proxy_id")
proxy_container=${proxy_container#/}
[ -n "$proxy_container" ]
runtime_compose exec --no-TTY proxy \
  cat /data/caddy/pki/authorities/local/root.crt >"$ca_file"
chmod 600 "$ca_file"
docker run --rm --user "$(id -u):$(id -g)" \
  --env "BACKUP_SOURCE_PROJECT=$project" \
  --volume "$workspace:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import datetime,json,os,pathlib
pathlib.Path("/proof/backup-manifest.json").write_text(json.dumps({
  "schemaVersion":1,
  "createdAt":datetime.datetime.now(datetime.timezone.utc).isoformat(),
  "sourceProject":os.environ["BACKUP_SOURCE_PROJECT"],
  "files":{"core.dump":{"sha256":"a"*64,"size":1}}
},sort_keys=True)+"\n",encoding="utf-8")'

if runs deploy; then
docker run --rm \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --volume "$workspace:/proof:ro" \
  --volume "$workspace:$workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  python tools/pilot_deployment/doctor_test.py \
    /workspace \
    /proof/production.env \
    /proof/compose.json \
    /proof/backup-manifest.json \
    "$release_commit"

echo "pilot-deployment-test: checks the deployment doctor against real TLS services"
# This test runs MAIL_SMTP_MODE=starttls: Twenty sends no mail, and the doctor
# passes with a warning instead of an error.
doctor_output=$(docker run --rm \
  --network "container:$proxy_container" \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --volume "$workspace:/proof:ro" \
  --volume "$workspace:$workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  python tools/pilot_deployment/doctor.py /workspace \
    --env-file /proof/production.env \
    --compose-config /proof/compose.json \
    --backup-manifest /proof/backup-manifest.json \
    --expected-release-commit "$release_commit" \
    --deployment-only \
    --ca-file /proof/caddy-root.crt \
    --resolve portal.leonaid.org=127.0.0.1:443 \
    --disk-path /proof \
    --minimum-free-bytes 1048576 \
    --minimum-certificate-validity-hours 1 2>&1)
printf '%s\n' "$doctor_output"
printf '%s\n' "$doctor_output" |
  grep -Fq "pilot-doctor: WARNING: MAIL_SMTP_MODE is not tls, so Twenty sends no mail" || {
  echo "pilot-deployment-test: ERROR: the doctor did not warn about Twenty mail" >&2
  exit 1
}
for service in twenty-server twenty-worker; do
  # The policy runs in the entrypoint shell; node inherits EMAIL_DRIVER.
  driver=$(runtime_compose exec -T "$service" sh -c \
    'for p in /proc/[0-9]*; do tr "\\0" "\\n" <"$p/environ" 2>/dev/null; done | sed -n "s/^EMAIL_DRIVER=//p" | sort -u')
  [ "$driver" = logger ] || {
    echo "pilot-deployment-test: ERROR: $service runs EMAIL_DRIVER '$driver' with STARTTLS" >&2
    exit 1
  }
done

unsafe_env="$workspace/unsafe.env"
cp "$env_file" "$unsafe_env"
sentinel=__THIS_SECRET_MUST_NEVER_APPEAR_123456789__
printf '%s\n' "LEONAID_SECRET_KEY=$sentinel" >>"$unsafe_env"
chmod 600 "$unsafe_env"
set +e
unsafe_output=$(docker run --rm \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --volume "$workspace:/proof:ro" \
  --volume "$workspace:$workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  python tools/pilot_deployment/doctor.py /workspace \
    --env-file /proof/unsafe.env \
    --compose-config /proof/compose.json \
    --backup-manifest /proof/backup-manifest.json \
    --expected-release-commit "$release_commit" \
    --deployment-only 2>&1)
unsafe_status=$?
set -e
if [ "$unsafe_status" -eq 0 ]; then
  echo "pilot-deployment-test: ERROR: unsafe secret was accepted" >&2
  exit 1
fi
if printf '%s' "$unsafe_output" | grep -q "$sentinel"; then
  echo "pilot-deployment-test: ERROR: doctor printed a secret" >&2
  exit 1
fi
if ! printf '%s' "$unsafe_output" | grep -q "secret_invalid:LEONAID_SECRET_KEY"; then
  echo "pilot-deployment-test: ERROR: secret error is not diagnosable" >&2
  exit 1
fi
fi

echo "pilot-deployment-test: proves the manifest-bound operator deploy"
core_image=$(docker image inspect --format '{{.Id}}' "$core_image_tag")
web_image=$(docker image inspect --format '{{.Id}}' "$web_image_tag")
pwa_image=$(docker image inspect --format '{{.Id}}' "$pwa_image_tag")
public_image=$(docker image inspect --format '{{.Id}}' "$public_image_tag")
LEONAID_TEST_SURVEY_VALIDATOR_IMAGE=$(docker image inspect --format '{{.Id}}' "$survey_validator_image_tag")
export LEONAID_TEST_SURVEY_VALIDATOR_IMAGE
LEONAID_TEST_PROXY_IMAGE=$(docker image inspect --format '{{.Id}}' "$build_project-proxy:latest")
export LEONAID_TEST_PROXY_IMAGE
config="$workspace/runtime-compose.json"
runtime_compose config --format json >"$config"
python3 - "$config" <<'CONFIG'
import hashlib, json, pathlib, sys
data = pathlib.Path(sys.argv[1]).read_bytes()
value = json.loads(data)
assert len([service for service in value["services"].values() if not service.get("profiles")]) == 14
print(f"pilot-deployment-test: runtime config valid, bytes={len(data)}, sha256={hashlib.sha256(data).hexdigest()}")
CONFIG
# Send the complete host snapshot through stdin: the same shared directory was
# mounted earlier by the Doctor and can expose stale file contents on macOS.
docker run --rm --interactive \
  --user "$(id -u):$(id -g)" \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --volume "$workspace:/proof" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  sh -eu -c 'cat > /tmp/runtime-compose.json; exec python tools/pilot_release/manifest.py create "$@"' sh \
    --root /workspace \
    --release-id pilot-deploy-test \
    --version 0.1.0-test \
    --git-commit "$release_commit" \
    --deployment-mode test \
    --compose-config /tmp/runtime-compose.json \
    --output /proof/release-manifest.json <"$config"
docker run --rm \
  --user "$(id -u):$(id -g)" \
  --volume "$root:/workspace:ro" \
  --volume "$workspace:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import pathlib
source=pathlib.Path("/workspace/specs/leonaid-pilot/DECISIONS.md")
target=pathlib.Path("/proof/accepted-decisions.md")
lines=[]
for line in source.read_text(encoding="utf-8").splitlines():
    if line.startswith("| PILOT-"):
        cells=[cell.strip() for cell in line.strip().strip("|").split("|")]
        decision_id=cells[0]
        cells[6]="EVID-TEST-"+decision_id.removeprefix("PILOT-")
        cells[7]="accepted"
        cells[8]=(
            "small_business" if decision_id=="PILOT-TAX-001"
            else "not_required" if decision_id=="PILOT-INV-002"
            else "confirmed"
        )
        line="| "+" | ".join(cells)+" |"
    lines.append(line)
target.write_text("\n".join(lines)+"\n",encoding="utf-8")
target.chmod(0o600)'
if runs deploy; then
cp "$release_manifest" "$drifted_release_manifest"
docker run --rm \
  --user "$(id -u):$(id -g)" \
  --volume "$workspace:/proof" \
  "$PYTHON_IMAGE" \
  python -c 'import json,pathlib
p=pathlib.Path("/proof/drifted-release-manifest.json")
value=json.loads(p.read_text(encoding="utf-8"))
value["images"]["api"]="sha256:"+"b"*64
p.write_text(json.dumps(value,sort_keys=True,indent=2)+"\n",encoding="utf-8")'
set +e
drift_output=$(
  LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
    LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
    LEONAID_TEST_CORE_IMAGE="$core_image" \
    LEONAID_TEST_WEB_IMAGE="$web_image" \
    LEONAID_TEST_PWA_IMAGE="$pwa_image" \
    LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
    "$root/leonaid" pilot-deploy \
      --env-file "$env_file" \
      --backup-manifest "$backup_manifest" \
      --release-manifest "$drifted_release_manifest" 2>&1
)
drift_status=$?
set -e
if [ "$drift_status" -eq 0 ]; then
  echo "pilot-deployment-test: ERROR: manifest/Compose drift was deployed" >&2
  exit 1
fi
if ! printf '%s' "$drift_output" |
  grep -Fq "manifest images differ"; then
  printf '%s\n' "$drift_output" | tail -n 20 >&2
  echo "pilot-deployment-test: ERROR: manifest drift is not diagnosable" >&2
  exit 1
fi
fi
LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
  LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
  LEONAID_PILOT_TEST_DOCTOR_NETWORK="container:$proxy_container" \
  LEONAID_PILOT_TEST_CA_FILE="$ca_file" \
  LEONAID_TEST_CORE_IMAGE="$core_image" \
  LEONAID_TEST_WEB_IMAGE="$web_image" \
  LEONAID_TEST_PWA_IMAGE="$pwa_image" \
  LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
  "$root/leonaid" pilot-deploy \
    --env-file "$env_file" \
    --backup-manifest "$backup_manifest" \
    --release-manifest "$release_manifest"

if runs deploy; then
echo "pilot-deployment-test: pilot-revoke-sessions signs every member out and records it"
revoke_token=pilot-revoke-proof-session-token-with-enough-length-0001
revoke_digest=$(printf %s "$revoke_token" | sha256sum | cut -d ' ' -f 1)
# A session as Core writes it: it ends exactly 90 days after its start.
printf '%s\n' \
  "INSERT INTO user_account (id, email, display_name, status) VALUES ('97800000-0000-4000-8000-000000000001', 'revoke.proof@leonaid.org', 'Revoke Proof', 'active');" \
  "INSERT INTO user_session (id, user_id, token_digest, expires_at, last_seen_at, fresh_login_at, created_at, updated_at) VALUES ('97800000-0000-4000-8000-000000000002', '97800000-0000-4000-8000-000000000001', '$revoke_digest', now() + interval '90 days', now(), now(), now(), now());" |
  runtime_compose exec -T core-postgres sh -ec \
    'psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
identity_status() {
  # Through the real edge: TLS, Caddy routes and the API's proxy trust, the
  # same way as the health probes above.
  curl --silent --insecure --output /dev/null --write-out '%{http_code}' \
    --resolve "$base_url:$https_port:127.0.0.1" \
    --header "Cookie: __Host-leonaid_session=$revoke_token" \
    "https://$base_url:$https_port/api/v1/identity/me"
}
session_status=$(identity_status)
[ "$session_status" = 200 ] || {
  echo "pilot-deployment-test: ERROR: the proof session does not sign in (HTTP $session_status)" >&2
  exit 1
}
revoke_output=$(LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
  LEONAID_TEST_CORE_IMAGE="$core_image" \
  LEONAID_TEST_WEB_IMAGE="$web_image" \
  LEONAID_TEST_PWA_IMAGE="$pwa_image" \
  LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
  "$root/leonaid" pilot-revoke-sessions --env-file "$env_file")
case "$revoke_output" in
  *"OK: "[1-9]*" sessions revoked"*) ;;
  *)
    printf '%s\n' "$revoke_output" >&2
    echo "pilot-deployment-test: ERROR: pilot-revoke-sessions revoked nothing" >&2
    exit 1
    ;;
esac
session_status=$(identity_status)
[ "$session_status" = 401 ] || {
  echo "pilot-deployment-test: ERROR: a revoked session still signs in (HTTP $session_status)" >&2
  exit 1
}
audit_rows=$(printf '%s\n' "SELECT count(*) FROM audit_event WHERE event_type = 'identity.sessions.revoked_all' AND actor_user_id IS NULL AND payload->>'revokedCount' <> '0';" |
  runtime_compose exec -T core-postgres sh -ec \
    'psql -v ON_ERROR_STOP=1 -tA -U "$POSTGRES_USER" -d "$POSTGRES_DB"')
[ "$audit_rows" = 1 ] || {
  echo "pilot-deployment-test: ERROR: the revocation left no audit entry" >&2
  exit 1
}

echo "pilot-deployment-test: proves that the deploy gate blocks an unusable Twenty key"
# The gate asks the running API, so the API itself must run with the wrong
# key; afterwards it runs with the provisioned key again.
dummy_key=twenty-integration-production-test-008
dummy_env="$workspace/dummy-key.env"
sed "s/^TWENTY_INTEGRATION_API_KEY=.*/TWENTY_INTEGRATION_API_KEY=$dummy_key/" \
  "$env_file" >"$dummy_env"
chmod 600 "$dummy_env"
api_with_env() {
  LEONAID_PILOT_TEST_HTTP_PORT="$http_port" \
    LEONAID_PILOT_TEST_HTTPS_PORT="$https_port" \
    LEONAID_TEST_CORE_IMAGE="$core_image" \
    LEONAID_TEST_WEB_IMAGE="$web_image" \
    LEONAID_TEST_PWA_IMAGE="$pwa_image" \
    LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
    docker compose \
      --project-name "$runtime_project" \
      --env-file "$1" \
      --file "$root/infra/compose/compose.yml" \
      --file "$root/infra/pilot/compose.yml" \
      --file "$source_overlay" \
      up --detach --no-deps --no-build --force-recreate \
      --wait --wait-timeout 420 api
}
api_with_env "$dummy_env"
set +e
crm_gate_output=$(
  LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
    LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
    LEONAID_PILOT_TEST_DOCTOR_NETWORK="container:$proxy_container" \
    LEONAID_PILOT_TEST_CA_FILE="$ca_file" \
    LEONAID_TEST_CORE_IMAGE="$core_image" \
    LEONAID_TEST_WEB_IMAGE="$web_image" \
    LEONAID_TEST_PWA_IMAGE="$pwa_image" \
    LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
    "$root/leonaid" pilot-doctor \
      --env-file "$dummy_env" \
      --backup-manifest "$backup_manifest" \
      --gate pilot-deploy 2>&1
)
crm_gate_status=$?
set -e
api_with_env "$env_file"
rm -f "$dummy_env"
if [ "$crm_gate_status" -eq 0 ]; then
  echo "pilot-deployment-test: ERROR: the deploy gate accepted an unusable Twenty key" >&2
  exit 1
fi
if ! printf '%s' "$crm_gate_output" | grep -Fq "Twenty CRM check failed" ||
  ! printf '%s' "$crm_gate_output" | grep -Fq "crm_permission_denied"; then
  echo "pilot-deployment-test: ERROR: the CRM gate failure is not diagnosable" >&2
  printf '%s\n' "$crm_gate_output" | tail -n 5 >&2
  exit 1
fi
if printf '%s' "$crm_gate_output" | grep -Fq "$dummy_key"; then
  echo "pilot-deployment-test: ERROR: the CRM gate printed the integration key" >&2
  exit 1
fi
fi

if runs recovery; then
echo "pilot-deployment-test: proves operator backup and build-free restore"
runtime_compose exec -T core-postgres psql \
  --username "${CORE_POSTGRES_USER:-leonaid}" \
  --dbname "${CORE_POSTGRES_DB:-leonaid}" \
  --command "CREATE TABLE pilot_operator_probe (value text NOT NULL); INSERT INTO pilot_operator_probe VALUES ('core-operator-backup');"
runtime_compose exec -T twenty-postgres psql \
  --username "${TWENTY_POSTGRES_USER:-twenty}" \
  --dbname "${TWENTY_POSTGRES_DB:-default}" \
  --command "CREATE TABLE public.pilot_operator_probe (value text NOT NULL); INSERT INTO public.pilot_operator_probe VALUES ('twenty-operator-backup');"
docker run --rm \
  --volume "${project}_rustfs-data:/data" \
  "$ALPINE_IMAGE" \
  sh -eu -c 'printf "%s\n" "rustfs-operator-backup" > /data/pilot-operator-probe'
docker run --rm \
  --volume "${project}_twenty-server-data:/data" \
  "$ALPINE_IMAGE" \
  sh -eu -c 'printf "%s\n" "twenty-storage-operator-backup" > /data/pilot-operator-probe'
if [ "$mode" = surveys ]; then
  runtime_compose stop worker
  runtime_compose run --rm --user "$(id -u):$(id -g)" --no-deps --volume "$root:/repo:ro" \
    --volume "$workspace:/proof" --workdir /repo --entrypoint python api \
    tools/surveys/infrastructure.py
  survey_probe runtime_compose seed
  runtime_compose up --detach --wait --wait-timeout 420 worker
fi
fi
if runs deploy; then
set +e
wrong_backup_output=$(
  LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
    LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
    LEONAID_PILOT_TEST_DOCTOR_NETWORK="container:$proxy_container" \
    LEONAID_PILOT_TEST_CA_FILE="$ca_file" \
    LEONAID_TEST_CORE_IMAGE="$core_image" \
    LEONAID_TEST_WEB_IMAGE="$web_image" \
    LEONAID_TEST_PWA_IMAGE="$pwa_image" \
    LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
    "$root/leonaid" pilot-backup \
      --env-file "$env_file" \
      --backup-manifest "$backup_manifest" \
      --password-file "$wrong_restic_password_file" \
      --credentials-file "$backup_credentials_file" 2>&1
)
wrong_backup_status=$?
set -e
if [ "$wrong_backup_status" -eq 0 ]; then
  echo "pilot-deployment-test: ERROR: too short Restic password was accepted" >&2
  exit 1
fi
if ! printf '%s' "$wrong_backup_output" |
  grep -Fq "Restic password must be at least 24 characters"; then
  echo "pilot-deployment-test: ERROR: password rejection is not diagnosable" >&2
  exit 1
fi
fi

echo "pilot-deployment-test: proves the complete operator release"
core_sql() {
  runtime_compose exec -T core-postgres psql -v ON_ERROR_STOP=1 -tA \
    --username "${CORE_POSTGRES_USER:-leonaid}" \
    --dbname "${CORE_POSTGRES_DB:-leonaid}" \
    --command "$1"
}
upgrade_operator() {
  LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
    LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
    LEONAID_PILOT_TEST_DOCTOR_NETWORK="container:$proxy_container" \
    LEONAID_PILOT_TEST_CA_FILE="$ca_file" \
    LEONAID_TEST_CORE_IMAGE="$core_image" \
    LEONAID_TEST_WEB_IMAGE="$web_image" \
    LEONAID_TEST_PWA_IMAGE="$pwa_image" \
    LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
    "$root/leonaid" upgrade \
      --env-file "$env_file" \
      --backup-manifest "$backup_manifest" \
      --release-manifest "$release_manifest" \
      --password-file "$restic_password_file" \
      --credentials-file "$backup_credentials_file" "$@"
}
upgrade_durations() {
  printf '%s\n' "$1" | sed -n '/upgrade: durations (seconds):/,/^upgrade:   total /p' |
    sed "s/^/pilot-deployment-test: $2: /"
  printf '%s\n' "$1" | grep -E '^(pilot-deploy: timing:|upgrade: plan: images)' |
    sed "s/^/pilot-deployment-test: $2: /" || true
}
# The LeonAid services and the container each runs now ("service id" lines).
own_services="api worker web pwa public proxy survey-validator"
own_containers() {
  for service in $own_services; do
    printf '%s %s\n' "$service" "$(docker ps -q --no-trunc \
      --filter "label=com.docker.compose.project=$project" \
      --filter "label=com.docker.compose.service=$service" \
      --filter label=com.docker.compose.oneoff=False)"
  done
}
# recreated BEFORE AFTER: the services whose container changed.
recreated() {
  printf '%s\n' "$2" | while read -r service id; do
    printf '%s\n' "$1" | grep -qxF "$service $id" || printf '%s ' "$service"
  done
}
recovery_repository="$(dirname -- "$backup_manifest")/recovery-repository"
# restic_snapshot_count REPOSITORY MANIFEST: snapshots tagged with the
# manifest's hash in the offsite (s3:) or recovery (path) repository.
restic_snapshot_count() {
  count_tag="leonaid-$project,manifest-$(sha256sum "$2" | cut -d ' ' -f 1)"
  case "$1" in
    /*)
      docker run --rm --user "$(id -u):$(id -g)" \
        --env RESTIC_CACHE_DIR=/tmp/restic-cache \
        --env RESTIC_REPOSITORY=/repository \
        --env RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        --volume "$restic_password_file:/run/secrets/restic-password:ro" \
        --volume "$1:/repository:ro" \
        "$RESTIC_IMAGE" snapshots --no-lock --json --tag "$count_tag"
      ;;
    *)
      docker run --rm --user "$(id -u):$(id -g)" \
        --env-file "$backup_credentials_file" \
        --env RESTIC_CACHE_DIR=/tmp/restic-cache \
        --env "RESTIC_REPOSITORY=$1" \
        --env RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        --volume "$restic_password_file:/run/secrets/restic-password:ro" \
        "$RESTIC_IMAGE" snapshots --no-lock --json --tag "$count_tag"
      ;;
  esac | grep -o '"id"' | wc -l | tr -d ' '
}
planned_recovery_manifest=
if runs deploy; then
# A schema the release does not know (an installation newer than the release,
# or a skipped release) stops the upgrade before the backup and the downtime.
installed_revision=$(core_sql "SELECT version_num FROM alembic_version")
backup_manifest_before=$(sha256sum "$backup_manifest")
core_sql "UPDATE alembic_version SET version_num = '9999_future_release'" >/dev/null
set +e
unknown_schema_output=$(upgrade_operator 2>&1)
unknown_schema_status=$?
set -e
core_sql "UPDATE alembic_version SET version_num = '$installed_revision'" >/dev/null
if [ "$unknown_schema_status" -eq 0 ]; then
  echo "pilot-deployment-test: ERROR: an upgrade over an unknown schema was accepted" >&2
  exit 1
fi
if ! printf '%s' "$unknown_schema_output" |
  grep -Fq "this release does not know the installed database schema"; then
  printf '%s\n' "$unknown_schema_output" | tail -n 30 >&2
  echo "pilot-deployment-test: ERROR: the unknown schema is not diagnosable" >&2
  exit 1
fi
[ "$(sha256sum "$backup_manifest")" = "$backup_manifest_before" ] || {
  echo "pilot-deployment-test: ERROR: the refused upgrade took a backup" >&2
  exit 1
}
if printf '%s' "$unknown_schema_output" | grep -Fq "maintenance"; then
  echo "pilot-deployment-test: ERROR: the refused upgrade touched maintenance mode" >&2
  exit 1
fi
# One operation at a time: an upgrade refuses while another holds the lock.
: >>"$LEONAID_STACK_LOCK"
exec 8<"$LEONAID_STACK_LOCK"
flock -n 8
set +e
locked_output=$(upgrade_operator 2>&1)
locked_status=$?
set -e
exec 8<&-
[ "$locked_status" -eq 75 ] &&
  printf '%s' "$locked_output" | grep -Fq "BLOCKED: another backup, upgrade or restore holds" || {
  printf '%s\n' "$locked_output" | tail -n 20 >&2
  echo "pilot-deployment-test: ERROR: an upgrade ran while the stack lock was held" >&2
  exit 1
}
# A failed upgrade's marker stops every upgrade until the operator clears it.
failed_marker="$(dirname -- "$backup_manifest")/upgrade-failed"
echo "recovery manifest: /nonexistent/pre-upgrade.json" >"$failed_marker"
set +e
marker_output=$(upgrade_operator 2>&1)
marker_status=$?
set -e
[ "$marker_status" -ne 0 ] &&
  printf '%s' "$marker_output" | grep -Fq "upgrade: BLOCKED: an earlier upgrade failed" || {
  printf '%s\n' "$marker_output" | tail -n 20 >&2
  echo "pilot-deployment-test: ERROR: an upgrade ran over a failed one" >&2
  exit 1
}
"$root/leonaid" upgrade --clear-failed --backup-manifest "$backup_manifest" \
  --config /nonexistent-upgrade.env 2>/dev/null && {
  echo "pilot-deployment-test: ERROR: a missing --config was accepted" >&2
  exit 1
}
"$root/leonaid" upgrade --clear-failed --backup-manifest "$backup_manifest" |
  grep -Fq "upgrade: OK: the failure marker is cleared"
[ ! -e "$failed_marker" ] || {
  echo "pilot-deployment-test: ERROR: --clear-failed left the marker" >&2
  exit 1
}
# --prepare: pre-checks, pull and plan without maintenance or backup.
manifest_before_prepare=$(sha256sum "$backup_manifest")
prepare_output=$(upgrade_operator --prepare 2>&1) || {
  printf '%s\n' "$prepare_output" | tail -n 40 >&2
  printf '%s\n' "$prepare_output" | grep -E 'ERROR|BLOCKED|FAILED|WARNING|Fatal' | tail -n 20 >&2
  echo "pilot-deployment-test: ERROR: upgrade --prepare failed" >&2
  exit 1
}
printf '%s\n' "$prepare_output" | grep -Fq "upgrade: PREPARED: images are local and the pre-checks passed" &&
  printf '%s\n' "$prepare_output" | grep -Fq "upgrade: plan: twenty=unchanged" || {
  printf '%s\n' "$prepare_output" | tail -n 40 >&2
  printf '%s\n' "$prepare_output" | grep -E 'ERROR|BLOCKED|FAILED|WARNING|Fatal' | tail -n 20 >&2
  echo "pilot-deployment-test: ERROR: upgrade --prepare did not report its plan" >&2
  exit 1
}
if printf '%s\n' "$prepare_output" | grep -Eq "upgrade: phase: (maintenance-on|backup|migrate|deploy)"; then
  echo "pilot-deployment-test: ERROR: upgrade --prepare changed the installation" >&2
  exit 1
fi
[ "$(sha256sum "$backup_manifest")" = "$manifest_before_prepare" ]
runtime_compose exec -T api test ! -f /run/leonaid-maintenance/enabled
upgrade_durations "$prepare_output" prepare
containers_before=$(own_containers)
upgrade_output=$(upgrade_operator 2>&1) || {
  printf '%s\n' "$upgrade_output" | tail -n 40 >&2
  printf '%s\n' "$upgrade_output" | grep -E 'ERROR|BLOCKED|FAILED|WARNING|Fatal' | tail -n 20 >&2
  echo "pilot-deployment-test: ERROR: the operator upgrade failed" >&2
  exit 1
}
# The same images again: no LeonAid container is recreated.
[ -z "$(recreated "$containers_before" "$(own_containers)")" ] || {
  echo "pilot-deployment-test: ERROR: an upgrade with unchanged images recreated: $(recreated "$containers_before" "$(own_containers)")" >&2
  exit 1
}
recovery_manifest=$(printf '%s\n' "$upgrade_output" |
  sed -n 's/^upgrade: OK: .*; recovery point: //p')
case "$recovery_manifest" in
  "${backup_manifest%.json}".pre-upgrade-*.json) ;;
  *)
    printf '%s\n' "$upgrade_output" | tail -n 20 >&2
    echo "pilot-deployment-test: ERROR: the upgrade names no kept recovery point" >&2
    exit 1
    ;;
esac
cmp -s "$recovery_manifest" "$backup_manifest" || {
  echo "pilot-deployment-test: ERROR: the kept recovery point differs from the upgrade backup" >&2
  exit 1
}
# The release brings the same Twenty and RustFS images: the change plan
# leaves both running and unmigrated (the backup freezes Twenty instead of
# restarting it); Core migrates and every phase is timed. The recovery point
# is taken under maintenance into the recovery repository on this host and
# copied offsite after the upgrade.
for expected in \
  "upgrade: plan: twenty=unchanged rustfs=unchanged cms=absent" \
  "upgrade: plan: images changed: none; unchanged: core, web, pwa, public, proxy, survey-validator" \
  "pilot-deploy: timing: recreated 0; kept running: " \
  "upgrade: Twenty runs the release's images already: not stopped, not migrated" \
  "maintenance: OK: writes blocked; stopped: worker" \
  "backup: thawing frozen services: twenty-server twenty-worker" \
  "backup: snapshot integrity verified in $recovery_repository" \
  "offsite-copy: OK: every recovery point of $project is offsite" \
  "upgrade: phase: pull" \
  "upgrade:   offsite " \
  "upgrade:   total "; do
  printf '%s\n' "$upgrade_output" | grep -Fq "$expected" || {
    printf '%s\n' "$upgrade_output" | tail -n 40 >&2
    echo "pilot-deployment-test: ERROR: the planned upgrade lacks: $expected" >&2
    exit 1
  }
done
# Maintenance comes before the backup, the offsite copy after the window.
phase_line() {
  printf '%s\n' "$1" | grep -n -m1 "upgrade: phase: $2\$" | cut -d: -f1
}
[ "$(phase_line "$upgrade_output" maintenance-on)" -lt "$(phase_line "$upgrade_output" backup)" ] &&
  [ "$(phase_line "$upgrade_output" backup)" -lt "$(phase_line "$upgrade_output" migrate)" ] &&
  [ "$(phase_line "$upgrade_output" maintenance-off)" -lt "$(phase_line "$upgrade_output" offsite)" ] || {
  echo "pilot-deployment-test: ERROR: the recovery point was not taken under maintenance before the migration, or the offsite copy ran inside the window" >&2
  exit 1
}
upgrade_durations "$upgrade_output" planned
[ "$(restic_snapshot_count "$recovery_repository" "$recovery_manifest")" = 1 ] &&
  [ "$(restic_snapshot_count "$backup_repository" "$recovery_manifest")" = 1 ] || {
  echo "pilot-deployment-test: ERROR: the recovery point is not in both the recovery and the offsite repository" >&2
  exit 1
}
planned_recovery_manifest=$recovery_manifest
# A release that changes one image (web) recreates exactly that service; every
# other LeonAid container keeps running, with its container ID.
printf 'FROM %s\nLABEL org.leonaid.test.release=web-only\n' "$web_image_tag" |
  docker build --quiet --tag "$build_project-web:changed" - >/dev/null
changed_web_image=$(docker image inspect --format '{{.Id}}' "$build_project-web:changed")
web_release_manifest="$workspace/web-release-manifest.json"
docker run --rm --user "$(id -u):$(id -g)" --volume "$workspace:/proof" \
  --env "WEB_IMAGE=$changed_web_image" "$PYTHON_IMAGE" \
  python -c 'import json,os,pathlib
value=json.loads(pathlib.Path("/proof/release-manifest.json").read_text(encoding="utf-8"))
value["images"]["web"]=os.environ["WEB_IMAGE"]
pathlib.Path("/proof/web-release-manifest.json").write_text(json.dumps(value,sort_keys=True,indent=2)+"\n",encoding="utf-8")'
containers_before=$(own_containers)
web_upgrade_output=$(LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
  LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
  LEONAID_PILOT_TEST_DOCTOR_NETWORK="container:$proxy_container" \
  LEONAID_PILOT_TEST_CA_FILE="$ca_file" \
  LEONAID_TEST_CORE_IMAGE="$core_image" \
  LEONAID_TEST_WEB_IMAGE="$changed_web_image" \
  LEONAID_TEST_PWA_IMAGE="$pwa_image" \
  LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
  "$root/leonaid" upgrade \
    --env-file "$env_file" \
    --backup-manifest "$backup_manifest" \
    --release-manifest "$web_release_manifest" \
    --password-file "$restic_password_file" \
    --credentials-file "$backup_credentials_file" 2>&1) || {
  printf '%s\n' "$web_upgrade_output" | tail -n 40 >&2
  echo "pilot-deployment-test: ERROR: the upgrade that changes one image failed" >&2
  exit 1
}
web_recreated=$(recreated "$containers_before" "$(own_containers)")
[ "$web_recreated" = "web " ] || {
  printf '%s\n' "$web_upgrade_output" | grep -E 'plan:|timing:' >&2
  echo "pilot-deployment-test: ERROR: a release that changes only web recreated: '${web_recreated}' (expected only web)" >&2
  exit 1
}
for expected in \
  "upgrade: plan: images changed: web; unchanged: core, pwa, public, proxy, survey-validator" \
  "pilot-deploy: timing: recreated 1; kept running: "; do
  printf '%s\n' "$web_upgrade_output" | grep -Fq "$expected" || {
    printf '%s\n' "$web_upgrade_output" | tail -n 40 >&2
    echo "pilot-deployment-test: ERROR: the one-image upgrade lacks: $expected" >&2
    exit 1
  }
done
[ "$(docker inspect --format '{{.Image}}' "$(printf '%s\n' "$(own_containers)" | sed -n 's/^web //p')")" = "$changed_web_image" ]
upgrade_durations "$web_upgrade_output" one-image
fi
if runs recovery; then
# --full takes every step of the old path (Twenty stopped, started and
# migrated, RustFS recreated) on the same installation. The offsite target
# refuses its credentials here: the upgrade succeeds, says loudly that its
# recovery point is on this host only, and the next nightly backup copies it.
wrong_credentials_file="$workspace/backup-s3-wrong.env"
sed 's/^AWS_SECRET_ACCESS_KEY=.*/AWS_SECRET_ACCESS_KEY=wrong-secret-for-the-offsite-test/' \
  "$backup_credentials_file" >"$wrong_credentials_file"
chmod 600 "$wrong_credentials_file"
full_upgrade_output=$(upgrade_operator --full --credentials-file "$wrong_credentials_file" 2>&1) || {
  printf '%s\n' "$full_upgrade_output" | tail -n 40 >&2
  printf '%s\n' "$full_upgrade_output" | grep -E 'ERROR|BLOCKED|FAILED|WARNING|Fatal' | tail -n 20 >&2
  echo "pilot-deployment-test: ERROR: the full-path upgrade failed" >&2
  exit 1
}
for expected in \
  "upgrade: --full: every component is stopped, migrated and recreated" \
  "upgrade: plan: twenty=changed rustfs=changed cms=absent" \
  "maintenance: OK: writes blocked; stopped: worker twenty-worker twenty-server" \
  "upgrade: OK: RustFS (changed), Twenty (changed) and Core are at the manifest target" \
  "upgrade: WARNING: point FAILED. The recovery point exists on this host only:" \
  "(on this host only: the offsite copy failed)"; do
  printf '%s\n' "$full_upgrade_output" | grep -Fq "$expected" || {
    printf '%s\n' "$full_upgrade_output" | tail -n 40 >&2
    echo "pilot-deployment-test: ERROR: the full-path upgrade lacks: $expected" >&2
    exit 1
  }
done
upgrade_durations "$full_upgrade_output" full
full_recovery_manifest=$(printf '%s\n' "$full_upgrade_output" |
  sed -n 's/^upgrade: OK: .*; recovery point: \([^ ]*\) .*/\1/p')
[ -f "$full_recovery_manifest" ] &&
  [ "$(restic_snapshot_count "$recovery_repository" "$full_recovery_manifest")" = 1 ] &&
  [ "$(restic_snapshot_count "$backup_repository" "$full_recovery_manifest")" = 0 ] || {
  echo "pilot-deployment-test: ERROR: the failed offsite copy left no local-only recovery point" >&2
  exit 1
}
# The nightly backup goes offsite itself and catches up the missing copy.
nightly_output=$(
  LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
    LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
    LEONAID_PILOT_TEST_DOCTOR_NETWORK="container:$proxy_container" \
    LEONAID_PILOT_TEST_CA_FILE="$ca_file" \
    LEONAID_TEST_CORE_IMAGE="$core_image" \
    LEONAID_TEST_WEB_IMAGE="$web_image" \
    LEONAID_TEST_PWA_IMAGE="$pwa_image" \
    LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
    "$root/leonaid" pilot-backup \
      --env-file "$env_file" \
      --backup-manifest "$backup_manifest" \
      --password-file "$restic_password_file" \
      --credentials-file "$backup_credentials_file" 2>&1
) || {
  printf '%s\n' "$nightly_output" | tail -n 40 >&2
  echo "pilot-deployment-test: ERROR: the nightly backup failed" >&2
  exit 1
}
printf '%s\n' "$nightly_output" | grep -Fq "offsite-copy: OK: every recovery point of $project is offsite" &&
  [ "$(restic_snapshot_count "$backup_repository" "$full_recovery_manifest")" = 1 ] &&
  { [ -z "$planned_recovery_manifest" ] ||
    [ "$(restic_snapshot_count "$backup_repository" "$planned_recovery_manifest")" = 1 ]; } || {
  printf '%s\n' "$nightly_output" | tail -n 40 >&2
  echo "pilot-deployment-test: ERROR: the nightly backup did not catch up the offsite copy" >&2
  exit 1
}
echo "pilot-deployment-test: recovery points on this host, offsite after the upgrade, caught up by the nightly backup"
cp "$backup_manifest" "$manifest_proof_directory/manifest.json"
docker run --rm \
  --env "EXPECTED_PROJECT=$project" \
  --volume "$manifest_proof_directory:/proof:ro" \
  "$PYTHON_IMAGE" \
  python -c 'import json,os,pathlib
value=json.loads(pathlib.Path("/proof/manifest.json").read_text(encoding="utf-8"))
assert value["sourceProject"]==os.environ["EXPECTED_PROJECT"]
# The pilot proxy keeps its certificates in caddy-data, so the backup has it.
assert set(value["files"])=={
  "core.dump","twenty.dump","twenty-storage.tar","rustfs-data.tar",
  "caddy-data.tar"
}, sorted(value["files"])'

. "$root/tools/backup/survey-recovery-fixture.sh"
if [ "$mode" = surveys ]; then
  runtime_compose stop worker
  survey_probe runtime_compose delete
  runtime_compose run --rm --user "$(id -u):$(id -g)" --no-deps --volume "$root:/repo:ro" \
    --volume "$workspace:/proof" --workdir /repo --entrypoint python api \
    tools/surveys/recovery.py export --output /proof/recovery-checkpoint.json
  survey_probe runtime_compose pilot-inputs
  LEONAID_SURVEY_ERASURE_CHECKPOINT="$workspace/recovery-checkpoint.json"
  LEONAID_SURVEY_ERASURE_REQUIRED_THROUGH=$(cat "$workspace/recovery-cutoff.txt")
  export LEONAID_SURVEY_ERASURE_CHECKPOINT LEONAID_SURVEY_ERASURE_REQUIRED_THROUGH
else
  prepare_survey_recovery_fixture runtime_compose "$workspace"
fi
make_overlay "$target_overlay"
restore_owned=true
cp "$env_file" "$target_env_file"
printf '%s\n' "LEONAID_COMPOSE_PROJECT=$restore_project" \
  "TWENTY_ADMIN_PORT=$restore_admin_port" >>"$target_env_file"
chmod 600 "$target_env_file"
set +e
wrong_restore_output=$(
  LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
    LEONAID_PILOT_TEST_RESTORE_OVERLAY="$target_overlay" \
    LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
    LEONAID_PILOT_TEST_DOCTOR_NETWORK="container:$proxy_container" \
    LEONAID_PILOT_TEST_CA_FILE="$ca_file" \
    LEONAID_PILOT_TEST_HTTP_PORT="$restore_http_port" \
    LEONAID_PILOT_TEST_HTTPS_PORT="$restore_https_port" \
    LEONAID_TEST_CORE_IMAGE="$core_image" \
    LEONAID_TEST_WEB_IMAGE="$web_image" \
    LEONAID_TEST_PWA_IMAGE="$pwa_image" \
    LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
    "$root/leonaid" pilot-restore \
      --env-file "$env_file" \
      --backup-manifest "$backup_manifest" \
      --target-env-file "$target_env_file" \
      --password-file "$restic_password_file" \
      --credentials-file "$backup_credentials_file" \
      --confirm "RESTORE:wrong-target" 2>&1
)
wrong_restore_status=$?
set -e
if [ "$wrong_restore_status" -eq 0 ]; then
  echo "pilot-deployment-test: ERROR: wrong restore confirmation was accepted" >&2
  exit 1
fi
if ! printf '%s' "$wrong_restore_output" |
  grep -Fq "must be exactly RESTORE:$restore_project"; then
  echo "pilot-deployment-test: ERROR: restore rejection is not diagnosable" >&2
  exit 1
fi
restore_doctor_network="container:$proxy_container"
run_pilot_restore() {
# Every fresh restore after a teardown needs its networks again; reserve them
# here (with collision retry) instead of letting Compose create them later
# from subnets another stack may have taken in the meantime.
if [ -z "$(docker network ls -q --filter "label=com.docker.compose.project=$restore_project")" ]; then
  restore_compose --profile '*' config --format json |
    python3 "$root/tools/testing/reserve_compose_networks.py" "$restore_project" "$target_overlay"
fi
LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$source_overlay" \
  LEONAID_PILOT_TEST_RESTORE_OVERLAY="$target_overlay" \
  LEONAID_PILOT_TEST_NETWORKS_PRERESERVED=true \
  LEONAID_PILOT_TEST_DECISIONS_FILE="$accepted_decisions" \
  LEONAID_PILOT_TEST_DOCTOR_NETWORK="$restore_doctor_network" \
  LEONAID_PILOT_TEST_CA_FILE="$ca_file" \
  LEONAID_PILOT_TEST_HTTP_PORT="$restore_http_port" \
  LEONAID_PILOT_TEST_HTTPS_PORT="$restore_https_port" \
  LEONAID_TEST_CORE_IMAGE="$core_image" \
  LEONAID_TEST_WEB_IMAGE="$web_image" \
  LEONAID_TEST_PWA_IMAGE="$pwa_image" \
  LEONAID_TEST_PUBLIC_IMAGE="$public_image" \
  "$root/leonaid" pilot-restore \
    --env-file "$env_file" \
    --backup-manifest "$backup_manifest" \
    --target-env-file "$target_env_file" \
    --password-file "$restic_password_file" \
    --credentials-file "$backup_credentials_file" \
    --confirm "RESTORE:$restore_project" "$@"
}
if [ "$mode" = surveys ]; then
  # Both DBs, objects, writers and source archive are gone. Only independently
  # retained encrypted backups, explicit checkpoint and operator inputs remain.
  runtime_compose --profile '*' down --volumes --remove-orphans
  [ -z "$(docker ps -aq --filter "label=com.docker.compose.project=$project")" ]
  [ -z "$(docker volume ls -q --filter "label=com.docker.compose.project=$project")" ]
  runtime_owned=false
  restore_doctor_network=none
  valid_checkpoint=$LEONAID_SURVEY_ERASURE_CHECKPOINT
  valid_cutoff=$LEONAID_SURVEY_ERASURE_REQUIRED_THROUGH
  for invalid in missing tampered wrong-key wrong-installation stale; do
    case "$invalid" in
      missing) LEONAID_SURVEY_ERASURE_CHECKPOINT= ;;
      stale)
        LEONAID_SURVEY_ERASURE_CHECKPOINT=$valid_checkpoint
        LEONAID_SURVEY_ERASURE_REQUIRED_THROUGH=$(cat "$workspace/pilot-stale-cutoff.txt")
        ;;
      *) LEONAID_SURVEY_ERASURE_CHECKPOINT="$workspace/pilot-$invalid.json" ;;
    esac
    failed=0
    run_pilot_restore >"$workspace/$invalid-restore.log" 2>&1 || failed=$?
    [ "$failed" -eq 1 ] || { echo "Expected rejected $invalid restore, got $failed" >&2; exit 1; }
    for service in api public proxy worker; do
      [ -z "$(restore_compose ps --status running --quiet "$service")" ]
    done
    # This proves rejection at the actual restored-data boundary, rather than
    # accidentally accepting an earlier configuration/backup failure as coverage.
    survey_probe restore_compose restored
    if [ "$invalid" = missing ]; then
      # A new normal restore must still refuse existing volumes.
      failed_fresh=0
      run_pilot_restore >"$workspace/repeated-fresh.log" 2>&1 || failed_fresh=$?
      [ "$failed_fresh" -eq 1 ]
      LEONAID_SURVEY_ERASURE_CHECKPOINT=$valid_checkpoint
      # Marker distinguishes continuation from a destructive repeat pg_restore.
      restore_compose exec -T core-postgres psql --username leonaid --dbname leonaid \
        --set ON_ERROR_STOP=1 --command "CREATE TABLE restore_resume_probe(value text); INSERT INTO restore_resume_probe VALUES('preserve-on-resume')" >/dev/null
      restore_compose pause rustfs
      run_pilot_restore --resume >"$workspace/interrupted-resume.log" 2>&1 &
      resumed_pid=$!
      attempts=0
      while :; do
        count=$(restore_compose exec -T core-postgres psql --username leonaid --dbname leonaid \
          --tuples-only --no-align --command "SELECT count(*) FROM survey_deletion")
        [ "$count" -gt 0 ] && break
        kill -0 "$resumed_pid" 2>/dev/null || { echo 'Resume stopped before committed revocations' >&2; exit 1; }
        attempts=$((attempts + 1))
        [ "$attempts" -lt 90 ] || { echo 'Resume did not reach committed revocations' >&2; exit 1; }
        sleep 1
      done
      interrupted_container=$(docker ps -q \
        --filter "label=com.docker.compose.project=$restore_project" \
        --filter label=com.docker.compose.service=api \
        --filter label=com.docker.compose.oneoff=True)
      [ -n "$interrupted_container" ]
      docker kill "$interrupted_container" >/dev/null
      interrupted_status=0
      wait "$resumed_pid" || interrupted_status=$?
      [ "$interrupted_status" -ne 0 ]
      restore_compose unpause rustfs
      for service in api public proxy worker; do
        [ -z "$(restore_compose ps --status running --quiet "$service")" ]
      done
      # Continue only the existing quarantine; no source DB/storage reimport.
      LEONAID_RESTORE_START_APP=false run_pilot_restore --resume
      preserved=$(restore_compose exec -T core-postgres psql --username leonaid --dbname leonaid \
        --tuples-only --no-align --command "SELECT value FROM restore_resume_probe")
      [ "$preserved" = preserve-on-resume ]
      # Verify phase completion still permits the intentional application start.
      LEONAID_RESTORE_START_APP=true run_pilot_restore --resume
      survey_probe restore_compose online-restic
      echo 'pilot-survey-recovery: interrupted reapplication resumed without reimport; original marker preserved'
    fi
    restore_compose --profile '*' down --volumes --remove-orphans
    [ -z "$(docker volume ls -q --filter "label=com.docker.compose.project=$restore_project")" ]
    LEONAID_SURVEY_ERASURE_REQUIRED_THROUGH=$valid_cutoff
    echo "pilot-survey-recovery: $invalid input rejected; old survey/object verified offline"
  done
  LEONAID_SURVEY_ERASURE_CHECKPOINT=$valid_checkpoint
fi
run_pilot_restore
if [ "$mode" = surveys ]; then
  survey_probe restore_compose online-restic
  mkdir -p "$root/.artifacts/pilot-surveys"
  python3 - "$workspace/restic-recovery-proof.json" "$root/.artifacts/pilot-surveys/recovery-proof.json" "$suffix" <<'REPORT'
import json
from pathlib import Path
import sys
result = json.loads(Path(sys.argv[1]).read_text())
result.update({
    "run": sys.argv[3],
    "actualPilotRestoreWrapper": True,
    "sourceContainersAndVolumesRemovedBeforeAllRestores": True,
    "doctorRanWithNetworkNoneAfterSourceRemoval": True,
    "rejectedInputs": ["missing", "tampered", "wrong-key", "wrong-installation", "stale"],
    "eachRejectionVerifiedOriginalSqlAnswerAndExactExportObjectOffline": True,
    "eachRejectionUsedFreshTargetVolumes": True,
    "validCheckpointAllowsNoBuildApplicationStartup": True,
    "interruptedReapplicationResumedWithoutReimport": True,
    "limitations": [
        "Checkpoint and cutoff were explicitly retained before source removal; automatic newest-checkpoint provenance across unexpected host loss remains open",
        "Encrypted S3-compatible Restic storage is outside the source project but on the same Docker host",
        "Preceding-backup compatibility through the pilot wrapper remains open",
    ],
})
Path(sys.argv[2]).write_text(json.dumps(result, indent=2) + "\n")
REPORT
  echo "pilot-survey-recovery: valid checkpoint removed post-backup deleted content before startup"
fi
restore_compose exec -T core-postgres psql \
  --username "${CORE_POSTGRES_USER:-leonaid}" \
  --dbname "${CORE_POSTGRES_DB:-leonaid}" \
  --tuples-only --no-align \
  --command "SELECT value FROM pilot_operator_probe" |
  grep -Fx "core-operator-backup" >/dev/null
restore_compose exec -T twenty-postgres psql \
  --username "${TWENTY_POSTGRES_USER:-twenty}" \
  --dbname "${TWENTY_POSTGRES_DB:-default}" \
  --tuples-only --no-align \
  --command "SELECT value FROM public.pilot_operator_probe" |
  grep -Fx "twenty-operator-backup" >/dev/null
docker run --rm \
  --volume "${restore_project}_rustfs-data:/data:ro" \
  "$ALPINE_IMAGE" \
  grep -Fx "rustfs-operator-backup" /data/pilot-operator-probe >/dev/null
docker run --rm \
  --volume "${restore_project}_twenty-server-data:/data:ro" \
  "$ALPINE_IMAGE" \
  grep -Fx "twenty-storage-operator-backup" /data/pilot-operator-probe >/dev/null
fi

if runs deploy; then
  echo "pilot-deployment-test: OK: contract, empty start and real deployment doctor proven"
  echo "pilot-deployment-test: OK: operator deploy is manifest-bound, fail-closed and build-free"
  echo "pilot-deployment-test: OK: operator upgrade enforces a known schema, backup, maintenance and migrations"
fi
if runs recovery; then
  echo "pilot-deployment-test: OK: the full upgrade path keeps its recovery point, the nightly backup copies it offsite"
  echo "pilot-deployment-test: OK: operator backup/restore preserves four real data components"
fi
echo "pilot-deployment-test: OK: part $part"
