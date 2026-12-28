#!/bin/sh
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/infra/locks/images.env"

source_project=${LEONAID_BACKUP_SOURCE_PROJECT:-}
target_project=${LEONAID_RESTORE_PROJECT:-}
confirm=${LEONAID_RESTORE_CONFIRM:-}
repository=${LEONAID_BACKUP_REPOSITORY:-}
password_file=${LEONAID_BACKUP_PASSWORD_FILE:-}
credentials_file=${LEONAID_BACKUP_CREDENTIALS_FILE:-}
compose_file="$root/infra/compose/compose.yml"
compose_overlay=${LEONAID_RESTORE_COMPOSE_OVERLAY:-}
compose_overlay_secondary=${LEONAID_RESTORE_COMPOSE_OVERLAY_SECONDARY:-}
recovery_overlay_list=${LEONAID_RESTORE_COMPOSE_OVERLAY_LIST:-}
env_file=${LEONAID_ENV_FILE:-"$root/.env.local"}
topology=${LEONAID_RESTORE_TOPOLOGY:-legacy}
restore_scope=${LEONAID_RESTORE_SCOPE:-full}
case "$topology" in legacy|emdash) ;; *) echo "restore: ERROR: unknown topology" >&2; exit 1 ;; esac
restore_no_build=${LEONAID_RESTORE_NO_BUILD:-false}
restore_profile=${LEONAID_RESTORE_PROFILE:-dev-mail}
reserve_test_networks=${LEONAID_RESTORE_RESERVE_TEST_NETWORKS:-false}
# Twenty runs five Nest processes on every start (setup, upgrade, cache
# flush, cron registration, server); at cpus: 2 that takes ~9 minutes, so
# waits that may include twenty-server share the pilot timeout of ./leonaid.
wait_timeout=${LEONAID_PILOT_WAIT_TIMEOUT:-900}
fail() {
  echo "restore: ERROR: $*" >&2
  exit 1
}
case "$restore_scope" in full|cms) ;; *) fail "unknown restore scope" ;; esac
if [ "$restore_scope" = cms ]; then
  [ "$topology" = emdash ] || fail "CMS-only restore requires EmDash topology"
fi
# The CMS recovery operator runs from the verified campaign-site image
# (infra/backup/cms-operators.yml): a production checkout has no node_modules
# and no upstream Node image (with its bundled npm) is ever started.
if [ "$topology" = emdash ]; then
  [ -n "${LEONAID_RESTORE_CMS_IMAGE:-}" ] || fail "EmDash restore requires an explicit verified CMS image"
fi
if [ "$restore_scope" = cms ]; then
  [ "${LEONAID_RESTORE_RESUME:-false}" = false ] || fail "CMS-only restore cannot resume"
fi
stage=$(mktemp -d)
cleanup() {
  status=$?
  rm -rf "$stage"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

. "$root/tools/backup/compose-overlays.sh"
validate_recovery_overlays

[ -f "$env_file" ] || fail "environment file missing"
[ -n "$source_project" ] || fail "LEONAID_BACKUP_SOURCE_PROJECT missing"
[ -n "$target_project" ] || fail "LEONAID_RESTORE_PROJECT missing"
[ -n "$repository" ] || fail "LEONAID_BACKUP_REPOSITORY missing"
[ -n "$password_file" ] || fail "LEONAID_BACKUP_PASSWORD_FILE missing"
if [ -n "$compose_overlay" ]; then
  compose_overlay=$(cd "$(dirname "$compose_overlay")" && pwd)/$(basename "$compose_overlay")
  case "$compose_overlay" in
    "$root"/*) ;;
    *) fail "restore Compose overlay must be inside the repository" ;;
  esac
  [ -f "$compose_overlay" ] || fail "restore Compose overlay missing"
fi
if [ -n "$compose_overlay_secondary" ]; then
  [ -n "$compose_overlay" ] ||
    fail "secondary restore Compose overlay requires a primary overlay"
  compose_overlay_secondary=$(
    cd "$(dirname "$compose_overlay_secondary")" &&
      pwd
  )/$(basename "$compose_overlay_secondary")
  case "$compose_overlay_secondary" in
    "$root"/*) ;;
    *) fail "secondary restore Compose overlay must be inside the repository" ;;
  esac
  [ -f "$compose_overlay_secondary" ] ||
    fail "secondary restore Compose overlay missing"
fi

safety_arguments=""
if [ "${LEONAID_BACKUP_ALLOW_LOCAL_TEST:-false}" = "true" ]; then
  safety_arguments="--allow-local-test"
fi
docker run --rm \
  -v "$root:/workspace:ro" \
  -v "$password_file:/run/secrets/restic-password:ro" \
  "$PYTHON_IMAGE" \
  python /workspace/tools/backup/safety.py restore \
  --source-project "$source_project" \
  --target-project "$target_project" \
  --repository "$repository" \
  --password-file /run/secrets/restic-password \
  --confirm "$confirm" \
  $safety_arguments

compose() {
  if [ "$topology" = emdash ]; then
    set -- --file "$root/infra/backup/cms-operators.yml" "$@"
  fi
  if [ -n "$recovery_overlay_list" ]; then
    validate_recovery_overlays
    overlay_arguments=""
    while IFS= read -r relative || [ -n "$relative" ]; do
      overlay_arguments="$overlay_arguments --file $relative"
    done < "$recovery_overlay_list"
    (cd "$root" && docker compose --project-name "$target_project" --env-file "$env_file" \
      --file "$compose_file" $overlay_arguments "$@")
    return
  fi
  if [ -n "$compose_overlay_secondary" ]; then
    docker compose \
      --project-name "$target_project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$compose_overlay" \
      --file "$compose_overlay_secondary" \
      "$@"
  elif [ -n "$compose_overlay" ]; then
    docker compose \
      --project-name "$target_project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$compose_overlay" \
      "$@"
  else
    docker compose \
      --project-name "$target_project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      "$@"
  fi
}

if [ "$topology" = emdash ]; then
  # Resolve the image once to its immutable ID before the first Compose call
  # and before any target volume exists.
  LEONAID_RESTORE_CMS_OPERATOR_IMAGE=$(/bin/sh "$root/tools/backup/verify-cms-image.sh" "$root" \
    "$LEONAID_RESTORE_CMS_IMAGE")
  export LEONAID_RESTORE_CMS_OPERATOR_IMAGE
  echo "restore: explicit CMS image identity verified before target volume creation; activation remains closed"
fi

state_file="${LEONAID_RESTORE_STATE_FILE:-$env_file.restore-state.json}"
resume=${LEONAID_RESTORE_RESUME:-false}
compose config --format json >"$stage/compose.json"
restore_state() {
  action=$1
  shift
  python3 "$root/tools/backup/restore-state.py" "$action" \
    --state "$state_file" --config "$stage/compose.json" \
    --source "$source_project" --target "$target_project" --repository "$repository" \
    --expected-manifest "${LEONAID_RESTORE_EXPECTED_MANIFEST:-}" "$@"
}
if [ "$resume" = true ]; then
  restore_state check
else

if [ -n "$(docker ps -aq \
  --filter "label=com.docker.compose.project=$target_project")" ]; then
  fail "restore target already has containers"
fi
if [ -n "$(docker volume ls -q \
  --filter "label=com.docker.compose.project=$target_project")" ]; then
  fail "restore target already has volumes"
fi

# A test harness that needs two overlays reserves the target's networks itself
# (the in-restore reservation supports exactly one). Only local tests may do
# so; the container and volume checks above still prove the target is empty.
if [ "${LEONAID_RESTORE_NETWORKS_PRERESERVED:-false}" = true ]; then
  [ "${LEONAID_BACKUP_ALLOW_LOCAL_TEST:-false}" = true ] ||
    [ "${LEONAID_RESTORE_ISOLATED_PILOT_TEST:-false}" = true ] ||
    fail "pre-reserved networks are allowed only in the local or isolated pilot test"
  [ -n "$(docker network ls -q --filter "label=com.docker.compose.project=$target_project")" ] ||
    fail "pre-reserved networks missing"
elif [ -n "$(docker network ls -q --filter "label=com.docker.compose.project=$target_project")" ]; then
  fail "restore target already has networks"
fi

if [ "$reserve_test_networks" = true ]; then
  [ "${LEONAID_BACKUP_ALLOW_LOCAL_TEST:-false}" = true ] ||
    fail "network reservation is allowed only in the local test"
  [ -n "$compose_overlay" ] ||
    fail "network reservation requires a primary Compose overlay"
  [ -z "$compose_overlay_secondary" ] && [ -z "$recovery_overlay_list" ] ||
    fail "network reservation supports exactly one test overlay"
  compose --profile '*' config --format json |
    python3 "$root/tools/testing/reserve_compose_networks.py" \
      "$target_project" "$compose_overlay"
  compose config --format json >"$stage/compose.json"
fi

# restic reads restic_repository: the configured (offsite) repository, or
# the host-local recovery repository of ./leonaid upgrade when that holds the
# confirmed manifest's snapshot (select_snapshot below).
restic_repository=$repository
local_repository=false
use_restic_repository() {
  restic_repository=$1
  case "$restic_repository" in
    /*) local_repository=true ;;
    *) local_repository=false ;;
  esac
}
use_restic_repository "$repository"

restic_run() {
  restic_command=$1
  shift
  if [ "$local_repository" = "true" ]; then
    if [ -n "$credentials_file" ]; then
      [ -f "$credentials_file" ] || fail "backup credentials file missing"
      docker run --rm \
        --user "$(id -u):$(id -g)" \
        -e RESTIC_CACHE_DIR=/tmp/restic-cache \
        -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        -e RESTIC_REPOSITORY=/repository \
        --env-file "$credentials_file" \
        -v "$password_file:/run/secrets/restic-password:ro" \
        -v "$stage:/restore" \
        -v "$restic_repository:/repository" \
        "$RESTIC_IMAGE" "$restic_command" "$@"
    else
      docker run --rm \
        --user "$(id -u):$(id -g)" \
        -e RESTIC_CACHE_DIR=/tmp/restic-cache \
        -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        -e RESTIC_REPOSITORY=/repository \
        -v "$password_file:/run/secrets/restic-password:ro" \
        -v "$stage:/restore" \
        -v "$restic_repository:/repository" \
        "$RESTIC_IMAGE" "$restic_command" "$@"
    fi
  else
    if [ -n "$credentials_file" ]; then
      [ -f "$credentials_file" ] || fail "backup credentials file missing"
      # host-write-user: restic restores the recorded owners, which needs root
      docker run --rm \
        -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        -e "RESTIC_REPOSITORY=$restic_repository" \
        --env-file "$credentials_file" \
        -v "$password_file:/run/secrets/restic-password:ro" \
        -v "$stage:/restore" \
        "$RESTIC_IMAGE" "$restic_command" "$@"
    else
      # host-write-user: restic restores the recorded owners, which needs root
      docker run --rm \
        -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        -e "RESTIC_REPOSITORY=$restic_repository" \
        -v "$password_file:/run/secrets/restic-password:ro" \
        -v "$stage:/restore" \
        "$RESTIC_IMAGE" "$restic_command" "$@"
    fi
  fi
}

# Every snapshot since this release carries the SHA-256 of its manifest as a
# tag (backup.sh): the restore takes exactly the confirmed manifest's
# snapshot, also when newer backups exist. The upgrade's recovery point may
# exist on this host only (its offsite copy follows the upgrade), and a
# local restore is faster anyway: the recovery repository comes first.
# Older snapshots have no such tag; then the newest snapshot is taken, and
# the manifest comparison below refuses a mismatch as before.
snapshot_tags="leonaid-$source_project"
has_snapshot() {
  restic_run snapshots --json --host "$source_project" --tag "$1" 2>/dev/null |
    grep -q '"id"'
}
if [ -n "${LEONAID_RESTORE_EXPECTED_MANIFEST:-}" ]; then
  manifest_tag="manifest-$(sha256sum "$LEONAID_RESTORE_EXPECTED_MANIFEST" | cut -d ' ' -f 1)"
  recovery_repository=${LEONAID_RESTORE_RECOVERY_REPOSITORY:-}
  if [ -n "$recovery_repository" ] && [ -f "$recovery_repository/config" ]; then
    use_restic_repository "$recovery_repository"
    if has_snapshot "leonaid-$source_project,$manifest_tag"; then
      snapshot_tags="leonaid-$source_project,$manifest_tag"
      echo "restore: the recovery point is in the local recovery repository $recovery_repository"
    else
      use_restic_repository "$repository"
    fi
  fi
  if [ "$snapshot_tags" = "leonaid-$source_project" ] &&
    has_snapshot "leonaid-$source_project,$manifest_tag"; then
    snapshot_tags="leonaid-$source_project,$manifest_tag"
    echo "restore: the recovery point is in the offsite repository"
  fi
fi
restic_run restore latest \
  --host "$source_project" \
  --tag "$snapshot_tags" \
  --target /restore

backup_root=$(find "$stage" -type f -name manifest.json -print | head -n 1)
[ -n "$backup_root" ] || fail "backup manifest missing"
backup_root=$(dirname "$backup_root")

docker run --rm \
  --env-file "$env_file" \
  -e PYTHONPATH=/workspace \
  -v "$root:/workspace:ro" \
  -v "$backup_root:/backup:ro" \
  "$PYTHON_IMAGE" \
  python /workspace/tools/backup/manifest.py /backup \
    --source-project "$source_project" --topology "$topology" --require-cms-key

if [ -n "${LEONAID_RESTORE_EXPECTED_MANIFEST:-}" ]; then
  cmp -s "$backup_root/manifest.json" "$LEONAID_RESTORE_EXPECTED_MANIFEST" ||
    fail "Restic backup does not match the confirmed manifest"
fi

restore_volumes="rustfs-data"
if [ "$restore_scope" = full ]; then restore_volumes="twenty-server-data rustfs-data"; fi
for volume in $restore_volumes; do
  docker volume create \
    --label "com.docker.compose.project=$target_project" \
    --label "com.docker.compose.volume=$volume" \
    "${target_project}_$volume" >/dev/null
done
if [ "$topology" = emdash ]; then
  docker volume create \
    --label "com.docker.compose.project=$target_project" \
    --label "com.docker.compose.volume=cms-bootstrap-state" \
    "${target_project}_cms-bootstrap-state" >/dev/null
  docker run --rm --network none \
    -v "${target_project}_cms-bootstrap-state:/target" \
    -v "$backup_root:/backup:ro" "$ALPINE_IMAGE" \
    tar -C /target -xf /backup/cms-bootstrap-state.tar
fi
if [ "$restore_scope" = full ]; then
docker run --rm \
  -v "${target_project}_twenty-server-data:/target" \
  -v "$backup_root:/backup:ro" \
  "$ALPINE_IMAGE" \
  tar -C /target -xf /backup/twenty-storage.tar
fi
docker run --rm \
  -v "${target_project}_rustfs-data:/target" \
  -v "$backup_root:/backup:ro" \
  "$ALPINE_IMAGE" \
  tar -C /target -xf /backup/rustfs-data.tar
# The manifest verified caddy-data.tar above; restore-tls-state.sh decides
# whether the target takes the production TLS keys (N2).
. "$root/tools/backup/restore-tls-state.sh"
restore_tls_state "$backup_root" "$target_project" ||
  fail "TLS state of the source could not be restored"


if [ "$restore_scope" = full ]; then
compose up --detach --wait --wait-timeout "$wait_timeout" \
  core-postgres twenty-postgres rustfs
compose exec -T core-postgres pg_restore \
  --username "${CORE_POSTGRES_USER:-leonaid}" \
  --dbname "${CORE_POSTGRES_DB:-leonaid}" \
  --clean \
  --if-exists \
  --exit-on-error --single-transaction \
  --no-owner \
  --no-privileges \
  <"$backup_root/core.dump"
compose exec -T twenty-postgres pg_restore \
  --username "${TWENTY_POSTGRES_USER:-twenty}" \
  --dbname "${TWENTY_POSTGRES_DB:-default}" \
  --clean \
  --if-exists \
  --exit-on-error --single-transaction \
  --no-owner \
  --no-privileges \
  <"$backup_root/twenty.dump"
else
  compose up --detach --wait --wait-timeout "$wait_timeout" core-postgres rustfs
  echo "restore: CMS-only scope; Core and Twenty dumps/storage are not restored"
fi

if [ "$topology" = emdash ]; then
  compose run --rm --no-deps cms-recovery-operator provision
  compose exec -T core-postgres pg_restore \
    --username "${CORE_POSTGRES_USER:-leonaid}" --dbname emdash --role emdash \
    --exit-on-error --single-transaction --no-owner --no-privileges \
    <"$backup_root/emdash.dump"
  compose run --rm --no-deps cms-recovery-operator verify
  compose run --rm --no-deps cms-recovery-operator verify-application
fi

if [ "$restore_scope" = full ]; then
  restore_state prepare --manifest "$backup_root/manifest.json"
fi
fi

# This also gates START_APP=false: callers must not receive a successful restore
# and then accidentally start resurrected survey data themselves.
if [ "$restore_scope" = full ]; then
  . "$root/tools/backup/survey-erasure-gate.sh"
  apply_survey_erasure_gate
  restore_state verified
fi

if [ "$topology" = emdash ]; then
  echo "restore: CMS SQL and closed bootstrap recovered; application remains stopped pending release verification"
  exit 0
fi

if [ "${LEONAID_RESTORE_START_APP:-true}" = "true" ]; then
  restore_state starting
  if [ "$restore_no_build" = "true" ]; then
    if [ "$restore_profile" = "none" ]; then
      compose up --no-build --pull missing \
        --detach --wait --wait-timeout "$wait_timeout"
    else
      compose --profile "$restore_profile" up --no-build --pull missing \
        --detach --wait --wait-timeout "$wait_timeout"
    fi
  elif [ "$restore_profile" = "none" ]; then
    compose up --build --detach --wait --wait-timeout "$wait_timeout"
  else
    compose --profile "$restore_profile" up --build \
      --detach --wait --wait-timeout "$wait_timeout"
  fi
fi

if [ "${LEONAID_RESTORE_START_APP:-true}" = "true" ]; then restore_state complete; fi

echo "restore: OK: $source_project was restored into $target_project"
