#!/bin/sh
# Copy the recovery points of ./leonaid upgrade from the host-local recovery
# repository to the offsite backup repository, then keep only the newest
# LEONAID_BACKUP_RECOVERY_KEEP (default 3) of them on the host.
#
# restic copy transfers only snapshots the offsite repository does not hold
# yet, so a copy that failed once is caught up by the next run (the upgrade
# after its success, every nightly pilot-backup). Snapshots keep their host and
# tags (pre-upgrade, manifest-<sha256>), so the nightly retention keeps them
# offsite like any recovery point, and a restore finds them by manifest. The
# host copy is thinned out only after a complete copy.
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/infra/locks/images.env"

project=${LEONAID_COMPOSE_PROJECT:?LEONAID_COMPOSE_PROJECT is required (use ./leonaid, never a default project)}
repository=${LEONAID_BACKUP_REPOSITORY:-}
password_file=${LEONAID_BACKUP_PASSWORD_FILE:-}
credentials_file=${LEONAID_BACKUP_CREDENTIALS_FILE:-}
recovery_repository=${LEONAID_BACKUP_RECOVERY_REPOSITORY:-}
keep=${LEONAID_BACKUP_RECOVERY_KEEP:-3}

fail() {
  echo "offsite-copy: ERROR: $*" >&2
  exit 1
}

[ -n "$repository" ] || fail "LEONAID_BACKUP_REPOSITORY missing"
[ -f "$password_file" ] || fail "LEONAID_BACKUP_PASSWORD_FILE missing"
case "$recovery_repository" in
  /?*) ;;
  *) fail "LEONAID_BACKUP_RECOVERY_REPOSITORY must be an absolute path" ;;
esac
case "$keep" in
  ''|0*|*[!0-9]*) fail "LEONAID_BACKUP_RECOVERY_KEEP must be a positive number" ;;
esac
if [ -n "$credentials_file" ] && [ ! -f "$credentials_file" ]; then
  fail "backup credentials file missing"
fi
if [ ! -f "$recovery_repository/config" ]; then
  echo "offsite-copy: no recovery repository at $recovery_repository; nothing to copy"
  exit 0
fi

# restic_in REPOSITORY ARGUMENTS: restic against the offsite repository or
# /recovery. Runs as the operator: the recovery repository is theirs (mode
# 0700). An absolute offsite path exists only in local tests (backup safety
# allows it for test projects alone) and is mounted at the same path.
restic_in() {
  restic_repository=$1
  shift
  set -- -e "RESTIC_REPOSITORY=$restic_repository" "$RESTIC_IMAGE" "$@"
  case "$repository" in
    /*) set -- -v "$repository:$repository" "$@" ;;
  esac
  if [ -n "$credentials_file" ]; then
    set -- --env-file "$credentials_file" "$@"
  fi
  docker run --rm --user "$(id -u):$(id -g)" \
    -e RESTIC_CACHE_DIR=/tmp/restic-cache \
    -e RESTIC_PASSWORD_FILE=/run/secrets/restic-password \
    -v "$password_file:/run/secrets/restic-password:ro" \
    -v "$recovery_repository:/recovery" \
    "$@"
}

# The first recovery point of an installation that has no offsite snapshot
# yet creates that repository, with the same chunker parameters.
if ! restic_in "$repository" cat config >/dev/null 2>&1; then
  echo "offsite-copy: creating the offsite repository"
  restic_in "$repository" init --copy-chunker-params \
    --from-repo /recovery --from-password-file /run/secrets/restic-password
fi
echo "[$(date '+%H:%M:%S')] offsite-copy: copying the recovery points of $project to the offsite repository"
restic_in "$repository" copy \
  --from-repo /recovery \
  --from-password-file /run/secrets/restic-password \
  --host "$project" \
  --tag "leonaid-$project"
echo "[$(date '+%H:%M:%S')] offsite-copy: keeping the newest $keep recovery points on this host"
restic_in /recovery forget \
  --host "$project" \
  --keep-last "$keep" \
  --prune >/dev/null
echo "[$(date '+%H:%M:%S')] offsite-copy: OK: every recovery point of $project is offsite"
