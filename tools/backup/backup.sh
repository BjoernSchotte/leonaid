#!/bin/sh
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/infra/locks/images.env"

project=${LEONAID_COMPOSE_PROJECT:?LEONAID_COMPOSE_PROJECT is required (use ./leonaid, never a default project)}
repository=${LEONAID_BACKUP_REPOSITORY:-}
password_file=${LEONAID_BACKUP_PASSWORD_FILE:-}
credentials_file=${LEONAID_BACKUP_CREDENTIALS_FILE:-}
compose_file="$root/infra/compose/compose.yml"
compose_overlay=${LEONAID_BACKUP_COMPOSE_OVERLAY:-}
compose_overlay_secondary=${LEONAID_BACKUP_COMPOSE_OVERLAY_SECONDARY:-}
recovery_overlay_list=${LEONAID_BACKUP_COMPOSE_OVERLAY_LIST:-}
env_file=${LEONAID_ENV_FILE:-"$root/.env.local"}
topology=${LEONAID_BACKUP_TOPOLOGY:-legacy}
case "$topology" in legacy|emdash) ;; *) echo "backup: ERROR: unknown topology" >&2; exit 1 ;; esac
manifest_output=${LEONAID_BACKUP_MANIFEST_OUTPUT:-}
# The nightly backup reads every pack back (check --read-data) and prunes old
# snapshots. ./leonaid upgrade sets both to false: its recovery point gets a
# structural check only, so the downtime stays short; the next nightly run
# reads the data and applies the retention. The upgrade also tags its
# snapshot pre-upgrade: the retention keeps the newest three of those (and
# all of the last 30 days) whatever the daily/weekly rules say, so the
# recovery point of a failed upgrade is never pruned.
read_data=${LEONAID_BACKUP_READ_DATA:-true}
prune=${LEONAID_BACKUP_PRUNE:-true}
pre_upgrade=${LEONAID_BACKUP_PRE_UPGRADE:-false}
# The writers restart as soon as the archives are staged, before restic runs.
# With resume_wait=true the end of the backup also waits until they are
# healthy again. ./leonaid upgrade sets false: maintenance mode may keep
# Twenty stopped (then the api is not ready), and its deploy waits for every
# service anyway.
resume_wait=${LEONAID_BACKUP_RESUME_WAIT:-true}
for flag in "$read_data" "$prune" "$pre_upgrade" "$resume_wait"; do
  case "$flag" in
    true|false) ;;
    *) echo "backup: ERROR: LEONAID_BACKUP_READ_DATA, LEONAID_BACKUP_PRUNE, LEONAID_BACKUP_PRE_UPGRADE and LEONAID_BACKUP_RESUME_WAIT must be true or false" >&2; exit 1 ;;
  esac
done
# The recovery point of ./leonaid upgrade goes to a restic repository on the
# host's own disk (LEONAID_BACKUP_RECOVERY_REPOSITORY, an absolute path): no
# network in the maintenance window. The upgrade copies the snapshot to
# LEONAID_BACKUP_REPOSITORY afterwards (tools/backup/offsite-copy.sh); the
# safety rule "outside the VPS" applies to that repository.
recovery_repository=${LEONAID_BACKUP_RECOVERY_REPOSITORY:-}
# Writers listed here are frozen (docker pause) instead of stopped while the
# data is dumped and archived: a frozen process writes nothing, and thawing
# costs no restart. ./leonaid upgrade freezes an unchanged Twenty, whose
# restart takes a minute or more and which keeps running through the upgrade
# anyway; every other writer stops as before.
freeze_services=${LEONAID_BACKUP_FREEZE_SERVICES:-}
for service in $freeze_services; do
  case "$service" in
    twenty-server|twenty-worker) ;;
    *) echo "backup: ERROR: LEONAID_BACKUP_FREEZE_SERVICES takes twenty-server and twenty-worker only" >&2; exit 1 ;;
  esac
done
snapshot_tag=
if [ "$pre_upgrade" = true ]; then
  snapshot_tag=pre-upgrade
fi
manifest_output_tmp=
stage=$(mktemp -d)
writers_stopped=false
restart_services=""
frozen_services=""
restart_containers=""
# Twenty runs five Nest processes on every start (setup, upgrade, cache
# flush, cron registration, server); at cpus: 2 that takes ~9 minutes, so
# waits that may include twenty-server share the pilot timeout of ./leonaid.
wait_timeout=${LEONAID_PILOT_WAIT_TIMEOUT:-900}

fail() {
  echo "backup: ERROR: $*" >&2
  exit 1
}

# One time-stamped line per step, so a slow backup shows where the time goes.
step() {
  echo "[$(date '+%H:%M:%S')] backup: step: $1"
}
. "$root/tools/backup/compose-overlays.sh"
validate_recovery_overlays

[ -f "$env_file" ] || fail "environment file missing"
[ -n "$repository" ] || fail "LEONAID_BACKUP_REPOSITORY missing"
[ -n "$password_file" ] || fail "LEONAID_BACKUP_PASSWORD_FILE missing"
if [ -n "$compose_overlay" ]; then
  compose_overlay=$(cd "$(dirname "$compose_overlay")" && pwd)/$(basename "$compose_overlay")
  case "$compose_overlay" in
    "$root"/*) ;;
    *) fail "backup Compose overlay must be inside the repository" ;;
  esac
  [ -f "$compose_overlay" ] || fail "backup Compose overlay missing"
fi
if [ -n "$compose_overlay_secondary" ]; then
  [ -n "$compose_overlay" ] ||
    fail "secondary backup Compose overlay requires a primary overlay"
  compose_overlay_secondary=$(
    cd "$(dirname "$compose_overlay_secondary")" &&
      pwd
  )/$(basename "$compose_overlay_secondary")
  case "$compose_overlay_secondary" in
    "$root"/*) ;;
    *) fail "secondary backup Compose overlay must be inside the repository" ;;
  esac
  [ -f "$compose_overlay_secondary" ] ||
    fail "secondary backup Compose overlay missing"
fi
if [ -n "$manifest_output" ]; then
  case "$manifest_output" in
    /*) ;;
    *) fail "backup manifest output must be an absolute path" ;;
  esac
  [ -d "$(dirname "$manifest_output")" ] ||
    fail "directory for backup manifest output missing"
  manifest_output_tmp="$manifest_output.tmp.$$"
fi

compose() {
  if [ -n "$recovery_overlay_list" ]; then
    # Preserve list order by placing accumulated file arguments after the base.
    # Each invocation revalidates before Docker can act.
    validate_recovery_overlays
    overlay_arguments=""
    while IFS= read -r relative || [ -n "$relative" ]; do
      overlay_arguments="$overlay_arguments --file $relative"
    done < "$recovery_overlay_list"
    # Paths contain no whitespace/metacharacters after validation. Resolve
    # relative paths from root so roots containing spaces remain supported.
    (cd "$root" && docker compose --project-name "$project" --env-file "$env_file" \
      --file "$compose_file" $overlay_arguments --profile emdash "$@")
    return
  fi
  set -- --profile emdash "$@"
  if [ -n "$compose_overlay_secondary" ]; then
    docker compose \
      --project-name "$project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$compose_overlay" \
      --file "$compose_overlay_secondary" \
      "$@"
  elif [ -n "$compose_overlay" ]; then
    docker compose \
      --project-name "$project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      --file "$compose_overlay" \
      "$@"
  else
    docker compose \
      --project-name "$project" \
      --env-file "$env_file" \
      --file "$compose_file" \
      "$@"
  fi
}

# Start the stopped writers again as they were: `docker start` on the
# containers recorded before the stop. Compose (`up --no-deps`, `start`)
# would first wait for the depends_on health of services that are not
# running, such as a Twenty that maintenance mode keeps stopped during an
# upgrade, and fail. resume_writers returns at once; with resume_wait=true,
# await_writers waits until they are healthy (`compose start --wait` exists
# only since Compose v5, so `up --no-recreate --wait` does that).
resume_writers() {
  [ "$writers_stopped" = "true" ] || return 0
  writers_stopped=false
  resume_status=0
  if [ -n "$frozen_services" ]; then
    echo "backup: thawing frozen services:$frozen_services"
    if ! compose unpause $frozen_services >/dev/null 2>&1; then
      echo "backup: ERROR: frozen services failed to thaw (docker compose unpause$frozen_services)" >&2
      resume_status=1
    fi
  fi
  if [ -n "$restart_services" ]; then
    echo "backup: resuming previously running services:$restart_services"
    if [ -z "$restart_containers" ] ||
      ! docker start $restart_containers >/dev/null 2>&1; then
      echo "backup: ERROR: source services failed to resume; inspect service health before continuing" >&2
      resume_status=1
    fi
  fi
  return "$resume_status"
}

await_writers() {
  [ "$resume_wait" = "true" ] && [ -n "$restart_services" ] || return 0
  echo "backup: waiting until the resumed services are ready"
  if ! compose up --detach --no-deps --no-recreate --no-build --pull never \
    --wait --wait-timeout "$wait_timeout" $restart_services >/dev/null 2>&1; then
    echo "backup: ERROR: source services failed to resume; inspect service health before continuing" >&2
    return 1
  fi
}

cleanup() {
  status=$?
  if [ "$writers_stopped" = "true" ]; then
    if ! resume_writers || ! await_writers; then
      if [ "$status" -eq 0 ]; then status=1; fi
    fi
  fi
  if [ -n "$manifest_output_tmp" ]; then
    rm -f "$manifest_output_tmp"
  fi
  rm -rf "$stage"
  if [ "$status" -eq 0 ]; then
    echo "backup: OK: $project consistent, encrypted and integrity-checked; source services resumed"
  fi
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

safety_arguments=""
if [ "${LEONAID_BACKUP_ALLOW_LOCAL_TEST:-false}" = "true" ]; then
  safety_arguments="--allow-local-test"
fi
docker run --rm \
  -v "$root:/workspace:ro" \
  -v "$password_file:/run/secrets/restic-password:ro" \
  "$PYTHON_IMAGE" \
  python /workspace/tools/backup/safety.py backup \
  --project "$project" \
  --repository "$repository" \
  --password-file /run/secrets/restic-password \
  $safety_arguments

# restic writes to target_repository: the configured repository, or the
# host-local recovery repository of an upgrade.
target_repository=$repository
if [ -n "$recovery_repository" ]; then
  case "$recovery_repository" in
    /?*) ;;
    *) fail "LEONAID_BACKUP_RECOVERY_REPOSITORY must be an absolute path" ;;
  esac
  case "$recovery_repository/" in
    "$root"/*) fail "the recovery repository must live outside the checkout" ;;
  esac
  target_repository=$recovery_repository
fi
local_repository=false
case "$target_repository" in
  /*)
    local_repository=true
    (umask 077 && mkdir -p "$target_repository")
    ;;
esac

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
        -v "$target_repository:/repository" \
        -v "$stage:/input:ro" \
        "$RESTIC_IMAGE" "$restic_command" "$@"
    else
      docker run --rm \
        --user "$(id -u):$(id -g)" \
        -e RESTIC_CACHE_DIR=/tmp/restic-cache \
        -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        -e RESTIC_REPOSITORY=/repository \
        -v "$password_file:/run/secrets/restic-password:ro" \
        -v "$target_repository:/repository" \
        -v "$stage:/input:ro" \
        "$RESTIC_IMAGE" "$restic_command" "$@"
    fi
  else
    if [ -n "$credentials_file" ]; then
      [ -f "$credentials_file" ] || fail "backup credentials file missing"
      docker run --rm \
        -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        -e "RESTIC_REPOSITORY=$repository" \
        --env-file "$credentials_file" \
        -v "$password_file:/run/secrets/restic-password:ro" \
        -v "$stage:/input:ro" \
        "$RESTIC_IMAGE" "$restic_command" "$@"
    else
      docker run --rm \
        -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
        -e "RESTIC_REPOSITORY=$repository" \
        -v "$password_file:/run/secrets/restic-password:ro" \
        -v "$stage:/input:ro" \
        "$RESTIC_IMAGE" "$restic_command" "$@"
    fi
  fi
}

running=$(compose ps --services --filter status=running)
for required in core-postgres twenty-postgres rustfs; do
  echo "$running" | grep -Fx "$required" >/dev/null ||
    fail "service is not ready: $required"
done
cms_database=$(compose exec -T core-postgres psql \
  --username "${CORE_POSTGRES_USER:-leonaid}" \
  --dbname "${CORE_POSTGRES_DB:-leonaid}" -Atc \
  "SELECT EXISTS(SELECT 1 FROM pg_database WHERE datname='emdash')")
case "$topology:$cms_database" in
  legacy:f|emdash:t) ;;
  legacy:t)
    # A CMS that never completed its editor setup (provisioning under way,
    # or switched off again before it went live) holds no editorial data and
    # cannot be restored anyway (cms_state.py); a live CMS must be backed up.
    . "$root/tools/backup/cms-bootstrap-state.sh"
    cms_state=$(cms_bootstrap_state "${project}_cms-bootstrap-state") ||
      fail "the CMS setup state cannot be read; no backup without a known CMS state"
    [ "$cms_state" = unfinished ] ||
      fail "the CMS is live; back it up with the CMS topology (LEONAID_CMS_ENABLED=true)"
    echo "backup: the unfinished CMS (setup not complete) is not part of this backup"
    ;;
  *) fail "backup topology does not match the existing CMS data" ;;
esac
if [ "$topology" = emdash ]; then
  bootstrap_project=$(docker volume inspect --format '{{ index .Labels "com.docker.compose.project" }}' "${project}_cms-bootstrap-state")
  [ "$bootstrap_project" = "$project" ] || fail "CMS bootstrap volume missing or belongs to another project"
fi
stop_services=""
for service in twenty-server twenty-worker api worker public pwa web proxy campaign-site rustfs; do
  case " $freeze_services " in
    *" $service "*)
      if echo "$running" | grep -Fx "$service" >/dev/null; then
        frozen_services="$frozen_services $service"
      fi
      continue
      ;;
  esac
  [ "$service" = rustfs ] || stop_services="$stop_services $service"
  if echo "$running" | grep -Fx "$service" >/dev/null; then
    restart_services="$restart_services $service"
  fi
done

step stop-writers
restart_containers=
if [ -n "$restart_services" ]; then
  restart_containers=$(compose ps --quiet $restart_services | tr '\n' ' ')
fi
writers_stopped=true
if [ -n "$frozen_services" ]; then
  compose pause $frozen_services >/dev/null
fi
compose stop $stop_services >/dev/null

step dumps
if [ "$topology" = emdash ]; then
  compose exec -T core-postgres pg_dump \
    --username "${CORE_POSTGRES_USER:-leonaid}" --dbname emdash \
    --format custom --no-owner --no-privileges >"$stage/emdash.dump"
  # Root reads the volume; the host shell writes the archive as the operator.
  docker run --rm --network none \
    -v "${project}_cms-bootstrap-state:/source:ro" "$ALPINE_IMAGE" \
    tar -C /source -cf - . >"$stage/cms-bootstrap-state.tar"
fi

compose exec -T core-postgres pg_dump \
  --username "${CORE_POSTGRES_USER:-leonaid}" \
  --dbname "${CORE_POSTGRES_DB:-leonaid}" \
  --format custom \
  --no-owner \
  --no-privileges \
  >"$stage/core.dump"
compose exec -T twenty-postgres pg_dump \
  --username "${TWENTY_POSTGRES_USER:-twenty}" \
  --dbname "${TWENTY_POSTGRES_DB:-default}" \
  --format custom \
  --no-owner \
  --no-privileges \
  >"$stage/twenty.dump"

# Archive the object store only after it has stopped flushing its on-disk state.
# Application writers are already stopped; cleanup restarts only services that
# were running before this backup, including RustFS.
step archives
compose stop rustfs >/dev/null

# Root reads the volumes; the host shell writes the archives as the operator,
# so the stage never holds root-owned files.
docker run --rm --network none \
  -v "${project}_twenty-server-data:/source:ro" \
  "$ALPINE_IMAGE" \
  tar -C /source -cf - . >"$stage/twenty-storage.tar"
docker run --rm --network none \
  -v "${project}_rustfs-data:/source:ro" \
  "$ALPINE_IMAGE" \
  tar -C /source -cf - . >"$stage/rustfs-data.tar"
# Certificates and the ACME account of every host (pilot proxy only; the dev
# proxy keeps no data volume). The proxy is stopped above.
if docker volume inspect "${project}_caddy-data" >/dev/null 2>&1; then
  docker run --rm --network none \
    -v "${project}_caddy-data:/source:ro" \
    "$ALPINE_IMAGE" \
    tar -C /source -cf - . >"$stage/caddy-data.tar"
fi

# Everything is staged: the services serve again while the manifest and
# restic run.
resume_writers

step manifest
# As the host user: the manifest is created 0600, and the host copies it to
# LEONAID_BACKUP_MANIFEST_OUTPUT below. A root-owned file would be unreadable
# on native Linux (Docker Desktop hides this).
docker run --rm --network none \
  --user "$(id -u):$(id -g)" \
  --env-file "$env_file" \
  -e PYTHONPATH=/workspace \
  -v "$root:/workspace:ro" -v "$stage:/backup" "$PYTHON_IMAGE" \
  python /workspace/tools/backup/manifest.py /backup \
  --source-project "$project" --topology "$topology" --create

# The snapshot carries the SHA-256 of its manifest as a tag, so a restore
# finds the very snapshot that a (kept pre-upgrade) manifest describes.
manifest_tag="manifest-$(sha256sum "$stage/manifest.json" | cut -d ' ' -f 1)"
step restic-backup
if ! restic_run cat config >/dev/null 2>&1; then
  if [ -n "$recovery_repository" ]; then
    # Same chunker parameters as the offsite repository: restic copy then
    # uploads only the chunks that repository lacks.
    echo "backup: creating the local recovery repository $recovery_repository"
    restic_run init --copy-chunker-params --from-repo "$repository" \
      --from-password-file /run/secrets/restic-password || {
      echo "backup: NOTE: the offsite repository did not answer; the recovery repository gets its own chunker parameters (the first offsite copy uploads more)" >&2
      restic_run init
    }
  else
    restic_run init
  fi
fi
restic_run backup \
  --host "$project" \
  --tag "leonaid-$project" \
  --tag poc112 \
  --tag "$manifest_tag" \
  ${snapshot_tag:+--tag "$snapshot_tag"} \
  -- /input
# The recovery repository is never pruned here: offsite-copy.sh thins it out
# only after every snapshot reached the offsite repository.
if [ "$prune" = true ] && [ -z "$recovery_repository" ]; then
  # Recovery points of upgrades first (no prune yet), then the daily rules,
  # which keep every pre-upgrade snapshot still left, and prune.
  restic_run forget \
    --host "$project" \
    --tag "leonaid-$project,pre-upgrade" \
    --keep-last 3 \
    --keep-within 30d
  restic_run forget \
    --host "$project" \
    --tag "leonaid-$project" \
    --keep-tag pre-upgrade \
    --keep-daily 7 \
    --keep-weekly 5 \
    --keep-monthly 12 \
    --keep-yearly 3 \
    --prune
fi
step restic-check
if [ "$read_data" = true ]; then
  restic_run check --read-data
else
  restic_run check
fi
if [ -n "$manifest_output" ]; then
  umask 077
  cp "$stage/manifest.json" "$manifest_output_tmp"
  chmod 600 "$manifest_output_tmp"
  mv "$manifest_output_tmp" "$manifest_output"
  manifest_output_tmp=
fi

await_writers || exit 1
step complete
echo "backup: snapshot integrity verified in $target_repository"
