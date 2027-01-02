#!/bin/sh
# A database that Twenty migrated and nobody used yet, as a dump.
#
#   blank_twenty_database.sh key [source]          the inputs as one hash (the CI
#                                                  cache key)
#   blank_twenty_database.sh build FILE [source]   write the dump to FILE
#
# "source" takes the release the upgrade proof starts from
# (tools/upgrade/test.sh) instead of the current one.
#
# A first start of Twenty runs about 180 migrations, 70 to 105 seconds of CPU
# time with the same result every time. Proofs whose subject is not that first
# start load this dump into their empty database instead
# (tools/pilot_install/test.sh, LEONAID_TWENTY_BLANK_DATABASE).
#
# The dump comes from the product's own start command (infra/twenty/start.sh),
# which records the migrating release in the database. A dump of another
# release is migrated on by Twenty: it costs time, never correctness. It holds
# no workspace, no user and no secret.
set -eu

root=$(cd "$(dirname "$0")/../.." && pwd)
. "$root/infra/locks/images.env"

usage() {
  echo 'usage: blank_twenty_database.sh key [source] | build FILE [source]' >&2
  exit 64
}
case "${1:-}" in
  key) release=${2:-} ;;
  build) target=${2:?the target file is missing} release=${3:-} ;;
  *) usage ;;
esac
case "$release" in
  '') ;;
  source)
    TWENTY_IMAGE=$TWENTY_UPGRADE_SOURCE_IMAGE
    POSTGRES_IMAGE=$POSTGRES_UPGRADE_SOURCE_IMAGE
    VALKEY_IMAGE=$REDIS_UPGRADE_SOURCE_IMAGE
    ;;
  *) usage ;;
esac
case "$1" in
  key)
    {
      printf '%s\n' "$TWENTY_IMAGE" "$POSTGRES_IMAGE" "$VALKEY_IMAGE"
      cat "$root/infra/twenty/start.sh" "$root/tools/pilot_install/blank_twenty_database.sh"
    } | sha256sum | cut -d ' ' -f 1
    exit 0
    ;;
esac

name="leonaid-twenty-blank-$$"
partial="$target.$$"
cleanup() {
  status=$?
  docker rm --force --volumes "$name-start" "$name-queue" "$name-database" \
    >/dev/null 2>&1 || true
  rm -f "$partial"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

# The three containers share one network namespace: no Docker network needed.
docker run --detach --name "$name-database" \
  --env POSTGRES_DB=default --env POSTGRES_USER=twenty \
  --env POSTGRES_PASSWORD=blank "$POSTGRES_IMAGE" >/dev/null
docker run --detach --name "$name-queue" --network "container:$name-database" \
  "$VALKEY_IMAGE" >/dev/null
attempts=0
until docker exec "$name-database" \
  pg_isready --quiet --host 127.0.0.1 --username twenty --dbname default; do
  attempts=$((attempts + 1))
  [ "$attempts" -lt 120 ] || { echo 'twenty-blank: ERROR: PostgreSQL is not ready' >&2; exit 1; }
  sleep 0.5
done
# Ends after the migrations: "true" stands in for the server.
if ! docker run --init --name "$name-start" --network "container:$name-database" \
  --volume "$root/infra/twenty/start.sh:/opt/leonaid/twenty-start.sh:ro" \
  --entrypoint /bin/sh \
  --env NODE_PORT=3000 --env SERVER_URL=http://localhost:3000 \
  --env PG_DATABASE_URL=postgresql://twenty:blank@127.0.0.1:5432/default \
  --env REDIS_URL=redis://127.0.0.1:6379 \
  --env STORAGE_TYPE=local \
  --env ENCRYPTION_KEY=blank-database-has-no-secrets-01 \
  --env FALLBACK_ENCRYPTION_KEY=blank-database-has-no-secrets-02 \
  --env APP_SECRET=blank-database-has-no-secrets-03 \
  --env DISABLE_DB_MIGRATIONS=false --env DISABLE_CRON_JOBS_REGISTRATION=true \
  "$TWENTY_IMAGE" /opt/leonaid/twenty-start.sh true >/dev/null 2>&1; then
  docker logs --tail 40 "$name-start" >&2
  echo 'twenty-blank: ERROR: Twenty did not migrate the empty database' >&2
  exit 1
fi
query() {
  docker exec "$name-database" psql --no-psqlrc --quiet --tuples-only --no-align \
    --username twenty --dbname default --command "$1"
}
case "$(query "SELECT obj_description(to_regnamespace('core'), 'pg_namespace')")" in
  "leonaid: started by Twenty "*) ;;
  *) echo 'twenty-blank: ERROR: the start command recorded no finished migration' >&2; exit 1 ;;
esac
# CI caches the dump, so it holds the records of the migrations and no other
# row (tools/pilot/boundary.py allows its path for that reason).
filled=$(query "
  SELECT string_agg(name, ' ' ORDER BY name COLLATE \"C\") FROM (
    SELECT format('%I.%I', schemaname, tablename) AS name FROM pg_tables
    WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
  ) AS tables
  WHERE (xpath('/row/filled/text()', query_to_xml(
    format('SELECT EXISTS (SELECT FROM %s) AS filled', name), false, true, '')
  ))[1]::text = 'true'")
[ "$filled" = 'core."upgradeMigration" core._typeorm_migrations' ] || {
  echo "twenty-blank: ERROR: the database is not blank, filled tables: $filled" >&2
  exit 1
}
mkdir -p "$(dirname -- "$target")"
docker exec "$name-database" \
  pg_dump --username twenty --no-owner --no-privileges default >"$partial"
# Read by the postgres account of another container.
chmod 0644 "$partial"
mv "$partial" "$target"
echo "twenty-blank: OK: $(wc -c <"$target" | tr -d ' ') bytes"
