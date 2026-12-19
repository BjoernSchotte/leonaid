---
title: Upgrade and roll back
description: Update pinned Core, Twenty, RustFS, and EmDash versions behind a maintenance boundary with a tested recovery path.
docId: DOC-P024
audience: [ops]
diataxis: how-to
contentRevision: 17
reviewedRevision: 17
verifiedAgainst: ec05fb9aa2353169a93f87764acd128981044971
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

## Review pins and vulnerability findings

Renovate (`renovate.json`) opens grouped update PRs every Monday for
container images, `uv.lock`, `bun.lock`, and GitHub Actions digests. Security
fixes arrive at once in separate PRs. Twenty, PostgreSQL, Valkey, and RustFS
get their own PRs with the label `needs-upgrade-runbook`; follow the steps
below for them. Nothing merges automatically.

Upstream projects also rebuild an existing tag for security patches, for
example `postgres:16.15-alpine3.24`. The version stays, the digest changes.
Pull-request CI does not fail on this: it only requires that every pinned
digest is still in the registry. The daily `Image pin drift` workflow finds
moved tags and opens one PR from the branch `pins/repin-images`. That PR
rewrites every file that carries an old digest. Review it like any image
update: the full CI, including the security job, runs on it. To fix drift
locally, run `./leonaid repin-images` (or `--image postgres` for one system),
then commit and run `./leonaid check`.

`infra/locks/external-systems.lock` records `reviewedAt` and `nextReviewOn`.
`./leonaid check` fails once `nextReviewOn` has passed. To re-review, compare
every pinned tag with its latest upstream release and advisories, upgrade or
consciously keep it, and run `./leonaid check` and `tools/ci/security.sh`.
Then set `reviewedAt` to the review date and `nextReviewOn` to at most three
months later. The checker refuses more than six months.

The vulnerability gate of the CI (`tools/security/vulnerability-scan.sh`)
finds every fixable HIGH or CRITICAL finding. A pull request fails only for
findings in what it changes (an image pin, a Dockerfile, a lockfile, a
waiver); other findings are warnings and appear in one GitHub issue with the
label `security-remediation`. The nightly run and every release fail on all
of them, so no release ships a known unwaived vulnerability:

- Trivy scans the checkout, all LeonAid images, and every third-party runtime
  image listed in `infra/security/image-scan-scope.json`. Each system in the
  lock must be either scanned or excluded there with a reason.
- OSV-Scanner audits `uv.lock` and `bun.lock`.

If no fix exists yet, add a waiver to
`infra/security/vulnerability-allowlist.json` with the advisory id, the
affected targets, a reason, the reviewer, `reviewedOn`, and `expires` (at most
90 days later). An expired waiver fails `./leonaid check` and the security
job. Then upgrade and delete the waiver, or review it again.

## Upgrade

First update `infra/locks/external-systems.lock`, `infra/locks/images.env`, and
`infra/upgrade/compatibility-matrix.json`. Read release notes and migrations,
run `./leonaid check` and `./leonaid test-upgrade`, and record the maintenance
window, owner, and a fresh recovery point.

1. Run `infra/upgrade/maintenance.sh enable` and verify that writes return
   `503 maintenance_mode` with `Retry-After`.
2. Create and verify an encrypted backup.
   Then run `infra/upgrade/twenty-queue-store.sh migrate` (part of
   `upgrade`). It drains the queues of a Redis 7.4 store with the old
   Twenty worker and empties the volume, because Valkey cannot load it.
3. Update RustFS and start Twenty once to initialise its prerequisites.
   Starting the target services makes Compose recreate `core-postgres` and
   `twenty-postgres` with the new PostgreSQL image on the same volumes. A minor release within major
   version 16 keeps the data format, so no dump or `pg_upgrade` runs.
   `./leonaid test-upgrade` proves this from the previous pinned release.
4. Stop Twenty Server and run its official `command:prod
run-instance-commands` and `command:prod upgrade` commands through the
   pinned Compose service. Both must exit with zero.
5. Apply the declared Twenty schema with `tools/twenty/provision.py apply`
   (locally `./leonaid provision-twenty`) before Core starts. Core writes and
   reads the provisioned CRM match key field; without it, CRM writes fail.
6. Backfill the CRM match keys of existing companies and people with
   `python -m leonaid.entrypoints.crm_match_keys` in the Core image (locally
   `./leonaid repair-crm-match-keys`). The run is idempotent and changes only
   records whose stored key differs from their name.
7. Migrate Core explicitly, start services, and verify images, schemas, health
   checks, the Golden contract, and the browser journey.
8. Disable maintenance only after those checks pass.

## Upgrade an installation

An upgrade is one command. Run it as the operator account in the checkout:

```sh
cd /opt/leonaid
./leonaid upgrade v2026.12.5
```

Once per server, before the first upgrade, create `/etc/leonaid/upgrade.env`
from `infra/pilot/systemd/upgrade.env.example` (owner `leonaid`, mode
`0600`). It holds paths only: the first five lines are those of
`/etc/leonaid/backup.env`; add the Twenty bootstrap file if the upgrade should
apply Twenty schema changes. Options such as `--env-file` override a path
from that file; `--config FILE` names another file.

The command:

1. Downloads `release-images.env`, both release manifests and `SHA256SUMS`
   of the GitHub release with `curl` into
   `/var/lib/leonaid/releases/<version>/` and checks every hash, the nine pin
   lines and both manifests. A mismatch stops it; nothing has changed.
2. Fetches the tags, checks that the tag is the commit that
   `release-images.env` names and checks it out. The checkout must have no
   local changes. Then the new version's own `leonaid` continues, so the
   upgrade logic of the target version runs.
3. Writes the nine pin lines into the environment file and leaves every other
   line as it is. Images are written by digest alone
   (`ghcr.io/<owner>/leonaid/web@sha256:…`), without the tag of
   `release-images.env`: an image the version did not change keeps exactly
   its line, so its containers keep running. The previous file stays as
   `/var/lib/leonaid/releases/<version>/operator.env.before`. Nobody copies
   image lines by hand any more.
4. Pre-check without changes: the doctor runs, every image of the version is
   pulled before the downtime, and the new Core image reads the installed
   schema. If it does not know the schema, the upgrade stops: the version is
   older than the installation, or a version in between must be installed
   first.
5. Change plan: it compares the image of every running service with the new
   one. Twenty with unchanged images keeps running and is not migrated; an
   unchanged RustFS is not recreated; an unchanged campaign site skips the CMS
   migration. A second line lists the LeonAid images, for example
   `upgrade: plan: images changed: web; unchanged: core, pwa, public, proxy,
   survey-validator`. Whatever it cannot compare counts as changed. `--full`
   takes every step anyway.
6. Maintenance mode (the Core worker stops, Twenty only when it changes)
   and closed CMS traffic. From here on nobody writes.
7. Recovery point under maintenance: an encrypted backup into the restic
   repository on the server's own disk,
   `/var/lib/leonaid/evidence/recovery-repository` (next to the backup
   manifest, same restic password), with a structural `restic check`. No
   network is involved, so it takes seconds, not minutes. The writers stop
   only for the dumps and archives and restart while restic runs; an
   unchanged Twenty is frozen (`docker pause`) instead of restarted. A copy
   of the backup manifest (`….pre-upgrade-<time>.json`) is kept; later
   nightly backups do not overwrite it. If the backup fails, the command
   ends maintenance mode again on the unchanged containers and stops:
   nothing was migrated.
8. Migrations, CMS traffic open again, start (Compose recreates only changed
   services), maintenance off, final doctor. The start prints one
   `pilot-deploy: timing:` line per recreated service (created and ready, in
   seconds since the start) and the services that kept running. `api` is
   recreated with every version because it reports the version and commit;
   the other services only when their image or configuration changed. The
   first upgrade to a version with digest-only pins recreates every LeonAid
   service once, because the image lines change from `name:tag@digest` to
   `name@digest`.
9. After the downtime, `restic copy` sends the recovery point to the offsite
   repository (`RESTIC_REPOSITORY`), then the server keeps the newest three
   recovery points. The snapshot keeps the restic tags `pre-upgrade` and
   `manifest-<sha256>`: the nightly retention keeps the newest three
   pre-upgrade snapshots and all of the last 30 days. If the copy fails, the
   upgrade still succeeded, but it prints a framed `WARNING` and ends with
   `(on this host only: the offsite copy failed)`; the next nightly backup
   copies what is missing. The nightly backup also reads all offsite data
   back (`restic check --read-data`) and prunes.

Trade-off of the change plan: an unchanged Twenty keeps running during the
upgrade, so CRM edits stay possible after the recovery point. If the upgrade
fails and you restore that recovery point, those edits (a few minutes at most)
are lost. Use `--full` when nobody may edit the CRM during the upgrade.

Every phase starts with a time stamp (`[14:02:31] upgrade: phase: backup`),
and the end lists how long each phase took. The backup also stamps its steps
(`backup: step: dumps`).

### Prepare before the maintenance window

`./leonaid upgrade --prepare v2026.12.6` (also `--latest` or
`--channel edge`) does the slow part beforehand and changes nothing: it
downloads and verifies the release files, fetches the tag, pulls every image
and runs the pre-checks and the change plan from a temporary checkout of the
release (a git worktree under `/var/lib/leonaid/releases/<version>/`, removed
afterwards). The checkout, the environment file and the running services stay
as they are. The upgrade itself then reuses the verified download and finds
every image present:

```sh
./leonaid upgrade --prepare v2026.12.6   # any time before
./leonaid upgrade v2026.12.6             # in the maintenance window
```

`./leonaid upgrade --latest` takes the newest published version and does
nothing when it is installed already. `./leonaid upgrade --channel edge`
takes the build of the newest `main` commit (the `edge` pre-release; its
version is `edge-<shortsha>`) and checks out that commit, which must be on
`main` and descend from the installed commit (no downgrade). It refuses
unless `/etc/leonaid/upgrade.env` contains `LEONAID_UPGRADE_CHANNEL=edge`, which
only a staging host sets. Production stays on explicit versions. The long form with
`--release-manifest` still works for a checkout that you switched yourself:
then copy the pin lines of `release-images.env` into the environment file
first.

Backup, upgrade and restore never run at the same time on one host: they
share the lock `/var/lib/leonaid/stack.lock` (another path with
`LEONAID_STACK_LOCK`). A command started by hand while another holds it stops
with exit code 75; the systemd timers skip their run quietly.

### The first upgrade from a version without this command

Versions up to v2026.12.4 know only the long form. For the first upgrade to
a version with `upgrade VERSION`, check the tag out by hand once; the new
command then downloads, verifies and writes the pins itself:

```sh
cd /opt/leonaid
git fetch --force --tags && git checkout v2026.12.5
./leonaid upgrade v2026.12.5
```

Staging is optional. For a rehearsal, restore the latest production backup on
the staging host with `./leonaid pilot-restore`, run the same `upgrade` there
and check the user interface. A staging installation waits for no decision in
the register.

## Edge on Kubernetes

Edge can also run on a Kubernetes cluster under Argo CD instead of a staging
host. The CI job `edge` then commits the digests of each build to the branch
`deploy/edge`, and Argo CD deploys `deploy/k8s/overlays/edge` of that branch.
The manifests are generated from the same Compose files as staging and
production (`sh tools/deploy/render.sh`; CI fails when they are stale). The
first sync provisions Twenty and the CMS database and media bucket. After
each sync a job creates the edge System Admin, completes the EmDash editor
setup as that admin (sign-in code from the edge Mailpit), installs the
campaign schema and runs a smoke test through the proxy. A release with new
EmDash migrations applies them under closed CMS traffic before the CMS
restarts. Edge data is
disposable: there is no backup and no maintenance mode. A Compose host with
`LEONAID_UPGRADE_CHANNEL=stable` keeps rehearsing the production upgrade for
each release.

Edge starts without an action. To test with the configuration of a real one,
export it on the source installation (read-only; configuration only, no
orders, contacts or members):

```sh
python3 tools/deploy/edge_seed.py export-sql krapfentaxi-2027 \
  | docker exec -i <core-postgres container> psql -U leonaid -d leonaid -tA \
  > action.json
```

Put `action.json` into the ConfigMap `leonaid-edge-seed` of the edge
namespace, outside this repository. The next sync copies the action into edge
when edge has none yet; its progress starts at zero, the edge System Admin
becomes its charity admin, and the public app renders it until edge has a
campaign page for it.

The campaign page comes the same way with `tools/deploy/edge_campaign_seed.py`
(`export-sql`, `export-media-js`, `pack`): the published page, its live
revision, its images and their files, in the ConfigMaps
`leonaid-edge-campaign` and `leonaid-edge-campaign-1` to `-16`. After the CMS
setup the sync uploads the images to the edge bucket, inserts the page while
edge has none, and turns on the campaign page for the action's alias as the
source installation has it.

## Staging: upgrade automatically

A staging host can upgrade by itself, as an image updater does:
`leonaid-auto-upgrade.timer` runs `./leonaid upgrade --follow` every minute,
and `LEONAID_UPGRADE_CHANNEL` in `/etc/leonaid/upgrade.env` says what it
follows. Without that line the unit does nothing.

- `edge` follows `main` (the same as `--channel edge`). Edge is published
  about two minutes after each push to `main`, before the checks of that push
  finish, so staging is an early warning, not a tested build.
- `stable` follows releases (the same as `--latest`). This is the release
  rehearsal host when edge runs on a Kubernetes cluster (see below): each new
  release runs the exact production upgrade there first.
  A host that followed edge before runs a newer `main` commit than the newest
  release: it waits for the next release instead of going back.

When the newest build is installed already, the run asks GitHub through a
release download URL or the `releases/latest` redirect, never the GitHub
REST API with its limit of 60 requests per hour without a token. It writes
one line to the journal and stops within a few seconds. systemd starts no
second run while one is active, and while a backup, restore or manual upgrade
holds the lock, the run is skipped with one line. The unit logs its output at
`notice` and drops systemd's own start and stop lines (`SyslogLevel=notice`,
`LogLevelMax=notice`); failures stay in the journal. After an update of the
unit files, run `systemctl daemon-reload && systemctl restart
leonaid-auto-upgrade.timer`. A failure leaves maintenance mode on, like a
failed upgrade by hand, and every later run refuses until you clear the
failure (see "Roll back"); the journal (`journalctl -u leonaid-auto-upgrade`)
names the restore command. Never
enable the timer on a production host.

On the staging host, as root:

```sh
cp /opt/leonaid/infra/pilot/systemd/leonaid-auto-upgrade.* /etc/systemd/system/
install -o leonaid -g leonaid -m 0600 \
  /opt/leonaid/infra/pilot/systemd/upgrade.env.example /etc/leonaid/upgrade.env
# in /etc/leonaid/upgrade.env: point LEONAID_ENV_FILE at the staging env
# file (e.g. /etc/leonaid/staging.env) and add LEONAID_UPGRADE_CHANNEL=edge
systemctl daemon-reload && systemctl enable --now leonaid-auto-upgrade.timer
```

The account `leonaid` must own `/opt/leonaid` and
`/var/lib/leonaid/releases`, reach GitHub and use Docker.

## Roll back

If an upgrade fails after the backup, maintenance mode stays on and the
command prints the kept manifest copy and the complete `./leonaid
pilot-restore` command. The recovery point of a failed upgrade exists only in
`/var/lib/leonaid/evidence/recovery-repository` on the server, because the
offsite copy follows a successful upgrade; keep that directory.
`pilot-restore` takes the snapshot that carries the manifest's SHA-256, from
that repository first and otherwise from the offsite one, so a kept
pre-upgrade manifest restores exactly its recovery point, even after newer
nightly backups. If the backup itself fails, nothing was migrated: the
command ends maintenance mode again. Only if that fails too, maintenance
stays on and the marker says `recovery manifest: none`; after
`--clear-failed` the same upgrade continues under maintenance and takes a new
recovery point first. The command also writes
`/var/lib/leonaid/evidence/upgrade-failed` (next to the backup manifest) with
the same two lines. While that file exists, every upgrade refuses, the
staging timer too, so nothing upgrades again and again over a broken
installation.

To go forward, fix the cause (for example, a corrected build), then
acknowledge the failure and run the upgrade again:

```sh
./leonaid upgrade --clear-failed
./leonaid upgrade v2026.12.6        # or --channel edge on staging
```

`--clear-failed` removes the marker and writes the resume note
`/var/lib/leonaid/evidence/upgrade-resume` with the recovery manifest of the
failed attempt. If the marker is missing but maintenance mode is on, it takes
the newest `….pre-upgrade-*.json`. With maintenance mode on, an upgrade runs
only with that note, the staging timer too. It resumes: maintenance stays on,
no new backup is taken (the database is already past the recovery point), and
migrations, deploy and health check run again. Every failure message names
the recorded recovery point, and success deletes the note. Do not run
`infra/upgrade/maintenance.sh disable` first: it needs the healthy services
that the failed release did not bring up.

To go back instead, restore that backup as below. Then clear the marker in
the same way.

The image pins of the previous version are in
`/var/lib/leonaid/releases/<version>/operator.env.before`; use that file for
the environment of the restored project.

After the first schema write, rollback means restore. Never start an older
image against a forward-migrated database. Keep writes blocked, stop the
failed project, and restore the same recovery point into a new, explicitly
confirmed project. Redis 7.4 cannot read Valkey's data files either, so an
older release never starts on a migrated queue volume; the restored project
starts with an empty one.

## Twenty 2.24 to 2.54

Twenty 2.54 closes several security advisories, among them an unauthenticated
invitation takeover in versions up to 2.47. Its upgrade sequence contains
every instance and workspace command since 1.21, so `command:prod upgrade`
migrates a 2.24 database in one step; no intermediate release is needed.
`./leonaid test-upgrade` proves exactly this jump with Golden Data. Twenty
2.54 drops the `isCustom` column of views and now builds indexes and checks
foreign keys of a schema change in background jobs. It refuses further schema
changes until they finish; `tools/twenty/provision.py` waits and repeats the
refused request. The environment variables that LeonAid sets are unchanged.

## RustFS beta.11 to 1.0.4

RustFS 1.0.4 is the first stable release line and fixes the curl, OpenSSL
and Brotli findings of the beta.11 image. It runs on the existing RustFS
volume; no data migration or export is needed. It reads the beta.11 object,
version, bucket and IAM data in place and only adds pool identity, bucket
incarnation and scanner state files under `.rustfs.sys`. The IAM migration in
the 1.0 release notes converts MinIO data (`.minio.sys`) and does not run on a
RustFS volume. The image user (uid 10001), the entrypoint, the `/data` path
and the environment variables that LeonAid sets are unchanged.

`upgrade` enables maintenance, takes the backup and then recreates
`rustfs` on the new image before Twenty and Core migrate. `./leonaid
test-upgrade` and `./leonaid test-pilot-release` start beta.11 with Golden
Data, hash every object version before and after the image swap and fail if
one key, version, delete marker, ETag, metadata entry or SHA-256 differs. They
check this twice: on the upgraded staging project and on the production
attempt restored from the recovery point.

After 1.0.4 has run on the volume, do not start beta.11 again. Roll back by
restoring the full RustFS volume together with Core PostgreSQL from the
recovery point.

## Campaign site migrations in a pilot release

With `LEONAID_CMS_ENABLED=true`, `./leonaid upgrade` migrates the
campaign site itself; there is no manual step. In maintenance mode, after the
Core migrations, it recreates `campaign-site` on the release image without
starting it, verifies the image against the checkout, closes CMS traffic and
runs `upgrade-emdash` when the release brings EmDash migrations (otherwise
`verify`). The release backup taken before contains the CMS database, its
setup state and media. CMS traffic reopens only after the migrated state
verifies. `pilot-deploy` refuses such a release and points to
`upgrade`.

CMS traffic closes as soon as maintenance starts, so editors cannot change
anything after the release's recovery point. If the CMS step fails, CMS
traffic stays closed and the CMS stays stopped; a failing EmDash migration
rolls back completely. First run `./leonaid upgrade --clear-failed` and
`upgrade` again: it resumes under maintenance mode and accepts the closed CMS
when no migration lock remains. If that fails
too, roll back from the release's recovery point as in the release runbook
(`infra/pilot/RELEASE-RUNBOOK.md`, "Failure and rollback"); never start the
previous CMS image on a migrated database.

## EmDash campaign site 0.36 to 1.4

This applies only when the optional campaign site (Compose profile `emdash`)
runs. EmDash 1.4 adds the database migrations `074` to `091`. They touch
existing content: migration `079` rewrites every content date and every
revision snapshot to UTC ISO format, `080` and `081` add unique indexes and
write guards to content and redirects. EmDash runs no migration on its own:
the campaign site checks the schema at startup and refuses a database that is
not fully migrated.

1. Create and verify a recovery point that contains the CMS database, the media
   bucket, the encryption key and the CMS image (`./leonaid backup`).
2. Close CMS traffic with the current image:
   `docker compose … run --rm --no-deps --entrypoint node campaign-site
/app/operator/cms-migration-operator.mjs close`. The durable marker in the
   `cms-bootstrap-state` volume keeps every later CMS process closed.
3. Build the new CMS image and recreate `campaign-site` from it without
   starting it (`docker compose … up --no-deps --no-start campaign-site`).
4. Run the reviewed controller with the same Compose files as the deployment:
   `tools/pilot_release/migrate-cms.sh <checkout> <project> <image>
upgrade-emdash <compose files…>`. It verifies the image identity, refuses an
   unknown or gapped migration history, runs EmDash's own migrator under the
   traffic gate and then checks the exact migration inventory, the campaign
   bindings, the media guards and the campaign schema. A second run applies
   nothing. `verify` must pass afterwards.
5. Check the campaign pages. Then reopen CMS traffic by removing the marker
   (`docker compose … run --rm --no-deps --entrypoint rmdir campaign-site
/app/bootstrap-state/cms-maintenance`) and start `campaign-site`.

If the controller refuses or a migration fails, CMS traffic stays closed. Do
not start the old image against the partly or fully migrated database.
Restore the CMS SQL, media, key and image of the recovery point instead.
`./leonaid test-emdash-spike --case emdash-upgrade` proves this path. It
imports the real Krapfentaxi campaign with EmDash 0.36.0, upgrades the same
database with this controller, compares every content row, revision, media
item and binding before and after, and edits and publishes the page in three
browsers.
