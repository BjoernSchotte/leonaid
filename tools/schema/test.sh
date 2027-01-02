#!/bin/sh
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
. "$root/tools/testing/owned_teardown.sh"
. "$root/infra/locks/images.env"
suffix="$(printf %s "$root" | cksum | cut -d ' ' -f 1)-$$"
project=leonaid-poc021-test-$suffix
owned=false
proof=$(mktemp -d)
isolation_file="$proof/compose-isolation.yml"
compose_file="$root/infra/compose/compose.yml"
env_file="$root/.env.local"

if [ ! -f "$env_file" ]; then
  echo "poc021-test: ERROR: .env.local missing; run ./leonaid bootstrap first" >&2
  exit 1
fi

compose() {
  docker compose \
    --project-name "$project" \
    --env-file "$env_file" \
    --file "$compose_file" \
    --file "$isolation_file" \
    "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ] && [ "$owned" = true ]; then
    echo "poc021-test: diagnostics for the real core database:" >&2
    compose ps >&2 || true
    compose logs --no-color --tail=100 core-postgres >&2 || true
  fi
  if [ "$owned" = true ]; then
    if ! compose --profile '*' down --volumes --remove-orphans >/dev/null 2>&1; then status=1; fi
    if ! verify_owned_project_removed "$project"; then status=1; fi
    if [ "$status" -eq 0 ]; then echo "test-isolation: $project passed and owned resources were removed"; fi
  fi
  rm -rf "$proof"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM

# Refuse existing resources and unreadable inventories before Docker mutations.
existing=$(docker ps -aq --filter "label=com.docker.compose.project=$project")
[ -z "$existing" ]
existing=$(docker volume ls -q --filter "label=com.docker.compose.project=$project")
[ -z "$existing" ]
existing=$(docker network ls -q --filter "label=com.docker.compose.project=$project")
[ -z "$existing" ]
python3 "$root/tools/surveys/network_override.py" "$isolation_file"
owned=true
compose --profile '*' config --format json | python3 "$root/tools/testing/reserve_compose_networks.py" "$project" "$isolation_file"

docker run --rm \
  -v "$root:/repo:ro" \
  "$PYTHON_IMAGE" \
  python /repo/tools/schema/check_migrations.py /repo/migrations/versions

echo "poc021-test: migrating a fully empty PostgreSQL instance to head"
build_shared_images api
compose up --detach --wait --wait-timeout 120 core-postgres
compose run --rm --no-deps --entrypoint alembic api upgrade head
compose run --rm --no-deps --entrypoint alembic api upgrade head
# Material contracts store real file versions in object storage.
compose up --detach --wait --wait-timeout 120 rustfs
compose run --rm --user "$(id -u):$(id -g)" --no-deps \
  --volume "$root:/repo:ro" \
  --entrypoint python \
  api /repo/tools/testing/run_python_contracts.py \
    /repo/tools/schema/smoke.py \
    /repo/tools/tasks/schema_contract.py \
    /repo/tools/tasks/service_contract.py \
    /repo/tools/tasks/planning_contract.py \
    /repo/tools/tasks/ordering_contract.py \
    /repo/tools/tasks/structure_contract.py \
    /repo/tools/tasks/http_contract.py \
    /repo/tools/tasks/action_contract.py \
    /repo/tools/materials/schema_contract.py \
    /repo/tools/materials/service_contract.py \
    /repo/tools/materials/member_contract.py \
    /repo/tools/materials/action_contract.py \
    /repo/tools/materials/cleanup_contract.py \
    /repo/tools/materials/http_contract.py \
    /repo/tools/knowledge/schema_contract.py \
    /repo/tools/knowledge/service_contract.py \
    /repo/tools/knowledge/member_contract.py \
    /repo/tools/knowledge/action_contract.py \
    /repo/tools/knowledge/task_contract.py \
    /repo/tools/knowledge/material_contract.py \
    /repo/tools/knowledge/http_contract.py \
    /repo/tools/inbox/schema_contract.py \
    /repo/tools/inbox/submission_contract.py \
    /repo/tools/inbox/case_contract.py \
    /repo/tools/inbox/http_contract.py \
    /repo/tools/inbox/public_contract.py \
    /repo/tools/inbox/task_contract.py \
    /repo/tools/inbox/material_contract.py \
    /repo/tests/integration/test_search_api.py \
    /repo/tests/integration/test_order_cancellation_api.py \
    /repo/tests/integration/test_cancellation_invoice_api.py \
    /repo/tests/integration/test_donations_api.py \
    /repo/tests/integration/test_order_donations_api.py \
    /repo/tests/integration/test_offline_capture_api.py \
    /repo/tests/integration/test_buyer_mails_api.py \
    /repo/tests/integration/test_list_exports_api.py \
    /repo/tests/integration/test_public_origins_api.py \
    /repo/tests/integration/test_public_campaigns_api.py \
    /repo/tests/integration/test_preferred_surface_service.py \
    /repo/tests/integration/test_site_hosts_api.py \
    /repo/tests/integration/test_campaign_renderer_api.py \
    /repo/tests/integration/test_order_form_status_api.py \
    /repo/tests/integration/test_order_options_api.py \
    /repo/tests/integration/test_system_admin_bootstrap.py \
    /repo/tests/integration/test_site_host_checks_api.py \
    /repo/tests/integration/test_public_sites_api.py \
    /repo/tests/integration/test_push_api.py \
    /repo/tests/integration/test_document_series_collision.py

echo "poc021-test: migrating the versioned previous snapshot with its data"
compose --profile '*' down --volumes --remove-orphans
compose --profile '*' config --format json | python3 "$root/tools/testing/reserve_compose_networks.py" "$project" "$isolation_file"
compose up --detach --wait --wait-timeout 120 core-postgres
compose run --rm --no-deps --entrypoint alembic api upgrade 0011_public_orders
compose exec -T core-postgres sh -ec \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  <"$root/tests/fixtures/schema/v0.sql"
# A night-hour invoice from before 0045 proves the invoice-date backfill.
compose run --rm --no-deps --entrypoint alembic api upgrade 0044_inbox
compose exec -T core-postgres sh -ec \
  'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  <"$root/tests/fixtures/schema/night-invoice-0044.sql"
compose run --rm --no-deps --entrypoint alembic api upgrade head
compose run --rm --user "$(id -u):$(id -g)" --no-deps \
  --volume "$root:/repo:ro" \
  --entrypoint python \
  api /repo/tools/schema/smoke.py --legacy

capture_sql() {
  compose exec -T core-postgres sh -ec \
    'psql -v ON_ERROR_STOP=1 -q -t -A -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}

echo "poc021-test: 0053 upgrade names existing manual contacts outside the window"
compose run --rm --no-deps --entrypoint alembic api downgrade 0052_commitment_captured_at
printf '%s\n' "INSERT INTO acquisition_activity (id, action_id, occurred_at, channel, outcome, created_at) VALUES ('95300000-0000-4000-8000-000000000001', '20000000-0000-4000-8000-000000000001', CURRENT_TIMESTAMP - interval '20 days', 'phone', 'reached', CURRENT_TIMESTAMP);" | capture_sql
if output=$(compose run --rm --no-deps --entrypoint alembic api upgrade head 2>&1); then
  echo "poc021-test: ERROR: 0053 accepted a manual contact outside the window" >&2
  exit 1
fi
case "$output" in
  *"0053 refused: 1 manual contact(s)"*"95300000-0000-4000-8000-000000000001"*) ;;
  *)
    printf '%s\n' "$output" >&2
    echo "poc021-test: ERROR: 0053 failed for another reason" >&2
    exit 1
    ;;
esac
printf '%s\n' "DELETE FROM acquisition_activity WHERE id = '95300000-0000-4000-8000-000000000001';" | capture_sql
compose run --rm --no-deps --entrypoint alembic api upgrade head
validated=$(printf '%s\n' "SELECT convalidated FROM pg_constraint WHERE conname = 'ck_acquisition_activity_occurred_at_bound';" | capture_sql)
if [ "$validated" != "t" ]; then
  echo "poc021-test: ERROR: 0053 left its check unvalidated: $validated" >&2
  exit 1
fi

echo "poc021-test: 0052 downgrade keeps a queued order without its capture time"
# The legacy order is an admin order; only acquisition orders carry a
# capture time, so it is one for this step and gets its source back after.
legacy_source=$(printf '%s\n' "SELECT source FROM commitment WHERE id = '80000000-0000-4000-8000-000000000001';" | capture_sql)
printf '%s\n' "UPDATE commitment SET source = 'acquisition', captured_at = created_at - interval '1 hour' WHERE id = '80000000-0000-4000-8000-000000000001';" | capture_sql
compose run --rm --no-deps --entrypoint alembic api downgrade 0051_commitment_cancellation
remaining=$(printf '%s\n' "SELECT count(*) FROM commitment WHERE id = '80000000-0000-4000-8000-000000000001'; SELECT count(*) FROM information_schema.columns WHERE table_name = 'commitment' AND column_name = 'captured_at';" | capture_sql | tr '\n' ' ')
if [ "$remaining" != "1 0 " ]; then
  echo "poc021-test: ERROR: 0052 downgrade lost the order or kept the column: $remaining" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api upgrade head
printf '%s\n' "UPDATE commitment SET source = '$legacy_source' WHERE id = '80000000-0000-4000-8000-000000000001';" | capture_sql

echo "poc021-test: 0054 keeps Impressum and privacy texts and guards its downgrade"
legal_sql() {
  compose exec -T core-postgres sh -ec \
    'psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}
legal_sql <<'SQL'
INSERT INTO legal_configuration_version (
    id, version, legal_name, street_line_1, postal_code, city, country_code,
    tax_identifier, issuer_email, bank_account_holder, iban, bic,
    tax_treatment, tax_rate_basis_points, tax_note, number_prefix,
    number_width, payment_terms_days, public_order_legal_basis,
    public_order_notice_text, consent_text_version, privacy_contact_email,
    invoice_retention_days, commitment_retention_days, contact_retention_days,
    consent_evidence_retention_days, audit_retention_days, e_invoice_decision,
    tax_evidence_id, privacy_evidence_id, e_invoice_evidence_id,
    created_by_user_id, imprint_representatives, imprint_phone,
    imprint_register_court, imprint_register_number
)
VALUES (
    '97700000-0000-4000-8000-000000000052', 9052, 'Schema-Nachweis e. V.',
    'Testweg 52', '86150', 'Augsburg', 'DE', '103/052/00000',
    'schema@leonaid.invalid', 'Schema-Nachweis e. V.',
    'DE89370400440532013000', NULL, 'tax_exempt', 0,
    'Steuerbefreit laut Schema-Nachweis.', 'SN', 5, 14,
    'Vertragserfüllung für den Schema-Nachweis.',
    'Schema-Nachweis: Datenschutzhinweis für die öffentliche Bestellung.',
    'schema-v1', 'datenschutz@leonaid.invalid', 3650, 3650, 730, 3650, 3650,
    'pending', 'STEUER-SCHEMA-052', 'DATENSCHUTZ-SCHEMA-052', NULL,
    '10000000-0000-4000-8000-000000000001',
    'Vorstand: Schema Nachweis', '+49 30 23125 052',
    'Amtsgericht Augsburg', 'VR 0052'
);
SQL
# A register court without number violates the pairing constraint.
if printf '%s\n' "UPDATE legal_configuration_version SET imprint_register_number = NULL WHERE id = '97700000-0000-4000-8000-000000000052';" \
  | legal_sql >/dev/null 2>&1; then
  echo "poc021-test: ERROR: register court without number was stored" >&2
  exit 1
fi
if output=$(compose run --rm --no-deps --entrypoint alembic api \
  downgrade 0053_activity_occurred_at_bound 2>&1); then
  echo "poc021-test: ERROR: downgrade dropped a published Impressum" >&2
  exit 1
fi
case "$output" in
  *"downgrade refused"*) ;;
  *)
    printf '%s\n' "$output" >&2
    echo "poc021-test: ERROR: 0054 downgrade failed for another reason" >&2
    exit 1
    ;;
esac
printf '%s\n' "DELETE FROM legal_configuration_version WHERE id = '97700000-0000-4000-8000-000000000052';" \
  | legal_sql
compose run --rm --no-deps --entrypoint alembic api downgrade 0053_activity_occurred_at_bound
# Versions from before 0054: an "e. V." name gets the registered association
# form, every other name stays without a form (chosen before activation).
legal_sql <<'SQL'
INSERT INTO legal_configuration_version (
    id, version, legal_name, street_line_1, postal_code, city, country_code,
    tax_identifier, issuer_email, bank_account_holder, iban, tax_treatment,
    tax_rate_basis_points, tax_note, number_prefix, number_width,
    payment_terms_days, public_order_legal_basis, public_order_notice_text,
    consent_text_version, privacy_contact_email, invoice_retention_days,
    commitment_retention_days, contact_retention_days,
    consent_evidence_retention_days, audit_retention_days, e_invoice_decision,
    tax_evidence_id, privacy_evidence_id, created_by_user_id
)
SELECT id::uuid, version, legal_name, 'Testweg 52', '86150', 'Augsburg', 'DE',
    '103/052/00000', 'schema@leonaid.invalid', legal_name,
    'DE89370400440532013000', 'tax_exempt', 0,
    'Steuerbefreit laut Schema-Nachweis.', 'SN', 5, 14,
    'Vertragserfüllung für den Schema-Nachweis.',
    'Schema-Nachweis: Datenschutzhinweis für die öffentliche Bestellung.',
    'schema-v1', 'datenschutz@leonaid.invalid', 3650, 3650, 730, 3650, 3650,
    'pending', 'STEUER-SCHEMA-052', 'DATENSCHUTZ-SCHEMA-052',
    '10000000-0000-4000-8000-000000000001'
FROM (VALUES
    ('97700000-0000-4000-8000-000000000053', 9053, 'Förderverein Schema e. V.'),
    ('97700000-0000-4000-8000-000000000054', 9054, 'Lions AG Schema Augsburg')
) AS form_case(id, version, legal_name);
SQL
compose run --rm --no-deps --entrypoint alembic api upgrade head
forms=$(printf '%s\n' "SELECT string_agg(coalesce(legal_form, 'null'), ',' ORDER BY version) FROM legal_configuration_version WHERE version IN (9053, 9054);" \
  | compose exec -T core-postgres sh -ec \
    'psql -v ON_ERROR_STOP=1 -qAt -U "$POSTGRES_USER" -d "$POSTGRES_DB"')
if [ "$forms" != "registered_association,null" ]; then
  echo "poc021-test: ERROR: 0054 legal form backfill is wrong: $forms" >&2
  exit 1
fi
printf '%s\n' "DELETE FROM legal_configuration_version WHERE version IN (9053, 9054);" \
  | legal_sql

echo "poc021-test: 0051 downgrade refuses recorded order cancellations"
cancellation_sql() {
  compose exec -T core-postgres sh -ec \
    'psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}
cancellation_sql <<'SQL'
INSERT INTO commitment_cancellation (
    id, action_id, commitment_id, previous_status, reason_snapshot,
    requested_by_user_id, requested_at
)
SELECT '97700000-0000-4000-8000-000000000001', action_id, id, 'review_ready',
    'Schema-Nachweis: Storno bleibt erhalten',
    '10000000-0000-4000-8000-000000000001', CURRENT_TIMESTAMP
FROM commitment WHERE id = '80000000-0000-4000-8000-000000000001';
SQL
if output=$(compose run --rm --no-deps --entrypoint alembic api \
  downgrade 0050_invoice_partial_payments 2>&1); then
  echo "poc021-test: ERROR: downgrade dropped a recorded order cancellation" >&2
  exit 1
fi
case "$output" in
  *"downgrade refused"*) ;;
  *)
    printf '%s\n' "$output" >&2
    echo "poc021-test: ERROR: 0051 downgrade failed for another reason" >&2
    exit 1
    ;;
esac
printf '%s\n' "DELETE FROM commitment_cancellation;" | cancellation_sql
compose run --rm --no-deps --entrypoint alembic api downgrade 0050_invoice_partial_payments
compose run --rm --no-deps --entrypoint alembic api upgrade head

echo "poc021-test: 0055 stores only web or pwa as preferred start area"
# The downgrade target is the revision below this migration, read from the
# file, so a renumbering or a new parent cannot leave the gate behind.
preference_parent=$(sed -n 's/^down_revision: str | None = "\(.*\)"$/\1/p' \
  "$root/migrations/versions/0055_preferred_surface.py")
[ -n "$preference_parent" ] || {
  echo "poc021-test: ERROR: 0055 names no down_revision" >&2
  exit 1
}
preference_sql() {
  compose exec -T core-postgres sh -ec \
    'psql -v ON_ERROR_STOP=1 -q -tA -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}
printf '%s\n' "UPDATE user_account SET preferred_surface = 'pwa' WHERE id = '10000000-0000-4000-8000-000000000001';" | preference_sql
if printf '%s\n' "UPDATE user_account SET preferred_surface = 'crm' WHERE id = '10000000-0000-4000-8000-000000000001';" | preference_sql 2>/dev/null; then
  echo "poc021-test: ERROR: 0055 accepted an unknown start area" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api downgrade "$preference_parent"
[ -z "$(printf '%s\n' "SELECT 1 FROM information_schema.columns WHERE table_name = 'user_account' AND column_name = 'preferred_surface';" | preference_sql)" ] || {
  echo "poc021-test: ERROR: 0055 downgrade kept preferred_surface" >&2
  exit 1
}
compose run --rm --no-deps --entrypoint alembic api upgrade head

echo "poc021-test: 0056 downgrade refuses existing site hosts"
site_parent=$(sed -n 's/^down_revision: str | None = "\(.*\)"$/\1/p' \
  "$root/migrations/versions/0056_site_hosts.py")
[ -n "$site_parent" ] || {
  echo "poc021-test: ERROR: 0056 names no down_revision" >&2
  exit 1
}
printf '%s\n' "INSERT INTO site_host (id, hostname, verification_token, created_by) VALUES ('95500000-0000-4000-8000-000000000001', 'downgrade-proof.example.org', repeat('t', 40), '10000000-0000-4000-8000-000000000001');" | preference_sql
if output=$(compose run --rm --no-deps --entrypoint alembic api downgrade "$site_parent" 2>&1); then
  echo "poc021-test: ERROR: 0056 downgrade dropped an existing site host" >&2
  exit 1
fi
case "$output" in
  *"0056 downgrade refused"*) ;;
  *)
    printf '%s\n' "$output" >&2
    echo "poc021-test: ERROR: 0056 downgrade failed for another reason" >&2
    exit 1
    ;;
esac
printf '%s\n' "DELETE FROM site_host WHERE id = '95500000-0000-4000-8000-000000000001';" | preference_sql
compose run --rm --no-deps --entrypoint alembic api downgrade "$site_parent"
[ -z "$(printf '%s\n' "SELECT 1 FROM information_schema.tables WHERE table_name IN ('site_host', 'site_binding');" | preference_sql)" ] || {
  echo "poc021-test: ERROR: 0056 downgrade kept its tables" >&2
  exit 1
}
compose run --rm --no-deps --entrypoint alembic api upgrade head

echo "poc021-test: 0057 registers the offline-queue flag switched off"
flag_parent=$(sed -n 's/^down_revision: str | None = "\(.*\)"$/\1/p' \
  "$root/migrations/versions/0057_pwa_offline_queue_flag.py")
[ -n "$flag_parent" ] || {
  echo "poc021-test: ERROR: 0057 names no down_revision" >&2
  exit 1
}
[ "$(printf '%s\n' "SELECT enabled FROM feature_flag WHERE key = 'pwa.offline_queue';" | preference_sql)" = "f" ] || {
  echo "poc021-test: ERROR: 0057 did not register pwa.offline_queue switched off" >&2
  exit 1
}
if printf '%s\n' "INSERT INTO feature_flag (id, key, enabled) VALUES ('95000000-0000-4000-8000-0000000000ff', 'pwa.unknown', false);" | preference_sql 2>/dev/null; then
  echo "poc021-test: ERROR: 0057 accepted an unknown flag key" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api downgrade "$flag_parent"
[ -z "$(printf '%s\n' "SELECT 1 FROM feature_flag WHERE key = 'pwa.offline_queue';" | preference_sql)" ] || {
  echo "poc021-test: ERROR: 0057 downgrade kept the flag row" >&2
  exit 1
}
compose run --rm --no-deps --entrypoint alembic api upgrade head

echo "poc021-test: 0064 gives every order a number and every action its mail switches"
mails_parent=$(sed -n 's/^down_revision: str | None = "\(.*\)"$/\1/p' \
  "$root/migrations/versions/0064_buyer_mails.py")
[ -n "$mails_parent" ] || {
  echo "poc021-test: ERROR: 0064 names no down_revision" >&2
  exit 1
}
# The legacy order is an admin order from before order numbers for all.
legacy_number="SELECT public_reference FROM commitment WHERE id = '80000000-0000-4000-8000-000000000001';"
buyer_mail_state() {
  printf '%s\n' "$legacy_number SELECT count(*) FROM commitment WHERE public_reference IS NULL; SELECT count(*) FROM charity_action AS action WHERE NOT EXISTS (SELECT 1 FROM action_buyer_mail_configuration AS mails WHERE mails.action_id = action.id AND NOT mails.internal_order_mails AND NOT mails.delivery_day_mail AND mails.delivery_day_send_time = '07:00' AND mails.revision = 1);" | preference_sql | tr '\n' ' '
}
state=$(buyer_mail_state)
[ "$state" = "LA-3DKFX85Y 0 0 " ] || {
  echo "poc021-test: ERROR: 0064 left an order without a number or an action without switched-off mail settings: $state" >&2
  exit 1
}
if printf '%s\n' "UPDATE commitment SET public_reference = NULL WHERE id = '80000000-0000-4000-8000-000000000001';" | preference_sql 2>/dev/null; then
  echo "poc021-test: ERROR: 0064 accepted an order without a number" >&2
  exit 1
fi
if printf '%s\n' "UPDATE action_buyer_mail_configuration SET delivery_day_send_time = '12:30';" | preference_sql 2>/dev/null; then
  echo "poc021-test: ERROR: 0064 accepted a send time after noon" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api downgrade "$mails_parent"
state=$(printf '%s\n' "SELECT count(*) FROM commitment WHERE source <> 'public_form' AND public_reference IS NOT NULL; SELECT count(*) FROM pg_constraint WHERE conname = 'ck_commitment_public_reference'; SELECT count(*) FROM information_schema.tables WHERE table_name = 'action_buyer_mail_configuration';" | preference_sql | tr '\n' ' ')
[ "$state" = "0 1 0 " ] || {
  echo "poc021-test: ERROR: 0064 downgrade did not restore the old order-number rule: $state" >&2
  exit 1
}
# Before the next upgrade: a public order that already holds the number the
# legacy order would get, and a second internal order. The backfill must keep
# the public number, give the legacy order its next candidate and number the
# second order as the application would.
printf '%s\n' "CREATE TEMP TABLE numbered AS SELECT * FROM commitment WHERE id = '80000000-0000-4000-8000-000000000001'; UPDATE numbered SET id = '80000000-0000-4000-8000-0000000000b1', source = 'public_form', public_reference = 'LA-3DKFX85Y', idempotency_key = 'poc021:0062:public', delivery_recipient_snapshot = jsonb_build_object('recipientName', 'Proof', 'streetLine1', 'Weg 1', 'postalCode', '00000', 'city', 'Proof', 'countryCode', 'DE'); INSERT INTO commitment SELECT * FROM numbered; UPDATE numbered SET id = '80000000-0000-4000-8000-0000000000b2', source = 'admin', public_reference = NULL, idempotency_key = 'poc021:0062:internal', delivery_recipient_snapshot = NULL; INSERT INTO commitment SELECT * FROM numbered;" | preference_sql
compose run --rm --no-deps --entrypoint alembic api upgrade head
state=$(printf '%s\n' "SELECT string_agg(public_reference, ' ' ORDER BY id) FROM commitment WHERE id IN ('80000000-0000-4000-8000-000000000001', '80000000-0000-4000-8000-0000000000b1', '80000000-0000-4000-8000-0000000000b2'); SELECT count(*) FROM commitment WHERE public_reference IS NULL;" | preference_sql | tr '\n' ' ')
[ "$state" = "LA-NG8RY6CW LA-3DKFX85Y LA-JCJUN4BF 0 " ] || {
  echo "poc021-test: ERROR: 0064 did not number the orders as the application does: $state" >&2
  exit 1
}
printf '%s\n' "DELETE FROM commitment WHERE id IN ('80000000-0000-4000-8000-0000000000b1', '80000000-0000-4000-8000-0000000000b2');" | preference_sql

echo "poc021-test: 0065 registers the push flag switched off and ends devices with their session"
push_parent=$(sed -n 's/^down_revision: str | None = "\(.*\)"$/\1/p' \
  "$root/migrations/versions/0065_pwa_push.py")
[ -n "$push_parent" ] || {
  echo "poc021-test: ERROR: 0065 names no down_revision" >&2
  exit 1
}
[ "$(printf '%s\n' "SELECT enabled FROM feature_flag WHERE key = 'pwa.push';" | preference_sql)" = "f" ] || {
  echo "poc021-test: ERROR: 0065 did not register pwa.push switched off" >&2
  exit 1
}
# A device row ends the moment its session is revoked (the trigger of 0065).
printf '%s\n' \
  "INSERT INTO user_account (id, email, display_name, status) VALUES ('95620000-0000-4000-8000-000000000001', 'push-0065@leonaid.invalid', 'Push 0065', 'active');" \
  "INSERT INTO user_session (id, user_id, token_digest, expires_at, last_seen_at, fresh_login_at, device_hint, created_at, updated_at) VALUES ('95620000-0000-4000-8000-000000000002', '95620000-0000-4000-8000-000000000001', repeat('a', 64), now() + interval '1 day', now(), now(), 'Push 0065', now(), now());" \
  "INSERT INTO push_subscription (id, user_id, session_id, endpoint, p256dh, auth, vapid_public_key) VALUES ('95620000-0000-4000-8000-000000000003', '95620000-0000-4000-8000-000000000001', '95620000-0000-4000-8000-000000000002', 'https://fcm.googleapis.com/fcm/send/0065', decode(repeat('04', 65), 'hex'), decode(repeat('00', 16), 'hex'), repeat('A', 87));" \
  "UPDATE user_session SET last_seen_at = now() WHERE id = '95620000-0000-4000-8000-000000000002';" |
  preference_sql
[ "$(printf '%s\n' "SELECT count(*) FROM push_subscription WHERE id = '95620000-0000-4000-8000-000000000003';" | preference_sql)" = "1" ] || {
  echo "poc021-test: ERROR: 0065 deleted the device of a session that is still valid" >&2
  exit 1
}
printf '%s\n' "UPDATE user_session SET revoked_at = now() WHERE id = '95620000-0000-4000-8000-000000000002';" | preference_sql
[ "$(printf '%s\n' "SELECT count(*) FROM push_subscription WHERE id = '95620000-0000-4000-8000-000000000003';" | preference_sql)" = "0" ] || {
  echo "poc021-test: ERROR: 0065 kept the device of a revoked session" >&2
  exit 1
}
if printf '%s\n' "INSERT INTO push_preference (user_id, kind, enabled) VALUES ('95620000-0000-4000-8000-000000000001', 'orders', true);" | preference_sql 2>/dev/null; then
  echo "poc021-test: ERROR: 0065 accepted an unknown push kind" >&2
  exit 1
fi
printf '%s\n' \
  "DELETE FROM user_session WHERE id = '95620000-0000-4000-8000-000000000002';" \
  "DELETE FROM user_account WHERE id = '95620000-0000-4000-8000-000000000001';" |
  preference_sql
compose run --rm --no-deps --entrypoint alembic api downgrade "$push_parent"
[ -z "$(printf '%s\n' "SELECT 1 FROM feature_flag WHERE key = 'pwa.push';" | preference_sql)" ] || {
  echo "poc021-test: ERROR: 0065 downgrade kept the flag row" >&2
  exit 1
}
[ -z "$(printf '%s\n' "SELECT 1 FROM information_schema.tables WHERE table_name IN ('push_subscription', 'push_preference', 'push_dispatch');" | preference_sql)" ] || {
  echo "poc021-test: ERROR: 0065 downgrade kept its tables" >&2
  exit 1
}
[ -z "$(printf '%s\n' "SELECT 1 FROM pg_trigger WHERE tgname = 'trg_user_session_revoked_push';" | preference_sql)" ] || {
  echo "poc021-test: ERROR: 0065 downgrade kept its trigger" >&2
  exit 1
}
compose run --rm --no-deps --entrypoint alembic api upgrade head

echo "poc021-test: 0050 downgrade refuses payment data the old schema cannot hold"
payment_guard() {
  compose run --rm --user "$(id -u):$(id -g)" --no-deps \
    --volume "$root:/repo:ro" \
    --entrypoint python \
    api /repo/tools/invoice_settlements/downgrade_guard.py "$@"
}
for scenario in several reversal note partial overpaid; do
  payment_guard seed "$scenario"
  if output=$(compose run --rm --no-deps --entrypoint alembic api \
    downgrade 0049_window_fully_booked 2>&1); then
    echo "poc021-test: ERROR: downgrade accepted payment case $scenario" >&2
    exit 1
  fi
  case "$output" in
    *"downgrade refused"*) ;;
    *)
      printf '%s\n' "$output" >&2
      echo "poc021-test: ERROR: downgrade of case $scenario failed for another reason" >&2
      exit 1
      ;;
  esac
done
payment_guard seed exact
compose run --rm --no-deps --entrypoint alembic api downgrade 0049_window_fully_booked
compose run --rm --no-deps --entrypoint alembic api upgrade head
payment_guard verify-exact

echo "poc021-test: 0063 gives every prefix one series, never below the highest issued number"
series_parent=$(sed -n 's/^down_revision: str | None = "\(.*\)"$/\1/p' \
  "$root/migrations/versions/0063_document_series.py")
[ -n "$series_parent" ] || {
  echo "poc021-test: ERROR: 0063 names no down_revision" >&2
  exit 1
}
series_sql() {
  compose exec -T core-postgres sh -ec \
    'psql -v ON_ERROR_STOP=1 -q -tA -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}
compose run --rm --no-deps --entrypoint alembic api downgrade "$series_parent"
# The state before ADR-0015: three actions, each with its own counter. Two
# share the prefix LEGACY- (counters 2 and 3) although LEGACY-0007 is issued;
# the third has the prefix ZZ- (counter 5) and no invoice.
series_sql <<'SQL'
INSERT INTO charity_action (
    id, carrier_name, name, purpose, status, starts_on, ends_on, archive_slug
)
VALUES
    ('97620000-0000-4000-8000-000000000002', 'Schema-Nachweis', 'Serie B',
     'Nachweis', 'active', '2026-01-01', '2099-12-31', 'schema-series-b'),
    ('97620000-0000-4000-8000-000000000003', 'Schema-Nachweis', 'Serie C',
     'Nachweis', 'active', '2026-01-01', '2099-12-31', 'schema-series-c');
DELETE FROM invoice_profile;
INSERT INTO invoice_profile (
    id, action_id, legal_name, street_line_1, postal_code, city, country_code,
    tax_identifier, email, tax_treatment, tax_rate_basis_points, tax_note,
    number_prefix, next_number, number_width, payment_terms_days
)
SELECT profile.id::uuid, profile.action_id::uuid, 'Schema-Nachweis e. V.',
    'Testweg 62', '86150', 'Augsburg', 'DE', '103/062/00000',
    'schema@leonaid.invalid', 'small_business', 0,
    'Gemäß § 19 UStG wird keine Umsatzsteuer berechnet.',
    profile.prefix, profile.next_number, 4, 14
FROM (VALUES
    ('97620000-0000-4000-8000-0000000000a1',
     '20000000-0000-4000-8000-000000000001', 'LEGACY-', 2),
    ('97620000-0000-4000-8000-0000000000a2',
     '97620000-0000-4000-8000-000000000002', 'LEGACY-', 3),
    ('97620000-0000-4000-8000-0000000000a3',
     '97620000-0000-4000-8000-000000000003', 'ZZ-', 5)
) AS profile(id, action_id, prefix, next_number);

CREATE TEMP TABLE series_commitment AS
SELECT * FROM commitment WHERE id = '80000000-0000-4000-8000-000000000001';
UPDATE series_commitment
SET id = '80000000-0000-4000-8000-0000000000e2',
    idempotency_key = 'schema:series-commitment',
    public_reference = CASE
        WHEN public_reference IS NULL THEN NULL
        ELSE public_reference || 'S'
    END;
INSERT INTO commitment SELECT * FROM series_commitment;
CREATE TEMP TABLE series_invoice AS
SELECT * FROM invoice WHERE number = 'LEGACY-0001';
UPDATE series_invoice
SET id = '99000000-0000-4000-8000-0000000000e2',
    commitment_id = '80000000-0000-4000-8000-0000000000e2',
    number = 'LEGACY-0007',
    payment_reference = 'LEGACY-0007',
    idempotency_key = 'schema:series-invoice';
INSERT INTO invoice SELECT * FROM series_invoice;
SQL
compose run --rm --no-deps --entrypoint alembic api upgrade head
series=$(printf '%s\n' "SELECT string_agg(prefix || '=' || next_number || '/' || width, ',' ORDER BY prefix) FROM document_series WHERE kind = 'invoice';" | series_sql)
if [ "$series" != "LEGACY-=8/4,ZZ-=5/4" ]; then
  echo "poc021-test: ERROR: 0063 migrated the counters wrongly: $series" >&2
  exit 1
fi
registered=$(printf '%s\n' "SELECT count(*) FROM invoice WHERE NOT EXISTS (SELECT 1 FROM document_number WHERE document_number.number = invoice.number AND kind = 'invoice');" | series_sql)
if [ "$registered" != "0" ]; then
  echo "poc021-test: ERROR: 0063 left $registered invoice numbers unregistered" >&2
  exit 1
fi
# The downgrade refuses to drop an issued cancellation invoice and gives the
# profiles the counter of their series back.
series_sql <<'SQL'
INSERT INTO invoice_cancellation (
    id, action_id, invoice_id, original_status, reason_snapshot,
    requested_by_user_id, idempotency_key, number, issued_on, issued_at,
    issued_by_user_id, snapshot, document_version
)
SELECT '97620000-0000-4000-8000-0000000000c1', action_id, id, 'issued',
    'Schema-Nachweis: Stornorechnung bleibt erhalten', approved_by_user_id,
    'schema:series-cancellation', 'LEGACY-0008', issued_on, issued_at,
    approved_by_user_id, '{}'::jsonb, 1
FROM invoice WHERE number = 'LEGACY-0007';
SQL
if output=$(compose run --rm --no-deps --entrypoint alembic api \
  downgrade "$series_parent" 2>&1); then
  echo "poc021-test: ERROR: downgrade dropped an issued cancellation invoice" >&2
  exit 1
fi
case "$output" in
  *"0063 downgrade refused"*) ;;
  *)
    printf '%s\n' "$output" >&2
    echo "poc021-test: ERROR: 0063 downgrade failed for another reason" >&2
    exit 1
    ;;
esac
printf '%s\n' "DELETE FROM invoice_cancellation WHERE id = '97620000-0000-4000-8000-0000000000c1';" | series_sql
compose run --rm --no-deps --entrypoint alembic api downgrade "$series_parent"
counters=$(printf '%s\n' "SELECT string_agg(number_prefix || '=' || next_number, ',' ORDER BY id) FROM invoice_profile;" | series_sql)
if [ "$counters" != "LEGACY-=8,LEGACY-=8,ZZ-=5" ]; then
  echo "poc021-test: ERROR: 0063 downgrade lost the counters: $counters" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api upgrade head
series=$(printf '%s\n' "SELECT string_agg(prefix || '=' || next_number, ',' ORDER BY prefix) FROM document_series WHERE kind = 'invoice';" | series_sql)
if [ "$series" != "LEGACY-=8,ZZ-=5" ]; then
  echo "poc021-test: ERROR: 0063 did not survive downgrade and upgrade: $series" >&2
  exit 1
fi

echo "poc021-test: 0066 goes back only while nothing uses donations"
donations_parent=$(sed -n 's/^down_revision: str | None = "\(.*\)"$/\1/p' \
  "$root/migrations/versions/0066_donations.py")
[ -n "$donations_parent" ] || {
  echo "poc021-test: ERROR: 0066 names no down_revision" >&2
  exit 1
}
printf '%s\n' "INSERT INTO charity_action_capability (action_id, capability) VALUES ('20000000-0000-4000-8000-000000000001', 'donations');" | series_sql
if output=$(compose run --rm --no-deps --entrypoint alembic api downgrade "$donations_parent" 2>&1); then
  echo "poc021-test: ERROR: 0066 went back although an action takes donations" >&2
  exit 1
fi
case "$output" in
  *"0066 downgrade refused"*) ;;
  *)
    printf '%s\n' "$output" >&2
    echo "poc021-test: ERROR: 0066 downgrade failed for another reason" >&2
    exit 1
    ;;
esac
printf '%s\n' "DELETE FROM charity_action_capability WHERE capability = 'donations';" | series_sql
compose run --rm --no-deps --entrypoint alembic api downgrade "$donations_parent"
if printf '%s\n' "INSERT INTO charity_action_capability (action_id, capability) VALUES ('20000000-0000-4000-8000-000000000001', 'donations');" | series_sql >/dev/null 2>&1; then
  echo "poc021-test: ERROR: the capability check was not put back" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api upgrade head

echo "poc021-test: 0067 goes back and forth while no receipt exists"
compose run --rm --no-deps --entrypoint alembic api downgrade 0066_donations
if printf '%s\n' "SELECT 1 FROM donation_receipt LIMIT 1;" | series_sql >/dev/null 2>&1; then
  echo "poc021-test: ERROR: 0067 downgrade kept donation_receipt" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api upgrade head

echo "poc021-test: 0068 goes back and forth while nothing uses the extra donation"
compose run --rm --no-deps --entrypoint alembic api downgrade 0067_donation_receipts
versions=$(printf '%s\n' "SELECT string_agg(version::text, ',' ORDER BY version) FROM action_template_version WHERE template_key = 'krapfentaxi';" | series_sql)
if [ "$versions" != "1,2" ]; then
  echo "poc021-test: ERROR: 0068 downgrade kept template version 3: $versions" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api upgrade head
template=$(printf '%s\n' "SELECT form.allow_donation::text || '/' || (SELECT string_agg(capability, ',' ORDER BY capability) FROM action_template_capability WHERE template_key = 'krapfentaxi' AND template_version = 3) FROM action_template_order_form AS form WHERE form.template_key = 'krapfentaxi' AND form.template_version = 3;" | series_sql)
if [ "$template" != "true/acquisition,delivery,donations,invoicing,offerings,ordering" ]; then
  echo "poc021-test: ERROR: Krapfentaxi template version 3 is wrong: $template" >&2
  exit 1
fi

echo "poc021-test: 0073 keeps logos immutable and goes back only without one"
logo_sha=$(printf 'a%.0s' $(seq 1 64))
printf '%s\n' \
  "INSERT INTO user_account (id, email, display_name, status) VALUES ('95720000-0000-4000-8000-000000000001', 'logo-0073@leonaid.invalid', 'Logo 0073', 'active');" \
  "INSERT INTO document_logo (sha256, media_type, width, height, size_bytes, storage_bucket, object_key, storage_version_id, uploaded_by_user_id, uploaded_at) VALUES ('$logo_sha', 'image/png', 10, 5, 100, 'leonaid', 'legal/logos/$logo_sha.png', 'v1', '95720000-0000-4000-8000-000000000001', now());" |
  series_sql
for statement in \
  "UPDATE document_logo SET width = 11 WHERE sha256 = '$logo_sha';" \
  "DELETE FROM document_logo WHERE sha256 = '$logo_sha';" \
  "INSERT INTO document_logo (sha256, media_type, width, height, size_bytes, storage_bucket, object_key, storage_version_id, uploaded_by_user_id, uploaded_at) VALUES ('$(printf 'b%.0s' $(seq 1 64))', 'image/gif', 10, 5, 100, 'leonaid', 'legal/logos/gif', 'v1', '95720000-0000-4000-8000-000000000001', now());" \
  "INSERT INTO document_logo (sha256, media_type, width, height, size_bytes, storage_bucket, object_key, storage_version_id, uploaded_by_user_id, uploaded_at) VALUES ('$(printf 'c%.0s' $(seq 1 64))', 'image/png', 4001, 5, 100, 'leonaid', 'legal/logos/wide', 'v1', '95720000-0000-4000-8000-000000000001', now());"; do
  if printf '%s\n' "$statement" | series_sql >/dev/null 2>&1; then
    echo "poc021-test: ERROR: document_logo accepted: $statement" >&2
    exit 1
  fi
done
if output=$(compose run --rm --no-deps --entrypoint alembic api downgrade 0072_privacy_officer_role 2>&1); then
  echo "poc021-test: ERROR: 0073 went back although a logo exists" >&2
  exit 1
fi
case "$output" in
  *"0073 downgrade refused"*) ;;
  *)
    printf '%s\n' "$output" >&2
    echo "poc021-test: ERROR: 0073 downgrade failed for another reason" >&2
    exit 1
    ;;
esac
printf '%s\n' \
  "ALTER TABLE document_logo DISABLE TRIGGER document_logo_immutable;" \
  "DELETE FROM document_logo WHERE sha256 = '$logo_sha';" \
  "ALTER TABLE document_logo ENABLE TRIGGER document_logo_immutable;" \
  "DELETE FROM user_account WHERE id = '95720000-0000-4000-8000-000000000001';" |
  series_sql
compose run --rm --no-deps --entrypoint alembic api downgrade 0072_privacy_officer_role
if printf '%s\n' "SELECT issuer_logo_sha256 FROM legal_configuration_version LIMIT 1;" | series_sql >/dev/null 2>&1; then
  echo "poc021-test: ERROR: 0073 downgrade kept issuer_logo_sha256" >&2
  exit 1
fi
compose run --rm --no-deps --entrypoint alembic api upgrade head

echo "poc021-test: 0074 finds the legal basis of old records and keeps withdrawals"
compose run --rm --no-deps --entrypoint alembic api downgrade 0073_document_logos
# Three versions with the same text: 9074 was in force, 9075 only approved,
# 9076 came later. A record from before any activation has no version.
series_sql <<'SQL'
INSERT INTO legal_configuration_version (
    id, version, legal_name, street_line_1, postal_code, city, country_code,
    tax_identifier, issuer_email, bank_account_holder, iban, tax_treatment,
    tax_rate_basis_points, tax_note, number_prefix, number_width,
    payment_terms_days, public_order_legal_basis, public_order_notice_text,
    consent_text_version, privacy_contact_email, invoice_retention_days,
    commitment_retention_days, contact_retention_days,
    consent_evidence_retention_days, audit_retention_days, e_invoice_decision,
    tax_evidence_id, privacy_evidence_id, created_by_user_id
)
SELECT ('97740000-0000-4000-8000-00000000' || version)::uuid, version,
    'Schema-Nachweis', 'Testweg 74', '86150', 'Augsburg', 'DE',
    '103/052/00000', 'schema@leonaid.invalid', 'Schema-Nachweis',
    'DE89370400440532013000', 'tax_exempt', 0,
    'Steuerbefreit laut Schema-Nachweis.', 'SN', 5, 14,
    'Vertragserfüllung für den Schema-Nachweis ' || version || '.',
    'Schema-Nachweis: Datenschutzhinweis für die öffentliche Bestellung.',
    'schema-v74', 'datenschutz@leonaid.invalid', 3650, 3650, 730, 3650, 3650,
    'pending', 'STEUER-SCHEMA-074', 'DATENSCHUTZ-SCHEMA-074',
    '10000000-0000-4000-8000-000000000001'
FROM generate_series(9074, 9076) AS version;
INSERT INTO audit_event (
    id, event_type, entity_type, entity_id, request_id, payload, occurred_at
)
VALUES
    (gen_random_uuid(), 'legal_configuration_activated', 'legal_configuration',
     '97740000-0000-4000-8000-000000009074', 'schema-0074', '{}', '2020-01-01Z'),
    (gen_random_uuid(), 'legal_configuration_activated', 'legal_configuration',
     '97740000-0000-4000-8000-000000009076', 'schema-0074', '{}', '2020-03-01Z');
INSERT INTO consent_record (
    id, twenty_company_id, normalized_recipient, purpose, channel,
    text_version, source, evidence_kind, legal_basis_status, granted_at
)
SELECT ('97740000-0000-4000-8000-0000000000' || number)::uuid,
    gen_random_uuid(), 'schema-0074@leonaid.invalid',
    'public_order_fulfilment', 'email', 'schema-v74', 'public_order_form',
    'notice_acknowledgement', 'confirmed', granted_at::timestamptz
FROM (VALUES
    ('01', '2019-12-01Z'), ('02', '2020-02-01Z'), ('03', '2020-04-01Z')
) AS consent(number, granted_at);
SQL
compose run --rm --no-deps --entrypoint alembic api upgrade head
bases=$(printf '%s\n' "SELECT string_agg(coalesce(version.version::text, 'null'), ',' ORDER BY consent.granted_at) FROM consent_record AS consent LEFT JOIN legal_configuration_version AS version ON version.id = consent.legal_configuration_version_id WHERE consent.normalized_recipient = 'schema-0074@leonaid.invalid';" | series_sql)
if [ "$bases" != "null,9074,9076" ]; then
  echo "poc021-test: ERROR: 0074 legal basis backfill is wrong: $bases" >&2
  exit 1
fi
printf '%s\n' \
  "DELETE FROM consent_record WHERE normalized_recipient = 'schema-0074@leonaid.invalid';" \
  "DELETE FROM audit_event WHERE request_id = 'schema-0074';" \
  "DELETE FROM legal_configuration_version WHERE version BETWEEN 9074 AND 9076;" \
  "UPDATE commitment SET photo_consent_at = '2020-01-01Z', photo_consent_text_version = 'photos-1', photo_consent_revoked_at = '2020-02-01Z' WHERE id = '80000000-0000-4000-8000-000000000001';" |
  series_sql
if output=$(compose run --rm --no-deps --entrypoint alembic api downgrade 0073_document_logos 2>&1); then
  echo "poc021-test: ERROR: 0074 went back although a photo consent is withdrawn" >&2
  exit 1
fi
case "$output" in
  *"0074 downgrade refused"*) ;;
  *)
    printf '%s\n' "$output" >&2
    echo "poc021-test: ERROR: 0074 downgrade failed for another reason" >&2
    exit 1
    ;;
esac
printf '%s\n' "UPDATE commitment SET photo_consent_at = NULL, photo_consent_text_version = NULL, photo_consent_revoked_at = NULL WHERE id = '80000000-0000-4000-8000-000000000001';" | series_sql

echo "poc021-test: OK: build from empty, upgrade, constraints and data retention proven"
