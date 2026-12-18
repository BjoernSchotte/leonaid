# Pilot release, migration and rollback

This runbook is the binding operations path for a LeonAid release.
It connects the hardened pilot topology, the deployment doctor, the
encrypted recovery point, maintenance mode and the existing
core/Twenty/RustFS migrations. It replaces neither a functional approval nor
any of the decisions due in `specs/leonaid-pilot/DECISIONS.md`.

## Roles and hard limits

- The **release owner** starts a CalVer release with `./leonaid release`.
  The `Release` workflow promotes the seven LeonAid images (core, web, PWA,
  public, proxy, survey validator and campaign site) that CI on `main`
  built per input key (`<name>:inputs-<hash>`,
  `tools/release/image_inputs.py`; pull requests push only
  `branch-inputs-<hash>`, which no release resolves). The workflow refuses
  any digest without an attestation signed by `ci.yml` on `refs/heads/main`
  that names the image and its input key (`tools/release/provenance.py`),
  and
  attaches `release-images.env` and both release manifests to the GitHub
  release (see `apps/docs/.../ops/how-to/release-a-version.md`). An image
  whose build inputs did not change keeps its digest from release to
  release.
- The **operator** upgrades an installation to exactly this manifest, with
  an optional rehearsal on staging first.
- The **functional approver** confirms the golden journey, invoice content
  and relevant configuration; they do not work directly in the database.
- On the target system only `pull`, `up --no-build`, documented migrations,
  smoke tests and, if needed, restore run. A build, a live-code mount or
  ad-hoc resolution of new dependencies is forbidden.
- A failed migration, readiness or functional smoke test does not lift
  maintenance mode.

## 1. Create the manifest from the effective configuration

The approved commit, the private `0600` environment file and all published
images with tag **and** digest must already be fixed. First, write the
effective Compose configuration:

```sh
docker compose \
  --project-name leonaid-staging-club-111 \
  --env-file /etc/leonaid/staging.env \
  --file infra/compose/compose.yml \
  --file infra/pilot/compose.yml \
  config --format json >.local/pilot/evidence/staging-compose.json
```

The manifest takes over the twelve service images actually in use and also
binds:

- the full Git commit and release ID;
- all Alembic revisions with SHA-256 and the expected head;
- OpenAPI, the compatibility matrix and the Typst invoice template with SHA-256;
- golden dataset and template version;
- required gates and the rollback boundary per stateful component.

```sh
./leonaid pilot-release-manifest create \
  --release-id pilot-2026-01 \
  --version 2026.1.0 \
  --git-commit "$(git rev-parse HEAD)" \
  --deployment-mode production \
  --compose-config .local/pilot/evidence/staging-compose.json \
  --output .local/pilot/evidence/release-2026.1.0.json

./leonaid pilot-release-manifest verify \
  --manifest .local/pilot/evidence/release-2026.1.0.json \
  --expected-commit "$(git rev-parse HEAD)" \
  --compose-config .local/pilot/evidence/staging-compose.json
```

`production` accepts no local image, no floating tag and no digest without a
tag. A diverging migration, a changed template or a difference between
manifest and Compose blocks before the first write.
`pilot-deploy` is the technical, manifest-bound start/reconcile without
migration. It can be used for the first staging setup and the functional
pre-acceptance:

```sh
./leonaid pilot-deploy \
  --env-file /etc/leonaid/staging.env \
  --backup-manifest /var/lib/leonaid/evidence/latest-backup-manifest.json \
  --release-manifest .local/pilot/evidence/release-2026.1.0.json
```

`pilot-deploy` checks the due decisions before the start, uses no `build`,
waits for the real health state and then runs the full doctor against the
running environment.

The upgrade of a running installation runs only through `upgrade`. The
operator types one command; the paths come from `/etc/leonaid/upgrade.env`
(`infra/pilot/systemd/upgrade.env.example`):

```sh
cd /opt/leonaid && ./leonaid upgrade v2026.12.5
```

`--latest` takes the newest release; `--channel edge` takes the build of the
newest `main` commit (pre-release `edge`, version `edge-<shortsha>`, staging
only; `infra/pilot/systemd/leonaid-auto-upgrade.timer` runs `--follow` every
minute, which is `--channel edge` or `--latest` by `LEONAID_UPGRADE_CHANNEL`
edge or stable).
Both do nothing when that build is installed already: `--latest` after one
request for the `releases/latest` redirect (not the rate-limited REST API), `--channel edge` after downloading only the edge
`release-images.env` (a release download URL, no REST API rate limit). An
idle edge run logs one line and ends within seconds; systemd starts no
second run while one is active, and the stack lock skips a run during a
backup, restore or manual upgrade. Edge is published right after CI's Build
job, before the checks of that push finish: staging is an early warning, and
a release still requires the green `CI gate` of its commit.

`./leonaid upgrade --prepare v2026.12.5` (also `--latest`, `--channel edge`)
does the slow part ahead of the maintenance window and changes nothing: it
downloads and verifies the assets, fetches the tag, pulls every image and
runs the pre-checks and the change plan from a temporary git worktree of the
release with a temporary copy of the env file that carries the new pins. The
checkout, the env file and the running stack stay as they are, so the
nightly backup keeps working on the installed release. The upgrade itself
then reuses the verified download, finds every image present and starts
warm.

It downloads the release's `release-images.env`, manifests and `SHA256SUMS`
into `/var/lib/leonaid/releases/<version>/` and verifies them, checks out the
tag (which must be the release commit), continues with that tag's own
`leonaid`, writes the nine pin lines into the env file, images by digest
alone, so an unchanged image keeps its line and its containers (the previous
file stays as `operator.env.before` next to the assets) and selects
`release-manifest-cms.json` when the CMS is enabled. Then:

1. **Pre-check, nothing changes yet.** The command verifies the manifest
   against the checkout and Compose and runs the doctor. Then the release's
   Core image reads the installed schema. If it does not know that schema,
   the release is older than the installation or a release in between must
   be installed first; the command stops. Every release image is pulled
   before the downtime. A change plan compares the image IDs of the running
   services with the release's: Twenty with unchanged images keeps running
   and is not migrated, an unchanged RustFS is not recreated, an unchanged
   CMS skips the migration controller. A second plan line names the LeonAid
   images that change and those that do not (`upgrade: plan: images changed:
   web; unchanged: core, …`). Anything it cannot compare (also a
   service without a running container) counts as changed; `--full` forces
   every step. Trade-off: an unchanged Twenty keeps accepting CRM edits
   during the upgrade; a restore to the recovery point loses them. Use
   `--full` when that is not acceptable.
2. **Maintenance and recovery point.** It enables maintenance mode and
   closes CMS traffic first, so nothing is written after the recovery point.
   Then it creates a fresh encrypted recovery point in the restic repository
   on the host's own disk, `recovery-repository/` next to the configured
   backup manifest (`/var/lib/leonaid/evidence/recovery-repository`; same
   restic password, no network in the window), with a structural
   `restic check`. It keeps a copy of the manifest
   (`latest-backup-manifest.pre-upgrade-<time>.json`); later nightly backups
   rewrite the configured manifest, never this copy. The writers are stopped
   only for the dumps and archives (seconds) and restart while restic runs;
   an unchanged Twenty is frozen (`docker pause`) instead of restarted. A
   failed backup ends maintenance mode again on the unchanged containers and
   stops the upgrade: nothing was migrated.
3. **Change.** It runs the RustFS, Twenty, Core and CMS migrations of the
   changed components, starts without a build (Compose recreates only
   changed services; `pilot-deploy: timing:` lines show each recreated
   service's time to ready and the services that kept running), applies the
   Twenty schema (with
   `--twenty-bootstrap-file`) and lifts maintenance mode. A final doctor run
   checks the installation.
4. **Offsite copy, after the downtime.** `restic copy` sends the recovery
   point (and any earlier one whose copy failed) to the offsite repository
   (`RESTIC_REPOSITORY`) with its tags `pre-upgrade` and
   `manifest-<sha256>`; the nightly retention keeps those snapshots (newest
   three, all of the last 30 days). Then the host keeps the newest three
   recovery points. If the copy fails, the upgrade has still succeeded: it
   prints a framed `WARNING` and ends with `recovery point: … (on this host
   only: the offsite copy failed)`. Every nightly `pilot-backup` copies what
   is missing; it also reads all offsite data back (`check --read-data`) and
   applies the retention.

Every phase is logged with a time stamp, and the end lists the duration of
each phase.

The long form takes the paths as options for a checkout that the operator
switched and whose env file already carries the pins:

```sh
./leonaid upgrade \
  --env-file /etc/leonaid/production.env \
  --backup-manifest /var/lib/leonaid/evidence/latest-backup-manifest.json \
  --release-manifest /var/lib/leonaid/evidence/release-2026.1.0.json \
  --password-file /secure/leonaid/restic-password \
  --credentials-file /secure/leonaid/restic-backend.env
```

Production builds no images and runs no unbound `head` migration. Target
revision, files and SHAs come from the verified manifest.

## 2. Staging (optional)

Staging is a rehearsal, not a gate: production does not ask for it. A staging
installation may run on another host, for example a VM in the club's own
network, and waits for no decision in `DECISIONS.md`.

1. Restore the latest production backup into the staging project with
   `./leonaid pilot-restore` (staging has its own domains, bucket, SMTP and
   secrets; see [`README.md`](README.md)).
2. Run the same `upgrade` there with the new release manifest.
3. Check the golden journey, documents and campaign pages.
4. Then run `upgrade` on production.

## 3. CMS and monitoring

With `LEONAID_CMS_ENABLED=true` the release manifest is the CMS manifest
(`release-manifest-cms.json`), and `upgrade` also migrates the CMS, in
maintenance mode after Core and before the deploy. It closes CMS traffic as
soon as maintenance starts, so editors (who write without Core) cannot change
anything after the recovery point. Its recovery point (taken under
maintenance, after the close) holds the CMS database, setup state and media. The
command recreates `campaign-site` on the release image without starting it,
and `tools/pilot_release/migrate-cms.sh` verifies that image against the
checkout, closes CMS traffic and runs `upgrade-emdash` when the image brings
EmDash migrations, else `verify`. CMS traffic reopens only after the migrated
state verifies; the deploy then starts the CMS. `pilot-deploy` refuses a
release with pending CMS migrations and points to `upgrade`.

When the release does not change the `campaign-site` image, `upgrade`
runs no CMS migration, but CMS traffic is closed from maintenance-on until
the deploy and the Twenty schema step passed, so nothing is written to the
CMS after the recovery point.

`upgrade` and `pilot-deploy` start the monitoring profile (exporter,
Prometheus, Alertmanager) with every deploy, so the watchdog heartbeat
survives the release.

## 4. Failure and rollback

On a failure the command says where it stopped:

- **Before maintenance mode** (download, pre-check): the installation keeps
  running on its images. With `upgrade VERSION` the checkout and the env
  file name the new release already; fix the cause and run the same command
  again, or put `operator.env.before` back and check out the previous tag.
- **The backup** (under maintenance): nothing was migrated. The command ends
  maintenance mode again on the unchanged containers and reports
  `the recovery point could not be taken`; then as above. Only if ending
  maintenance fails too, it stays on and the marker says
  `recovery manifest: none`; `--clear-failed` and the same upgrade then
  continue under maintenance and take a new recovery point.
- **After the backup**: maintenance mode stays on, so nobody changes data.
  The command prints the kept manifest copy and the complete
  `./leonaid pilot-restore` command for it.
- **The final doctor run** after maintenance mode ended: reported as such;
  users may already have written again.

In the last two cases the command writes `upgrade-failed` next to the backup
manifest (recovery manifest and restore command). The recovery point of a
failed upgrade exists on the host only (the offsite copy follows a
successful upgrade): keep `recovery-repository/`. `pilot-restore` takes the
snapshot whose tag matches the manifest's SHA-256, from that repository first
and else from the offsite one, so a kept pre-upgrade manifest restores
exactly its recovery point even after newer backups. Every upgrade, the staging
timer too, refuses while it exists. `./leonaid upgrade --clear-failed` is the
acknowledgement. It removes the marker and writes `upgrade-resume`, which
holds the failed attempt's recovery manifest. Without a marker but with
maintenance mode on, it takes the newest `*.pre-upgrade-*.json` instead.
While maintenance mode is on, an upgrade (by hand or the staging timer) runs
only with that note. It resumes under maintenance mode, skips the pre-check
doctor and the backup (the database is past the recovery point already),
names the recorded recovery manifest in every failure message, and deletes
the note on success. Do not lift maintenance mode by hand first:
`maintenance.sh disable` needs the services that the failed release left
unhealthy. Backup, upgrade and restore share one lock
(`/var/lib/leonaid/stack.lock`, `LEONAID_STACK_LOCK`), so none of them runs
while another works on the host.

Then either fix the cause, run `--clear-failed` and run the `upgrade` again
(every step is repeatable; see the CMS notes below), or go back:

1. Stop the faulty project. Do not correct data manually.
2. Following the boundaries in
   [`../upgrade/README.md`](../upgrade/README.md), restore all stateful
   components together from the kept recovery point into an explicitly
   confirmed `leonaid-restore-*` project, with the printed `pilot-restore`
   command (it reads the recovery repository on the host).
3. Start the previous release there with its unchanged manifest and
   `pilot-deploy` (no build).
4. Check readiness, the golden journey and documents, then switch the
   domains to the restored project.

An operator needs no SQL access for this. Direct database work counts as a
failed operations proof.

CMS: when the CMS step of `upgrade` fails, CMS traffic stays closed and
`campaign-site` stays stopped; Core and the rest of the release are not
touched further (the deploy does not run). The proof shows that a failing
EmDash migration rolls back completely (one transaction), so the database
keeps the previous state.

1. **Retry forward first** when the cause is transient or fixed (a pull or
   network error, a timeout, a corrected release image): run
   `./leonaid upgrade --clear-failed` and then `upgrade` again; it resumes
   under maintenance mode without a new backup. It accepts the
   closed CMS when no `<project>-cms-migration-lock` container exists, and
   reopens traffic only after the migrated state verifies. A failure before
   the CMS step (backup, maintenance, Core migration) changed no CMS data:
   rerun as well.
2. **Restore** when the rerun fails again or the database was changed
   partly. Never start the previous CMS image against a partly or fully
   migrated CMS database; `pilot-deploy` with the previous manifest refuses
   the closed CMS. Roll back with steps 3 to 8:
restore the recovery point of this release (it contains the CMS database,
its setup state, the media and, through the release manifest, the CMS image)
into a fresh `leonaid-restore-*` project, start it with the previous release
manifest, check the campaign pages and switch over. Orders and edits made
after the recovery point are lost (release spec R8).

## Reproducible technical proof

```sh
./leonaid test-pilot-release
```

The test uses no mocks. It runs release v1 and v2 with real core
PostgreSQL, Twenty, RustFS, Restic, Typst PDFs and Chromium. It creates a
real missing Alembic revision, proves that the write lock stays in place,
restores, upgrades to the same manifest again, also creates a cross-system
post-smoke failure and restores again. Both isolated Compose projects and
their volumes are removed afterwards. Sanitized local evidence is stored
under `.artifacts/pilot043/`.
