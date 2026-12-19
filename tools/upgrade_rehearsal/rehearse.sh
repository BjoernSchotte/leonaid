#!/bin/sh
# Release rehearsal: the job the staging VM did, on a CI runner.
#
# Installs the newest published release the way an operator sets up a staging
# host: its own checkout at the release tag, its published images and release
# files, pilot-install with the Mailpit relay and edge TLS, the System Admin,
# the CMS with its editor setup, and an action as data. Then it runs exactly
# the production upgrade, ./leonaid upgrade, to the edge build (the release
# files CI published for main) and checks that the installation serves and
# kept its data. ./leonaid release refuses a commit without this check.
#
# Usage: rehearse.sh ROOT [--target-files DIR] [--require-commit SHA]
# --target-files takes the edge build's four release files from DIR (CI: the
# edge job's artifact, so a newer push cannot swap them mid-run) instead of
# the edge pre-release; --require-commit fails unless the edge build is
# exactly that commit.
set -eu

usage="usage: rehearse.sh ROOT [--target-files DIR] [--require-commit SHA]"
root=$(cd "${1:?$usage}" && pwd)
shift
required_commit=
target_files=
while [ "$#" -gt 0 ]; do
  case "$1" in
    --require-commit) required_commit=${2:?$usage}; shift 2 ;;
    --target-files) target_files=$(cd "${2:?$usage}" && pwd); shift 2 ;;
    *) echo "$usage" >&2; exit 64 ;;
  esac
done
. "$root/infra/locks/images.env"
repository=${LEONAID_RELEASE_REPOSITORY:-BjoernSchotte/leonaid}
download=https://github.com/$repository/releases/download
suffix=$(printf %s "$root" | cksum | cut -d ' ' -f 1)-$$
project=leonaid-staging-test-rehearsal-$suffix
backup_container=leonaid-rehearsal-backup-$suffix
work=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/leonaid-rehearsal.XXXXXX")
chmod 700 "$work"
checkout=$work/checkout
env_file=$work/staging.env
admin=rehearsal-admin@leonaid.org
log() { echo "upgrade-rehearsal: $*"; }

# Loopback ports for the proxy (80, 443) and the Twenty admin UI: no fixed
# port on a shared host.
set -- $(python3 -c 'import socket
s = [socket.socket() for _ in range(3)]
for x in s: x.bind(("127.0.0.1", 0))
print(" ".join(str(x.getsockname()[1]) for x in s))')
https_port=$1
http_port=$2
twenty_admin_port=$3

project_compose() {
  docker compose --project-name "$project" --env-file "$env_file" \
    --file "$checkout/infra/compose/compose.yml" \
    --file "$checkout/infra/pilot/compose.yml" \
    --file "$overlay" "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ] && [ -f "$env_file" ] && [ -n "${overlay:-}" ]; then
    log "diagnosis of the failed installation:" >&2
    project_compose --profile '*' ps --all >&2 || true
    project_compose --profile '*' logs --no-color --tail=40 >&2 || true
  fi
  if [ -f "$env_file" ] && [ -n "${overlay:-}" ]; then
    project_compose --profile '*' down --volumes --remove-orphans >/dev/null 2>&1 || status=1
  fi
  docker rm --force "$backup_container" >/dev/null 2>&1 || true
  docker volume rm "$backup_container" >/dev/null 2>&1 || true
  if [ "${alert_files_owned:-false}" = true ]; then
    # host-write-user: the alert URL files belong to Alertmanager's UID 65534.
    docker run --rm --volume "$work:/secrets" "$ALPINE_IMAGE" \
      rm -f /secrets/alert-webhook-url /secrets/alert-heartbeat-url >/dev/null 2>&1 || true
  fi
  rm -rf "$work"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

# The value of KEY in an env file.
value() { sed -n "s/^$1=//p" "$2" | tail -n 1; }

# --- the two releases ------------------------------------------------------
from=$(curl --fail --silent --show-error --head --location --output /dev/null \
  --write-out '%{url_effective}' "https://github.com/$repository/releases/latest")
from=${from##*/releases/tag/}
case "$from" in v[0-9]*) ;; *) log "ERROR: no newest release ($from)" >&2; exit 1 ;; esac
files="release-images.env release-manifest.json release-manifest-cms.json SHA256SUMS"
for release in "$from" edge; do
  mkdir -p "$work/files/$release"
  for name in $files; do
    if [ "$release" = edge ] && [ -n "$target_files" ]; then
      cp "$target_files/$name" "$work/files/edge/$name"
    else
      curl --fail --silent --show-error --location --retry 3 \
        --output "$work/files/$release/$name" "$download/$release/$name"
    fi
  done
  (cd "$work/files/$release" && sha256sum --check --quiet SHA256SUMS)
done
from_commit=$(value LEONAID_RELEASE_COMMIT "$work/files/$from/release-images.env")
to_commit=$(value LEONAID_RELEASE_COMMIT "$work/files/edge/release-images.env")
if [ -n "$required_commit" ] && [ "$to_commit" != "$required_commit" ]; then
  log "ERROR: the edge build is $to_commit, not $required_commit; a newer push replaced it and rehearses itself" >&2
  exit 1
fi
log "rehearses $from ($from_commit) -> edge ($to_commit)"

# The operator's checkout at the release tag. Its origin is a private mirror
# whose main is the edge commit, as GitHub's would be.
git clone --quiet --bare "$root" "$work/origin.git"
git -C "$work/origin.git" update-ref refs/heads/main "$to_commit"
git clone --quiet "$work/origin.git" "$checkout"
git -C "$checkout" checkout --quiet --detach "$from"
[ "$(git -C "$checkout" rev-parse HEAD)" = "$from_commit" ] || {
  log "ERROR: $from does not point at its release commit" >&2
  exit 1
}

# --- external services of the operator --------------------------------------
log "starts the backup target"
docker volume create "$backup_container" >/dev/null
# host-write-user: a named volume of the backup target, no host path.
docker run --detach --name "$backup_container" \
  --env RUSTFS_ACCESS_KEY=rehearsal-backup-access \
  --env RUSTFS_SECRET_KEY=rehearsal-backup-secret-key \
  --volume "$backup_container:/data" \
  --health-cmd 'curl --fail http://localhost:9000/health' \
  --health-interval 2s --health-retries 30 "$RUSTFS_IMAGE" /data >/dev/null
until [ "$(docker inspect --format '{{.State.Health.Status}}' "$backup_container")" = healthy ]; do
  sleep 1
done
backup_ip=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$backup_container")
docker run --rm --network container:"$backup_container" \
  --env AWS_ACCESS_KEY_ID=rehearsal-backup-access \
  --env AWS_SECRET_ACCESS_KEY=rehearsal-backup-secret-key \
  --entrypoint python "$(value LEONAID_CORE_IMAGE "$work/files/$from/release-images.env")" \
  -c "import boto3; boto3.client('s3', endpoint_url='http://127.0.0.1:9000', region_name='us-east-1').create_bucket(Bucket='leonaid-rehearsal')"

# --- the staging env file, as the operator writes it -------------------------
log "writes the staging env file with pilot-secrets"
"$checkout/leonaid" pilot-secrets --output "$env_file" >/dev/null
printf '%s\n' https://alerts.leonaid.org/rehearsal >"$work/alert-webhook-url"
printf '%s\n' https://heartbeat.leonaid.org/rehearsal >"$work/alert-heartbeat-url"
printf '%s\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')" >"$work/restic-password"
printf '%s\n' AWS_ACCESS_KEY_ID=rehearsal-backup-access \
  AWS_SECRET_ACCESS_KEY=rehearsal-backup-secret-key \
  AWS_DEFAULT_REGION=us-east-1 AWS_REGION=us-east-1 >"$work/backup-s3.env"
printf 'TWENTY_BOOTSTRAP_EMAIL=rehearsal-crm@leonaid.org\nTWENTY_BOOTSTRAP_PASSWORD=%s\n' \
  "$(python3 -c 'import secrets; print(secrets.token_hex(16))')" >"$work/twenty-bootstrap.env"
mkdir -p "$work/evidence"
mailpit_auth="rehearsal:$(python3 -c 'import secrets; print(secrets.token_hex(12))')"
python3 - "$env_file" "$work/files/$from/release-images.env" <<PY
import pathlib, secrets, sys
env, pins = map(pathlib.Path, sys.argv[1:])
values = dict(
    line.split("=", 1) for line in pins.read_text().splitlines()
    if line.startswith("LEONAID_") and "=" in line
)
values.update({
    "LEONAID_DEPLOYMENT_STAGE": "staging",
    "LEONAID_COMPOSE_PROJECT": "$project",
    "LEONAID_CLUB_NAME": "Lions Club Rehearsal",
    "LEONAID_PUBLIC_DOMAIN": "rehearsal.leonaid.org",
    "LEONAID_PUBLIC_BASE_URL": "https://rehearsal.leonaid.org",
    "LEONAID_ALLOWED_ORIGINS": "https://rehearsal.leonaid.org",
    "TWENTY_ADMIN_PORT": "$twenty_admin_port",
    "CADDY_ACME_EMAIL": "operations@leonaid.org",
    "LEONAID_VAPID_SUBJECT": "mailto:operations@leonaid.org",
    "LEONAID_CMS_ENABLED": "false",
    "RUSTFS_BUCKET": "leonaid-staging-rehearsal",
    "RESTIC_REPOSITORY": "s3:http://$backup_ip:9000/leonaid-rehearsal",
    "LEONAID_BACKUP_MANIFEST_PATH": "$work/evidence/latest-backup-manifest.json",
    "LEONAID_MONITORED_DISK_PATH": "$work",
    "LEONAID_ALERT_WEBHOOK_URL_FILE": "$work/alert-webhook-url",
    "LEONAID_ALERT_HEARTBEAT_URL_FILE": "$work/alert-heartbeat-url",
    "MAIL_HEALTH_URL": "https://rehearsal.leonaid.org/_health",
    "MAIL_SMTP_HOST": "mailpit",
    "MAIL_FROM": "LeonAid <noreply@leonaid.org>",
    "MAIL_ENVELOPE_FROM": "bounces@leonaid.org",
    "MAIL_REPLY_TO": "support@leonaid.org",
    "MAIL_SMTP_USERNAME": "rehearsal",
    "MAIL_SMTP_PASSWORD": secrets.token_hex(16),
    "TWENTY_MAIL_FROM_ADDRESS": "crm@leonaid.org",
})
extra = {
    "LEONAID_EDGE_TLS": "true",
    "LEONAID_STAGING_MAILPIT": "true",
    "LEONAID_STAGING_MAILPIT_UI_AUTH": "$mailpit_auth",
    "MAIL_SMTP_CA_FILE": "/run/leonaid-staging-mail/ca.pem",
}
lines = []
for line in env.read_text().splitlines():
    key = line.split("=", 1)[0]
    if "=" in line and key in values:
        line = f"{key}={values.pop(key)}"
    elif "=" in line and key in extra:
        line = f"{key}={extra.pop(key)}"
    lines.append(line)
lines += [f"{k}={v}" for k, v in extra.items()]
env.write_text("\n".join(lines) + "\n")
PY
chmod 600 "$env_file" "$work/restic-password" "$work/backup-s3.env" "$work/twenty-bootstrap.env"
# As in the runbook: Alertmanager runs as nobody (65534) and reads both URL
# files, private (0400) to that account.
# host-write-user: chown to the Alertmanager uid requires root
docker run --rm --volume "$work:/secrets" "$ALPINE_IMAGE" sh -eu -c \
  'chown 65534:65534 /secrets/alert-webhook-url /secrets/alert-heartbeat-url
chmod 0400 /secrets/alert-webhook-url /secrets/alert-heartbeat-url'
# The cleanup removes $work; the two files belong to 65534 then.
alert_files_owned=true
if grep -q '__[A-Z0-9_]*__' "$env_file"; then
  log "ERROR: placeholders remain in the env file" >&2
  exit 1
fi

# Test overlay (allowed for leonaid-staging-test-* projects only): loopback
# ports for the proxy, and Mailpit's UI unpublished (an isolated test may
# publish nothing else; the client reads Mailpit inside its container). It
# sets no image, so the pins the upgrade writes are what runs. It lives in a
# folder below the checkout's ignored .artifacts (migrate-cms.sh admits only
# that place).
mkdir -p "$checkout/.artifacts/rehearsal"
overlay=$checkout/.artifacts/rehearsal/overlay.yml
cat >"$overlay" <<YAML
services:
  proxy:
    ports: !override
      - "127.0.0.1:$http_port:80"
      - "127.0.0.1:$https_port:443"
  mailpit:
    ports: !reset []
YAML
# Explicit free subnets for the project's networks, reserved before
# pilot-install creates them: a host with many stacks runs out of Docker's
# default address pools (as tools/pilot_install/test.sh does).
LEONAID_TEST_EXTRA_NETWORKS=mail-egress,crm-admin \
  python3 "$root/tools/surveys/network_override.py" "$work/networks.yml" >/dev/null
python3 - "$work/networks.yml" "$overlay" <<'PY'
import pathlib, sys
networks = pathlib.Path(sys.argv[1]).read_text().split("\nnetworks:\n", 1)[1]
target = pathlib.Path(sys.argv[2])
target.write_text(target.read_text() + "\nnetworks:\n" + networks)
PY
python3 - "$checkout/specs/leonaid-pilot/DECISIONS.md" "$work/accepted-decisions.md" <<'PY'
import pathlib, sys
lines = []
for line in pathlib.Path(sys.argv[1]).read_text().splitlines():
    if line.startswith("| PILOT-"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        d = cells[0]
        cells[6] = "EVID-REHEARSAL-" + d.removeprefix("PILOT-")
        cells[7] = "accepted"
        cells[8] = ("small_business" if d == "PILOT-TAX-001"
                    else "not_required" if d == "PILOT-INV-002" else "confirmed")
        line = "| " + " | ".join(cells) + " |"
    lines.append(line)
target = pathlib.Path(sys.argv[2])
target.write_text("\n".join(lines) + "\n")
target.chmod(0o600)
PY

export LEONAID_PILOT_TEST_COMPOSE_OVERLAY="$overlay"
export LEONAID_PILOT_TEST_DECISIONS_FILE="$work/accepted-decisions.md"
export LEONAID_PILOT_TEST_DOCTOR_NETWORK="container:$project-proxy-1"
export LEONAID_PILOT_TEST_CA_FILE=proxy-data
export LEONAID_STACK_LOCK="$work/stack.lock"
export LEONAID_STAGING_MAILPIT_UI_AUTH="$mailpit_auth"

# --- install the newest release ---------------------------------------------
project_compose --profile '*' config --format json |
  python3 "$root/tools/testing/reserve_compose_networks.py" "$project" "$overlay"
log "installs $from with pilot-install"
"$checkout/leonaid" pilot-install --env-file "$env_file" \
  --release-manifest "$work/files/$from/release-manifest.json" \
  --twenty-bootstrap-file "$work/twenty-bootstrap.env" \
  --password-file "$work/restic-password" --credentials-file "$work/backup-s3.env"
# Its output names the address, which the public CI evidence must not carry
# (tools/ci/sanitize_artifacts.py accepts only .invalid addresses): keep it in
# the work folder and print it without the address.
"$checkout/leonaid" pilot-create-system-admin --env-file "$env_file" \
  --email "$admin" --display-name "Rehearsal Admin" >"$work/system-admin.log" 2>&1 || {
  sed "s/$admin/<rehearsal admin>/g" "$work/system-admin.log" >&2
  exit 1
}
sed "s/$admin/<rehearsal admin>/g" "$work/system-admin.log"

client() {
  (cd "$root" && LEONAID_REHEARSAL_ACTION_FILE=$work/action-id python3 -m tools.upgrade_rehearsal.client "$1" \
    https://rehearsal.leonaid.org "$https_port" "$project-mailpit-1" "$admin")
}
cms_provision() {
  "$checkout/leonaid" pilot-cms-provision --env-file "$env_file" \
    --backup-manifest "$work/evidence/latest-backup-manifest.json" \
    --release-manifest "$work/files/$from/release-manifest-cms.json" "$@"
}
log "provisions the CMS of $from"
# As the runbook says: install without the CMS, then switch it on.
sed -i 's/^LEONAID_CMS_ENABLED=false$/LEONAID_CMS_ENABLED=true/' "$env_file"
set +e
cms_provision --system-admin-email "$admin"
provision_status=$?
set -e
[ "$provision_status" -eq 75 ] || {
  log "ERROR: pilot-cms-provision did not stop for the editor setup ($provision_status)" >&2
  exit 1
}
client cms-setup
cms_provision
client seed
"$checkout/leonaid" pilot-backup --env-file "$env_file" \
  --backup-manifest "$work/evidence/latest-backup-manifest.json" \
  --password-file "$work/restic-password" --credentials-file "$work/backup-s3.env"

# --- the production upgrade --------------------------------------------------
cat >"$work/upgrade.env" <<ENV
LEONAID_CHECKOUT=$checkout
LEONAID_ENV_FILE=$env_file
LEONAID_BACKUP_MANIFEST=$work/evidence/latest-backup-manifest.json
LEONAID_RESTIC_PASSWORD_FILE=$work/restic-password
LEONAID_BACKUP_CREDENTIALS_FILE=$work/backup-s3.env
LEONAID_TWENTY_BOOTSTRAP_FILE=$work/twenty-bootstrap.env
LEONAID_RELEASES_DIRECTORY=$work/releases
# The opt-in that keeps production off the edge channel.
LEONAID_UPGRADE_CHANNEL=edge
ENV
mkdir -p "$work/releases"
chmod 700 "$work/releases"
log "upgrades $from -> edge ($to_commit) with ./leonaid upgrade"
started=$(date +%s)
LEONAID_RELEASE_DOWNLOAD_URL="file://$work/files" \
  "$checkout/leonaid" upgrade --channel edge --config "$work/upgrade.env"
log "the upgrade took $(($(date +%s) - started)) s"

[ "$(git -C "$checkout" rev-parse HEAD)" = "$to_commit" ] || {
  log "ERROR: the checkout is not at the edge commit after the upgrade" >&2
  exit 1
}
# ./leonaid upgrade writes images by digest alone (upgrade.py merge-pins), so
# compare what follows the last "@".
for key in LEONAID_CORE_IMAGE LEONAID_CAMPAIGN_SITE_IMAGE LEONAID_RELEASE_COMMIT; do
  written=$(value "$key" "$env_file")
  wanted=$(value "$key" "$work/files/edge/release-images.env")
  [ -n "$wanted" ] && [ "${written##*@}" = "${wanted##*@}" ] || {
    log "ERROR: $key in the env file is not the edge build's" >&2
    exit 1
  }
done
client verify
log "OK: $from upgraded to $to_commit, serves and kept its data"
