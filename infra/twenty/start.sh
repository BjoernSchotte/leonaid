#!/bin/sh
# Start command of the Twenty server, mounted into the unmodified image.
#
# Twenty's own entrypoint runs four more Node programs before the server on
# every start: two cache flushes, the upgrade and the cron registration. They
# take about a minute and change nothing when the same release starts again on
# a database it has already migrated (a nightly backup, the end of a
# maintenance window, a host reboot). This script runs them once per release
# and records their success next to what they changed:
#
# - the migrations in the Twenty database, as the comment of the schema core.
#   pg_dump carries it, so a restored older database brings its older record
#   and is migrated again;
# - the cron jobs in the queue store that holds them, so a reset or lost store
#   has no record and gets them registered again.
#
# Without a record, or if one cannot be read, the entrypoint runs in full. A
# record is written only after the entrypoint's own success messages, so a
# changed wording in a later release costs time, never a migration.
set -eu

entrypoint=/app/entrypoint.sh
# The worker leaves both steps to the server.
if [ "${DISABLE_DB_MIGRATIONS:-false}" = true ]; then
  exec "$entrypoint" "$@"
fi

record="leonaid: started by Twenty ${APP_VERSION:?APP_VERSION is missing}"

migrations_recorded() {
  [ "$(psql -qtAX "$PG_DATABASE_URL" -c \
    "SELECT obj_description(to_regnamespace('core'), 'pg_namespace')" \
    2>/dev/null)" = "$record" ]
}
record_migrations() {
  psql -qX -v ON_ERROR_STOP=1 -v "record=$record" "$PG_DATABASE_URL" <<'SQL'
COMMENT ON SCHEMA core IS :'record';
SQL
}
# queue_store flush: drops the metadata caches, as the entrypoint does on every
# start (cache:flush). read: succeeds if the cron jobs are recorded; write:
# records them.
queue_store() {
  RECORD=$record timeout 30 node -e '
const Redis = require("ioredis");
const key = "leonaid:twenty-cron-registration";
const redis = new Redis(process.env.REDIS_URL, { maxRetriesPerRequest: 1 });
redis.on("error", () => {});
const actions = {
  async flush() {
    for (const namespace of ["engine:workspace", "engine:core-entity"])
      for await (const keys of redis.scanStream({ match: `${namespace}:*`, count: 500 }))
        if (keys.length) await redis.unlink(...keys);
    return true;
  },
  read: async () => (await redis.get(key)) === process.env.RECORD,
  write: async () => (await redis.set(key, process.env.RECORD)) === "OK",
};
actions[process.argv[1]]().then((ok) => process.exit(ok ? 0 : 1), () => process.exit(1));' "$1"
}

if migrations_recorded && queue_store flush; then
  echo "twenty-start: database already migrated by this release, skipping"
  export DISABLE_DB_MIGRATIONS=true
fi
if queue_store read; then
  echo "twenty-start: cron jobs already registered by this release, skipping"
  export DISABLE_CRON_JOBS_REGISTRATION=true
fi

if [ "${DISABLE_DB_MIGRATIONS:-false}" != true ] ||
  [ "${DISABLE_CRON_JOBS_REGISTRATION:-false}" != true ]; then
  output=$(mktemp)
  # The entrypoint ends by running its arguments; "true" returns here.
  { "$entrypoint" true 2>&1; echo "twenty-start: entrypoint status $?"; } | tee "$output"
  if ! grep -qx "twenty-start: entrypoint status 0" "$output"; then
    rm -f "$output"
    exit 1
  fi
  if [ "${DISABLE_DB_MIGRATIONS:-false}" != true ] &&
    grep -q "Upgrade summary: [0-9]* workspace(s) succeeded, 0 workspace(s) failed" "$output" &&
    grep -qx "Successfully migrated DB!" "$output" &&
    ! grep -q "^Warning: " "$output"; then
    record_migrations || echo "twenty-start: WARNING: the migrations were not recorded" >&2
  fi
  if [ "${DISABLE_CRON_JOBS_REGISTRATION:-false}" != true ] &&
    grep -qx "Successfully registered all background sync jobs!" "$output"; then
    queue_store write || echo "twenty-start: WARNING: the cron jobs were not recorded" >&2
  fi
  rm -f "$output"
  export DISABLE_DB_MIGRATIONS=true DISABLE_CRON_JOBS_REGISTRATION=true
fi

exec "$entrypoint" "$@"
