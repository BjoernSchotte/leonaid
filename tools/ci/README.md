# CI runtime

## Tiers

One test tier before the merge (decision E-072, 2026-12-17; it replaces the
fast and post-merge tiers of E-018/E-019): a pull request runs every suite its
changed paths select, browser leaves included, in parallel legs; a push to
`main` runs no test suite; the nightly run repeats everything. There is no
merge queue: GitHub offers none for a repository owned by a personal
account. GitHub-hosted standard runners only, at most 20 jobs at once across
all workflows.

Why (measured 2026-12-16): a pull request broke
`tests/e2e/ui-system.spec.mjs`; the fast tier could not see it, the
post-merge run found it 45 minutes after the merge, and the fix needed a
second pull request plus another 35-minute post-merge run before a release:
about two hours. The post-merge wall time was set by three recovery proofs
(`test-pilot-install` 1635 s, `test-upgrade` 1251 s, `test-pilot-deployment`
1054 s) that the merged pull requests did not need: main had been red for
days, so the diff "since the last green run" had grown to include their
inputs. Every other job took 4 to 6 minutes.

| Event | What runs |
|---|---|
| `pull_request` into `main` | Always: Lint and types; Unit; Build; Security; Vulnerability gate (blocks only targets the pull request touches, see [Vulnerability gate](#vulnerability-gate)); Documentation. Plus every suite the changed paths select (mapping below): Integration shards and Contract, E2E leaves by module paths, specs and the import graph, every non-E2E suite plus the smoke leg for shared or unmapped paths (except Integration / `seed-reset`, which runs only for its own inputs, `SEED_RESET_PATHS`, E-042), EmDash proofs, Golden Journey, survey legs, API contract and pins by their filters (`API_PATHS`, `PINS_PATHS`). The security proofs of `REQUIRED_PROOFS` (E-019) are added whenever a path reaches what they guard: Integration / `policy` for `src/leonaid/**`, `migrations/**`, `alembic.ini`, `tools/policy/**`, `tools/sessions/**` and its inputs (`tests/fixtures/golden/**`, `tools/twenty/**`, `tools/seed/**`, `infra/compose/**`, `infra/proxy/**`, `tools/typst/render_golden.sh`); Integration / `privacy` and `schema` for their server rules. The recovery proofs (`backup-recovery`) run only when one of their operator inputs changed (`RECOVERY_OWNERS`, below). Shards are bin-packed into at most `MAX_BINS` parallel legs per kind (`pack()`, `INTEGRATION_SECONDS`, `E2E_SECONDS`). While a pull request carries `full-ci`, the gate of any run below the full tier fails (`gate.py` `full_ci_pending`). |
| `pull_request` with the `full-ci` label | The complete suite before the merge, every E2E leaf and survey shard included, plus the recovery proofs of the changed paths. Use it for large rewrites where the path mapping is not trusted. A label change starts no run: set the label, then push a new commit (`git commit --allow-empty -m 'ci: full-ci'`), or set it while the pull request is still a draft. A reopen is not enough: it keeps the same commit, whose old green gate counts until the complete run reports. The gate of any run that is not the complete one fails while the label is set (`tools/ci/gate.py` reads the labels live). |
| `push` to `main` | Build (it reuses every image whose input key an earlier main build pushed, builds only images whose inputs changed, and writes the shared layer cache), then at once the edge channel (job `edge`, after the runtime checks of the images, 2 to 3 minutes after the push; it does not wait for the checks, see [Build once](#build-once-test-and-release-the-same-images)); in parallel the stack-free checks: Lint and types, Unit, Security, Vulnerability gate (`select-suites.yml` `post-merge: true`, tier `post-merge`, about 3 to 5 minutes; the Vulnerability gate also writes the scan record that `edge-scan` attaches to the edge pre-release). No stack suite: the pull request ran them against the `main` it was opened on. The checks catch type and unit conflicts between two pull requests that were each green against an older `main`, right after the merge (the Vulnerability gate blocks only targets the merge touched; new advisories elsewhere go into the `security-remediation` issue); what such pull requests break only in a stack suite, the nightly run finds (the ruleset does not require up-to-date branches). `nightly-watchdog.yml` opens an issue when the newest run on `main` is red. Runs on `main` are never cancelled. `pins.yml` and `docs.yml` run completely on every push to `main`. |
| other `pull_request` events | None. Only `opened`, `reopened`, `synchronize` and `ready_for_review` start CI; a title, body, base or label change leaves the last gate as it is. A pull request into another branch runs like one into `main`, but its gates fail (stacked: a retarget to `main` starts no run, so push or close and reopen after it). |
| draft `pull_request` | No suite. The gates (and `Bilingual site artifact`) **fail** with "draft: no CI ran", so a stale result can never pass between `ready_for_review` and the new run's gate. `ready_for_review` starts the normal run; Agents open PRs as drafts and mark them ready when done. Expect red checks (and GitHub's failure notifications) on every draft push; `gh pr checks` reports a draft as failed; |
| nightly `schedule` (`7 3 * * *`), `workflow_dispatch` | Everything: every E2E leaf, the nightly survey shards and every recovery proof. |

Expected pull-request wall time (run creation to the last required check,
free runner pool, fixture cache hit): checks only (docs, unit tests) about
5 minutes as before; module-local changes (one or two E2E legs) about 7
minutes; shared or unmapped paths (6 Integration, up to 8 E2E, 3 EmDash, 2
Golden, 4 survey legs) about 10 minutes, set by Golden installation and the
EmDash order proof. A recovery proof adds its own time (pilot install about
27 minutes) only when an operator input changed. A fixture cache miss (new
migration or seed) adds about 5 to 7 minutes before the stack legs start.
Before E-072 the same work ran after the merge: post-merge wall p50 10.4
minutes (E-069), 35 to 45 minutes with the recovery proofs.

`nightly-watchdog.yml` runs after every completed scheduled and push run
(`workflow_run`) and daily. It opens one issue per watched entry when
its latest run on `main` is red (or a schedule is overdue), and closes it on
green. The push entry (`ci.yml:push`) ignores
cancelled runs and has no age limit
(`tools/ci/post_merge.py latest`). The nightly run keeps
its own entry (30 hours, matched by run name: `LeonAid CI nightly (every
E2E leaf)`). The contract
requires a push entry for every post-merge workflow and a scheduled
entry for every scheduled workflow. The nightly run on `main` is never
cancelled.

**Recovery proofs** (`ci.yml` `backup-recovery`, one `./leonaid` command
each; the long ones run their `RECOVERY_PARTS` on a runner each, for example
`./leonaid test-pilot-release rollback`): every command nightly and on dispatch; on a pull
request (and with `full-ci`) a command runs when an operator input it
exercises changed (`RECOVERY_OWNERS`, E-069, E-072). Runbooks (`*.md`) in
these directories start none; only the decision register does, because the
proofs read it. The proofs use the images the Build job pushed, like every
other test job:

| Command | Operator inputs |
|---|---|
| `test-backup` | `tools/backup/**`, `infra/backup/**` |
| `test-pilot-release` (runs `test-upgrade` and checks its evidence) | `tools/upgrade/**`, `infra/upgrade/**`, `infra/locks/images.env`, `infra/locks/external-systems.lock` (the old external images it upgrades from and the pinned ones it upgrades to), `tools/backup/**`, `tools/pilot_release/**` |
| `test-pilot-backup` | `tools/pilot_backup/**`, `tools/backup/**` |
| `test-pilot-deployment` | `infra/compose/compose.yml` (the base of the production overlay), `infra/twenty/start.sh`, `infra/pilot/**`, `infra/upgrade/**`, `tools/backup/**`, `infra/backup/**`, `tools/pilot_release/**`, `tools/pilot_deployment/**`, `tools/pilot_decisions/**`, `specs/leonaid-pilot/DECISIONS.md`; operator functions of `leonaid` |
| `test-pilot-install` | the same, plus `tools/pilot_install/**`, `tools/pilot_alerting/**`, `infra/observability/pilot/**`, `tools/proxy/caddyfiles.py` |
| `test-pilot-import` | `tools/pilot_import/**` |
| `test-mail-relay` | `tools/mail_relay/**` |

**What the install proof does once** (2027-01-02). Each part of
`test-pilot-install` starts with its own installation, so whatever runs there
runs five times. The rule: a result nobody in the part uses is not produced.

- `install` alone proves the installed state, the mail path, the first System
  Admin and the teardown. The other parts create the accounts they sign in
  with and go on; on a CI runner they leave their stack behind
  (`LEONAID_DISCARDED_HOST`), because the runner is deleted.
- `install` alone runs Twenty's first start with its 180 migrations. The other
  parts and `test-pilot-deployment` start on a blank database this Twenty
  release already migrated
  (`tools/pilot_install/blank_twenty_database.sh`, cached by Twenty image and start
  command). Without the cached file a job builds it first.
- The images load before the proof (bootstrap profile `pilot`), not one by one
  inside it.

**The deployment proof** (2027-01-02) runs in two parts. `deploy` proves the
contract, the doctor, the manifest-bound deploy with its refusals, and the
upgrades that leave unchanged containers running. `recovery` proves the full
upgrade path while the offsite target refuses it, the nightly backup that
catches the copy up, and the restore.

**What the release proof does once** (2027-01-02). The three parts of
`test-pilot-release` also install the previous release each. On a clone
`failure` proves a release that goes wrong: the core migration fails, the
repeated upgrade leaves wrong data and is detected, and the backup brings the
source version back. `rollback` proves only what follows from the backup: the
restored installation repeats the golden journey with the same business result.
It no longer upgrades a clone it then deletes. The source starts on a blank
database of its own Twenty release, and the three browsers of a journey run at
the same time.

The `leonaid` CLI is shared infrastructure; it adds the two pilot proofs only
when the diff touches an operator function or command arm (`pilot_*`,
`pilot-*`, `upgrade_release`/`upgrade`, `crm_admin`/`crm-admin`, `backup`,
`restore`; `select_suites.changed_cli_units` maps the `git diff -U0` hunks to
the enclosing shell function, brace or subshell body, or top-level `case`
arm). Shared helpers that operator functions call (`require_docker`,
`run_python`, ...) do not select the pilot proofs; the stack suites and the
nightly run cover them. A diff the selector cannot read (for example
`--paths-file`) counts as an operator change. Not
inputs: application code, Dockerfiles, migrations and the test harness. Every
proof uses the images of HEAD and none upgrades the application from an
older release, so the stack suites of the same pull request prove those;
the nightly run repeats every proof. The Contract job (pilot plan,
decisions, readiness) runs when its inputs changed. A red nightly run opens
the watchdog issue; fixing it has priority.

The **smoke leg** (`tools/ci/e2e.sh smoke`, always alone in its leg, pull
requests with shared or unmapped paths) runs three existing tests on the prepared fixture: the real login flow
(`sessions.spec.mjs` "login, normal work, fresh login, admin action and
logout"), one list view (`modules-tasks.spec.mjs` "admin: S1 compact rows,
status undo and concurrent conflict") and one public order
(`public-orders.spec.mjs` "a new company and a private person order in the
guided form", with its Core/Twenty verification). Each leaf filters its own specs with `--grep` when
`LEONAID_E2E_SMOKE=1`.

**Selection by area.** A changed `src/leonaid` module runs the suites of its
area and of every area whose modules import it, directly or transitively
(`importers_of` parses the imports with `ast`). The area is the module name:
`application/invoices.py`, `adapters/postgres/invoices.py` and
`entrypoints/fastapi/routes/invoices.py` all belong to `invoices`.

- `E2E_OWNERS` names the E2E leaves of an area, `AREA_SUITES` its other
  suites (Integration shards, Golden journey, EmDash, surveys).
- Dependency injection hides adapters and entry points from the import graph.
  `MODULE_OWNERS` and `PREFIX_SUITES` map them by module prefix, for example
  `adapters/mail`.
- The tables are measured (2027-01-02): every suite ran with a record of the
  backend functions it executes beyond the start of the API. The selected
  suites of each measured file execute every function of it that any suite
  executes.
- A module without an entry, the wiring (`bootstrap/`), configuration,
  security and the platform run every non-E2E suite and every leaf. A new
  area therefore starts fully tested and becomes cheaper once someone adds
  its entry. `select_suites_test.py` enumerates every module and route.

Two shared kinds of files select by the changed part instead of the path:

- `HUBS` (`schemas.py`, `routes/common.py`): the definitions the diff
  touches, everything in the file that uses them, and the route modules that
  import those. Any other top-level statement counts as a change of
  everything.
- The `leonaid` CLI: the functions and command arms the diff touches. Only
  those the stack suites can reach (`CLI_STACK_ARMS`, followed through the
  functions they call) start stack suites; operator commands, checks and the
  help text do not. Operator commands add their recovery proofs (above).

A stack (for example `md/stage2a` → `md/stage2b` → …) runs the selection of
its own diff on every pull request; the pull request into `main` runs the
selection of the combined diff. The gate stays fail-closed: a missing output
counts as selected.

`tools/ci/select_suites.py` decides the selection; the reusable
`.github/workflows/select-suites.yml` runs it once per workflow and exposes the
result as job outputs (plus `tier`: `pr`, `full`, `post-merge`
or `complete`). Matrices read their legs from it, so
`INTEGRATION_SHARDS`, `E2E_SHARDS` and `EMDASH_GROUPS` in that file are the
single source of shard names. A new shard goes there, into
`INTEGRATION_SECONDS` / `E2E_SECONDS` (its measured test-step seconds) and into
`tools/ci/integration.sh` / `e2e.sh`; `select_suites_test.py` fails otherwise.
The selected shards are bin-packed into matrix legs; see "Job layout and runner
budget" below.

Selection rules (first match wins, see `RULES`; they decide what a change
selects, the tier decides when it runs):

- **Every non-E2E suite, the smoke leg and the mapped E2E leaves** for
  shared infrastructure: `.github/**`, `tools/ci/**`,
  `tools/testing/**`, `tools/seed|twenty|typst|surveys/**`, `infra/compose|locks|proxy/**`,
  `migrations/**`, `src/leonaid/platform|bootstrap/**`,
  `package.json`, `bun.lock`, `uv.lock`, `pyproject.toml`,
  `tests/fixtures/golden/**`, shared E2E configuration.
- **The same** for any path no rule maps. Unknown means unsafe; map a path
  deliberately to make it cheaper.
- **The suites of its area** for the rest of `src/leonaid/**`, and for the
  changed part of `schemas.py` and the `leonaid` CLI ("Selection by area"
  above).
- **The browser suites that reach the page** for `packages/features/**`;
  `apps/web/**` and `packages/ui/src/**` run the Leitsystem leaf, smoke, Golden
  journey, surveys and the document proofs. Component tests (`*.test.ts(x)`)
  run in Lint and types and start no stack.
- **Only the API contract** for the generated API client: Lint and types fails
  when it differs from the Python source, and that source selects the area.
- **Only their recovery proofs** for release, pilot and deployment tools
  (`tools/release|deploy|pilot_install|pilot_deployment/**`, `infra/pilot/**`,
  `deploy/**`).
- **No stack suite** for `*.md`, `*.mdx`, `apps/docs/**`, `specs/**` (except the
  OpenAPI approvals, EmDash route inventory and pilot plan files), `tests/unit/**`.
- **No stack suite** for the scripts and checkers of always-running jobs:
  `tools/ci/*_test.py`, `gate.py`, `workflow_contract.py`, `lint-types.sh`,
  `security.sh`, `build.sh`, the static gates
  (`conflict_markers.py`, `legacy_ui.py`, `no_test_doubles.py`, ...) and
  `reviewed_network_faults.json`; and for workflows that run no `ci.yml` suite
  (`docs.yml`, `docs-watchdog.yml`, `nightly-watchdog.yml`, `pin-drift.yml`,
  `release.yml`).
  `pins.yml` selects only its own workflow. Gate data such as
  `infra/security/vulnerability-allowlist.json` selects only the pins
  workflow; Security judges it on every run anyway.
- **Only its suites** for a CI entry point: `tools/ci/e2e.sh` all E2E leaves,
  `integration.sh` all Integration shards plus Contract, `contract.sh`
  Contract, `emdash.sh` the EmDash proofs. Everything else in `.github/**` and
  `tools/ci/**` (`ci.yml`, the actions, `run-job.sh`, `free-runner-disk.sh`,
  `sanitize_artifacts.py`, `select_suites.py`, ...) is shared infrastructure.
- **Only the owning suite** for module and proof directories: the tasks module
  selects `E2E / tasks`; `tools/delivery/**` selects `Integration / delivery`;
  `apps/campaign-site/**`, `tools/emdash_spike/**` select the EmDash proofs;
  the survey module, package, demo app and `surveys-*` E2E specs select Surveys; `tools/<feature>/**` and
  `tests/e2e/<feature>.spec.mjs` select their E2E leaf. Helpers imported by
  other suites also select those (`tools/identity` and `tools/public_orders`
  start the EmDash proofs).
- API contract and dependency pins keep their former workflow path filters
  (`API_PATHS`, `PINS_PATHS`), now evaluated by the selector so the check
  always reports. Documentation and campaign-site changes no longer start the
  API stack.

Each gated workflow ends in one aggregate job: `CI gate`, `Survey gate`,
`Dependency pins gate`; `ci.yml` also ends in `API contract gate`. `tools/ci/gate.py` reads
`toJSON(needs)` and fails unless the selector succeeded, every selected job
succeeded, every unselected job was skipped (not failed or cancelled) and every
other job succeeded. A skipped job therefore never hides an upstream failure.
On a pull request the always-on jobs (lint, unit, build, security,
vulnerability gate; docs and the API contract by their filters) carry the
gate, so a gate never passes on an empty run; `Survey gate` mirrors the CI
gate.
These gates plus `Bilingual site artifact` (Documentation) are the required checks.
`.github/workflows/pin-drift.yml` dispatches exactly these workflows on its
re-pin branch, because its `GITHUB_TOKEN` PR starts none by itself; its daily
run starts any of them that still has no run on the branch's head. The
workflow contract fails when the two lists differ (`infra/locks/README.md`).
The former summary jobs (`Integration`, `E2E / <group>`, `EmDash proofs`,
`Surveys / <group>`) are gone: they repeated what the gate checks and each
took a runner slot per run. `workflow_contract.py` rejects them. `Golden
journey` stays, because it compares the two installations' results.

Dry-run the selector on any diff:

```sh
git diff --name-only --no-renames origin/main... > /tmp/paths
python3 tools/ci/select_suites.py --event pull_request --paths-file /tmp/paths --explain
# with the leonaid CLI hunks (operator functions select the pilot proofs):
python3 tools/ci/select_suites.py --event pull_request --base origin/main --head HEAD --explain
```

### Infrastructure retries

Only infrastructure steps are retried; a test step never is.

- `tools/ci/retry-infra.sh` retries `./leonaid bootstrap`,
  `tools/ci/bootstrap-prefetch.sh`, `docker pull` and the `gh workflow run` of
  `pin-drift.yml` (3 attempts, 15 s/30 s backoff). It refuses every other command, so a test cannot be wrapped by
  mistake.
- `.github/actions/build-cache`: a failed Docker bake (push or registry cache
  import; registry errors) is retried once after 30 s.
- `.github/actions/test-fixture`: a failed fixture cache restore is retried once.
  `test-fixture.yml` verifies its cache upload and retries a missing upload once.

Every retry writes an `Infrastructure retry` warning annotation.
`workflow_contract.py` rejects `continue-on-error` in workflows, any other use of
"retry", and any first-attempt `continue-on-error` in the two actions without a
follow-up retry.

### Nightly run

`ci.yml` runs completely every night at 03:07 UTC, survey recovery shards
and backup proofs included. A push to `main` runs Build and the stack-free
checks only (E-072). A red
run opens the watchdog issue; reruns are visible in the Actions run history.

### Nightly watchdog

A red scheduled or push run on `main` has no pull request that shows it.
`nightly-watchdog.yml` runs after every scheduled and post-merge run of
`ci.yml`, `pins.yml` and `pin-drift.yml`
on `main`, and once a day on its own schedule. For each entry it reads the
latest completed run on `main` (post-merge: the latest that was not
cancelled):

- not green: it opens the issue
  `[nightly-watchdog] <workflow> scheduled run needs attention` (post-merge:
  `[nightly-watchdog] <workflow> (post-merge) post-merge run needs
  attention`) with the run link and the failed jobs, or adds one comment per
  new failed run;
- a schedule older than its limit (30 hours for the nightly `ci.yml`
  run and `pin-drift.yml`, 8 days for the weekly `pins.yml`): the same
  issue reports a stopped schedule;
- green and current: it closes the issue.

It uses only `GITHUB_TOKEN` with `actions: read` and `issues: write`.
`tools/ci/workflow_contract.py` fails when a scheduled workflow or a
post-merge workflow is not watched.
`docs.yml` keeps its own `docs-watchdog.yml`. `docs.yml` publishes the
documentation from every run on `main`: each merge, the nightly run and a
dispatch. A newer merge cancels an older run; the watchdog ignores that.

### Required checks

The workflow side is above; the repository ruleset 26444840 (required gates)
is applied by a maintainer. There is no merge queue (personal-account
repository); merges use merge commits. Each pull request tests its merge with
the `main` of its last push; the nightly run on `main` tests the merged result
(E-072).

Build reuse on `main` works per image ([image keys](#image-keys)): the Build
job of a push builds only the images whose input key no earlier `main` build
pushed, that is, the images the merge changed; all others keep their digest.
A pull request's own images are `branch-inputs-<hash>` and are never reused
by `main` ([trust](#trust-only-main-builds)). So `main` builds the images a
merge changed once more, from the layer cache (before per-image keys,
measured 2026-12-18: run 50256781194 built all seven for 348 s; the seven runs
that reused the tree images took 65 to 99 s). Nothing in the images stamps
the commit: the bake file's `REVISION` is only an OCI label of images
actually built, and `build_images.py` replaces an existing input tag only
when its image carries no attestation of `main`'s Build job
([trust](#trust-only-main-builds)).

## Job layout and runner budget

The account runs at most 20 jobs at once. With several pull requests open,
runner slots, not test speed, decided the wall time: before this layout a
complete `ci.yml` run had 56 jobs (177 runner minutes, up to 27 minutes queue
per job), and each job spent about two minutes on checkout, build-layer import,
bootstrap, fixture restore and image pulls before its first test. Most of the
58 matrix legs ran two to four minutes of tests.

`ci.yml` therefore runs few, fat jobs:

| Job | Legs (complete run) | Content |
|---|---|---|
| `select`, `fixture` | 1 + 1 | Suite selection; synthetic fixture (a cache hit takes seconds) |
| Lint and types | 1 | `tools/ci/lint-types.sh`: Python, proxy and frontend lanes in parallel |
| Unit | 1 | `tools/ci/unit.sh`: every unit test once; the disclosure solver proof in six `pytest_shard` shards beside the rest |
| Build | 1 | Builds and pushes every missing image as `inputs-<hash>` (the test jobs and the release use exactly these; an image whose inputs did not change is reused); starts beside `select`, because every test job waits for it; the only job that writes the layer cache |
| Image runtime | 1 | Runtime checks of the pushed public and proxy images (`tools/ci/build.sh`), beside the test jobs; the CI gate, `attest` and `edge` require it |
| Security | 1 | Policy lane (self-tests, pilot, release, pins, migrations, secret scan) beside the security stack test |
| Vulnerability gate | 1 | Own images as the Build job pushed them, scanned with the checkout, both lockfiles and every pinned third-party image; four Trivy lanes on one read-only advisory snapshot; blocks only targets the change touches ([Vulnerability gate](#vulnerability-gate)) |
| `Integration / <shards>` | 6 | All Integration shards and Contract (E-043) |
| `E2E / <leaves>` | 8 | All E2E leaves (E-037, E-043) |
| `EmDash proof / <groups>` | 3 | `krapfentaxi-orders`; `krapfentaxi-deadlines` + `static`; `campaign-edge` |
| Golden installation | 1 or 2 | Prepared installation; the fresh one (`repeat`) only for its inputs (`GOLDEN_REPEAT_PATHS`), with `full-ci` and nightly |
| Golden journey, CI gate | 1 + 1 | Result comparison; the required check |

That is 23 jobs instead of 56, 16 of them with a runner-heavy suite, in a
complete run. A fast-tier pull request runs 10 of them (select, fixture, lint,
unit, build, image runtime, security, vulnerability gate, Golden journey check, gate) plus
at most two Integration legs.
`select_suites.py` packs the selected shards with longest-processing-time-first
into at most `MAX_BINS` legs per kind, using the measured seconds in
`INTEGRATION_SECONDS` / `E2E_SECONDS`, and opens a further leg only per
`TARGET_SECONDS` (190 s) of tests. A pull request that touches two small leaves
gets one E2E leg. Legs have stable names (`Integration 1/4`, `E2E 2/4`,
`EmDash proof 1/2`) so run histories stay comparable; the shard list is
in the job summary. The leg id names the artifact (`ci-integration-1`, ...).
The select job warns (`CI leg near timeout`) when a leg's estimate (shard
seconds, `LEG_SETUP_SECONDS` per leg and `SHARD_SETUP_SECONDS` per
Integration shard or EmDash group) passes 75 % of its `timeout-minutes`
(`JOB_TIMEOUT_MINUTES`, kept equal to `ci.yml` by `workflow_contract.py`);
`select_suites_test.py` keeps the complete run below 60 %.

Inside a leg every shard keeps its own isolation:

- `tools/ci/integration.sh a b c` runs each shard as before, each on its own
  fresh stack, and continues after a failure; the leg fails at the end and
  names every failed shard.
- `tools/ci/e2e.sh a b c` runs all leaves of one fixture kind (`golden`,
  `core`) in one `shared_stack.py --keep-going` call: the stack is built once,
  and the stopped fixture volumes are restored before every leaf, exactly as
  between the leaves of one shard before. A failed leaf does not stop the
  others; the exit code stays the first failure's.
- `tools/ci/emdash.sh a b` runs each group's cases once, without retries.
- After every shard, passed or failed (`tools/ci/run-shards.sh` for
  Integration and EmDash, `step()` in `e2e.sh`), `tools/ci/leak-check.sh`
  (CI runners only) compares the Compose projects before and after it. A shard that leaves
  containers, networks or volumes behind fails, and only its leaked projects
  are removed, so the next shard does not fail in its place.
- Every leg sets `LEONAID_CI_STEP_SECONDS` (5 minutes below its
  `timeout-minutes`). `tools/ci/capture-command.sh` runs the suite in its own
  process group and stops the whole group at that limit (SIGTERM, SIGKILL 30 s
  later), abandons output streams a stray descendant still holds, and exits
  124. `run-job.sh` then adds the last lines of every running container
  (`timeout-container-logs.txt`), sanitizes and uploads. A job killed by
  GitHub's own timeout would lose all of that.

Survey shards run in `ci.yml` (job `surveys`) in legs packed by
`select_suites.SURVEY_SECONDS` (at most `MAX_BINS["surveys"]`, E-069), one
`./leonaid test-surveys SHARD...` per leg, the same command as locally
(decision E-027). The checks of every survey-stack shard in a leg share one
stack without Twenty (no CRM key, decision E-031); the reset between them
restores and verifies every volume it uses. `journey` and the nightly
recovery shards (`recovery`, `exports-recovery`, `restic`, `pilot`, each in a
leg of its own, schedule and dispatch only) bring their own stacks. Every
shard runs after a failure; the exit status names the failed ones.

Checks-only pull requests (formerly the fast tier, E-018) measured on PR #140 (wall time from the runs' creation to the last
of the five required checks; queue at most 3 s per job):

| Run | Commit | Wall | Longest job |
|---|---|---|---|
| 42501232631 | e8312808 | 4.3 min | Security 220 s |
| 42502162600 | d5cb5a64 | 3.8 min | Unit 205 s |
| 42503744647 | 3c8bbe74 | 4.0 min | Security 221 s; Integration / policy leg 209 s |
| 42504505501 | 8010fd37 | 5.2 min | policy leg 266 s: 40 s of Twenty pulls after the import (prefetched since ae6810ed); ci.yml run created 30 s late |
| 42505220181 | ae6810ed | 4.3 min | Vulnerability gate 238 s, policy leg 226 s |

p50 4.3 min over these five runs (4.0 min over the first three). Baseline PR #132 (run 42468977036): 19.2 min. Job times on
42503744647: Lint and types 194 s, Unit 182 s, Build 95 s, Vulnerability
gate 176 s, Security 221 s, API contract job 3.3 min, pins 3.6 min, docs
1.5 min. What it took: the tier split, `cleanup: false` on the Buildx builder
(its removal cost 30-110 s in every image job's post step), lint lanes,
balanced solver shards (`tests/unit/test_survey_disclosure_solver.weights.json`;
the slowest of six modulo shards took 182 s), the vulnerability gate as its
own job with parallel Trivy lanes (5.4 min inside Security before), the
Twenty prefetch in the API contract job. The budget holds only while the
runner pool is free: a pull request with a shared change takes up to about
22 runners for 10 minutes (E-072), and pull requests pushed meanwhile queue.

Measured on PR #103 (run 42368175283, complete selection, busy runner pool):
19 jobs, 132 runner minutes, 112 queue minutes, longest job 12.8 min, legs of
7.6–11.6 min; Security 6.5 min (was 10.6). Before: 56 jobs, 177–214 runner
minutes, 385–461 queue minutes.

The heaviest EmDash half, `krapfentaxi-orders` (about 7 minutes of tests),
sets the wall time of a complete run. The seconds tables in
`select_suites.py` are measured test-step seconds; the pull request that
changes a shard updates its entry from the job log
(`ci-integration: bin: <shard> passed (<n>s)`, `shared-stack:` leaf lines,
`ci-emdash: OK: <case> (<n>s)`).

Cache write discipline: the registry layer cache is written only by the
Build job of runs on `main` (post-merge, nightly, dispatch); every other
build reads it. A push to `main` that reuses the pull request's images builds
nothing and so exports no cache; the nightly run therefore re-exports it
(`bake.sh` with `CACHE_REFRESH=true`: a cache-only bake from the current
cache, nothing pushed), so pull request builds do not drift onto an old
cache. The synthetic fixture is still saved by the run that misses
it (its key covers its inputs, so a pull request with a new migration needs
its own). Measured on run 42401453286: `./leonaid bootstrap` takes 20 s and
the build-layer import 24–67 s per leg; caching the installed `.venv` and
`node_modules` (830 MB together) would restore no faster than bootstrap
installs them, so there is no dependency cache.

**What a test job loads** (2027-01-02). Before its first test a job unpacks up
to 6 GB of images; the runner's disk (about 220 MB/s) and four cores set the
pace, not the download. Three rules keep that short:

- The leg's profile (`tools/ci/bootstrap-prefetch.sh`; chosen in
  `select_suites.py`, field `bootstrap`) names only what its suites start:
  survey legs no Twenty (E-031; the one with `journey` loads it last, in the
  background), EmDash legs no Playwright, Integration legs
  Playwright only for `documents`; the install proof the whole production
  stack. The images the Build job pushed load at the
  same time as the toolchains, not after them.
- Playwright (1 GB) loads last and nobody waits for it at the start: the stack
  starts meanwhile, and `shared_stack.py` waits for it before the first test.
- `tools/ci/fast-docker-disk.sh` puts Docker's directory on its own file
  system without a journal, so unpacking does not wait for the disk.
  Measured in 16 runs, per CPU model: the stack can start after 42 to 44 s
  instead of 50 to 58 s (Intel), 57 to 65 s instead of 73 to 86 s (AMD).
  Before all three: 69 to 101 s.

**Work done once instead of per test** (2027-01-02):

- `tools/testing/run_python_contracts.py` imports the application once and
  forks per contract script (48 in `schema`). Each child starts from the same
  untouched modules; an application that starts threads at import is refused.
- The Core image carries its own compiled bytecode, tied to the source by
  hash: 0.5 s less CPU per start of an API, worker or operator command, also
  in production.
- `release-image-identity` checks the image the Build job pushed, the one a
  release promotes, instead of building another.

Measured and decided against (2026-11-07, run 42405365220): leg setup is
bound by CPU and I/O contention on the 4-vCPU runner, not by downloads
(bootstrap 74 s in a leg, 20 s alone; the Twenty/Playwright prefetch of
53–74 s already runs beside it).

| Idea | Numbers | Decision |
|---|---|---|
| uv/bun dependency cache | `.venv` + `node_modules` 830 MB, bootstrap 20 s alone | skipped: no faster to restore |
| Third-party image tarball cache | images 1.7 GB (Playwright 1.0 GB), pull hidden behind bootstrap | skipped: no gain, 1.7 GB of the 10 GB cache budget |
| GHCR CI images by content hash | pulling 8 images took ~47 s, as long as the layer import; Build −30 s, Security −25 s, wall time unchanged (PR #150) | built in #143, removed again (E-030); superseded by build once, promote by digest (below), where the reason is the release identity, not speed |
| Split EmDash `krapfentaxi-orders` per browser | 3 legs ≈ 20 runner-min instead of 11, +2 jobs; wall −1 min (E2E legs are as long) | not done: every E2E leaf runs only nightly now |
| Concurrent light shards per leg | see the peaks below | not now: CPU-bound (4 vCPU, timing-sensitive browser proofs), gain ≤ ~1 min setup per merged leg |

Peaks per leg on a GitHub-hosted runner (4 vCPU, 15.6 GB; measured with the former disk sampler,
run 42414052641, complete selection):

| Leg | Memory in use, peak | Disk growth, peak |
|---|---|---|
| Integration 1–4 | 3.5–3.8 GB | 2.5–4.7 GB |
| E2E 1–4 | 3.7–4.1 GB | 2.3–2.4 GB |
| EmDash 1–2 | 2.8–3.9 GB | 3.2 GB |

Memory and disk would allow two or three stacks per leg; the 40 GB free-disk
skip threshold is about eight times the largest growth. CPU is the limit and
is not measured. If concurrency is revisited: Integration shards only, two at
a time, first on the nightly run with a load-average sampler.

The layer cache is written only by runs on `main` (schedule or dispatch
there); bot dispatches on `pins/repin-images` only read it.

## Integration and survey shards

Normal PR/main-push CI runs separate Integration shards for the one cold start
(Compose, with the Core API smoke on it), seed idempotency/mutation/reset, schema,
outbox, storage, documents, Typst, Twenty installation, CRM gateway, CRM import and
policy (on the prepared fixture). Pilot import includes a
real backup/restore and runs nightly instead (`./leonaid test-pilot-import`).

Survey checks without a stack run under their own names: the `survey-core`,
`survey-validation-candidate` and `survey-dependencies` lanes of
`tools/ci/unit.sh`, and the restore receipts in `tools/ci/security.sh`.
The stack checks run in the shards of `./leonaid test-surveys` (`./leonaid
help` lists them): nine on pull requests that select them and with `full-ci`, four more
(recovery, exports-recovery, restic, pilot) nightly and on dispatch, beside
the backup proofs (job `backup-recovery`: test-backup, test-pilot-release,
test-pilot-backup, test-pilot-deployment, test-pilot-install,
test-pilot-import, test-mail-relay; all nightly, on a
pull request the ones whose operator inputs changed).

The CI gate requires every selected survey shard. `Survey gate` is still a
required check of the ruleset; ci.yml's job `survey-gate` mirrors the CI
gate.

Normal domain/unit tests, seed reset, migration checks and individual
retry/restart assertions within feature tests stay in PR CI. They are not
full backup/restore rehearsals. Explicit local commands still run the full
requested selection, independent of the CI schedule.

```sh
./leonaid test-surveys lifecycle
./leonaid test-surveys recovery
```

## EmDash proofs

The optional campaign site (Compose profile `emdash`) has its own proof cases
(`./leonaid test-emdash-spike --case <name>`). Two regressions were only visible
in them: an EmDash editor load race (PR #37) and a Caddy body-drain regression
(PR #38). PR and main CI therefore run `tools/ci/emdash.sh` in the
`EmDash proof / <groups>` matrix, gated by `CI gate`. Three legs
(`EMDASH_BINS`): `krapfentaxi-orders` alone, `krapfentaxi-deadlines` with `static`,
`campaign-edge` alone.

| Group | Cases |
|---|---|
| `krapfentaxi-orders` | `krapfentaxi-orders-commerce`, the commerce half of `krapfentaxi-orders`: the whole `krapfentaxi-migration` case first (Krapfentaxi import with original media, three-browser editor and renderer proof, published redirects), then Chromium/Firefox/WebKit commerce phases, four Chromium order journeys (every scenario once, two per mode) with Core/Twenty verification, valid order ingress. `krapfentaxi-migration` therefore does not run on its own. |
| `krapfentaxi-deadlines` | `krapfentaxi-orders-deadlines`, the deadline half on its own stack: import, WebKit editor publication (the state the order proofs read), native and script order deadlines and the partial CRM write in Chromium, Caddy body deadlines (slow bodies on one route, size limits on all three). |
| `campaign-edge` | `campaign-hosts`: a campaign on its own host through the real edge, with and then (same stack, apps recreated) without a general public host; `redirect-aliases`: Chromium/Firefox/WebKit redirect alias editor (create, disable/enable, collision, move, remove) under the strict CSP |
| `static` | stack-free `dependencies`, `krapfentaxi-source`, `authorization-inventory`, `release-manifest-compatibility`, `release-legacy-boundary`, `release-image-identity`, `closed-runtime`; plus `proxy-routing` (Caddy, public and CMS only, no database) |

The jobs need no prepared fixture: every case builds its own isolated stack and
seeds synthetic data. The nightly run always runs them; a pull request
starts them for EmDash inputs and for every shared
Core, proxy or public change (see "Tiers" above); there is no workflow path
filter. Each case runs exactly once. Neither the script nor the
workflow retries a failed case, so an intermittent failure stays red and must
be fixed at its cause. `tools/ci/workflow_contract.py` rejects a missing group,
a path filter, `continue-on-error` or a retry in the job.

Observed GitHub runtimes (post-merge run 42508593075, before the
`campaign-edge` regrouping): `krapfentaxi-orders` 719 s, the former
`krapfentaxi-migration` group 687 s (its own `krapfentaxi-migration` case
204 s of it), `static` 105 s.
Both halves start Twenty beside the import (`compose up --detach`) and wait
for it only before the order phases. Locally `--case krapfentaxi-orders`
still runs both halves on one stack.

The jobs use the Build job's images, `campaign-site` included. On failure the harness stores `compose ps` and the
overlay-complete Compose log of each failed project under
`runtime-<project>/`, sanitized against `.env.local` and the run's own order
and CRM keys. Of a proof directory only text files are copied: `*.env` files
hold live session tokens, and screenshots, PDFs and other binaries are listed
by name in `proof-omitted.txt` instead, because the sanitizer would reject them
and discard the whole capture.

The remaining cases stay local-only. They duplicate the two Krapfentaxi stacks
in large parts, need further runner time each, or prove nightly recovery flows.

## One environment per compatible group

`tools/testing/shared_stack.py` builds the Compose images once per group, using
Docker's available layer cache. It starts the real services, migrates Core,
provisions Twenty once for Golden-based groups, and renders the fixed PDF
fixtures once. It records a **job-local, stopped-volume fixture** before any
feature test seeds data. Each leaf then starts the services it needs and runs
its original seed, API assertions and browser tests in sequence.

Sharing applies to E2E identity, acquisition, actions and public; Integration
storage/documents/Typst; CRM gateway/import; and compatible survey infrastructure
and lifecycle-concurrency checks within one aggregate pass. Documents run only
in Integration, including their browser coverage. The real OpenAPI contract
runs in the Integration unit `api-contract` (`tools/openapi/test.sh` on the fixture); the OpenAPI breaking check runs in Lint; both feed the required `API contract gate` job of `ci.yml`. Direct shell-script invocations keep their original owned setup and teardown.
In CI, single-check survey selections do not pay for a snapshot. Local CLI
commands use the persistent fixture described below.

### Why seeding alone is insufficient

Golden seeding upserts known Core/Twenty fixtures. It does not remove all new
contacts, users, sessions, assignments, surveys or events from earlier tests.
Storage seeding only cleans its prefix and does not remove old object versions
or delete markers. Seed-core also does not empty Mailpit.

Between leaves the owner stops the group's services, restores all its initialized
volumes, then lets the next leaf seed its required data. This resets:

| State | Reset boundary |
|---|---|
| Core and Twenty PostgreSQL | Entire stopped database volumes, including schemas, sequences and extra rows |
| Valkey / Twenty queues | Initial queue/cache volume; processes restart without stale in-memory work |
| RustFS / SeaweedFS | Entire initialized object store, including versions and delete markers |
| Mailpit | Initial empty mail database |
| Twenty local files, maintenance state, survey erasure archive | Initial owned volume contents |
| API / worker caches and in-flight transactions | Stop before copying, restart after reset |
| Browser sessions, cookies and service workers | A new Playwright process/container and private proof directory per leaf |

Images and networks are retained. Containers are reused; Compose may recreate
an application container if a leaf explicitly changes its configuration (for
example the short fresh-login interval). Health checks and process startup still
cost time, but build, initial database installation and CRM provisioning no
longer repeat per feature. Twenty also skips repeated upgrade/cache-flush and
cron-registration commands after the first initialization; the fixture already
contains that schema and the registered Valkey (BullMQ) jobs. Test writers get a bounded
five-second stop window before resetting their discarded state. Locally captured fixtures remain private. CI can import the explicitly generated
synthetic-only template described below; no development/runtime snapshot is exported. This does not exercise the application's backup feature;
backup/recovery acceptance remains nightly.

### Concurrent runs and exceptional tests

Every invocation uses an unpredictable project name, a private directory/token,
its own volumes and reserved non-overlapping networks, without published ports.
All resource inventories must be empty before taking ownership. Copying refuses
running services or a changed volume inventory. An atomic per-fixture lease
excludes both another leaf and a reset while a leaf is active. Only the parent
resets and tears down its own group; a borrowed leaf never deletes the stack.
Independent jobs/worktrees can run concurrently without sharing data or resets.
The survey gate additionally retains its checkout-wide lock for shared artifacts.

Compose/Core cold-start, schema predecessor/empty database, seed/reset and
Twenty first-provisioning/drift tests retain their independent environments.
The small standalone aggregate engine and outbox worker-process tests also
retain their focused harnesses. Nightly recovery harnesses remain independent.
In CI, explicit survey repeat passes create a new fixture and project each time.
No global Docker pruning or reset is used.

Every owned suite ends its teardown with `verify_owned_project_removed`
(`tools/testing/owned_teardown.sh`; `SharedStack.remove_owned` in Python). It
lists any container (also stopped `compose run` one-offs), network or volume
that still carries the project's Compose label, removes exactly those and fails
the run, so a leak is visible but cannot exhaust Docker's address pools. It
also removes the `<project>-<service>` images Compose built, because project
names are unique per run and those images are never reused.
`tools/ci/capture-failure.sh` reads the Compose file set from the project's
containers instead of assuming `compose.yml`: a different file set made its
`compose run api` create networks the suite's `down` did not know.

Validation commands:

```sh
python3 tools/testing/shared_stack_test.py
python3 tools/testing/owned_teardown_live.py
sh tools/ci/e2e.sh acquisition
./leonaid test-surveys lifecycle
```

Every reset compares a content digest of each restored volume with the first
restore and refuses the next leaf on a difference; a survey stack never
starts Twenty. Group logs separate
initial setup, data reset and each leaf's runtime. Compare new GitHub runtimes
on the same runner class; local warm/cold-cache measurements are not CI forecasts.

PR #4 baseline: Integration 37:52; Surveys / exports 34:35. The export group's
second pass alone took 14:57. These are observed baseline times, not a promise
of the new workflow's duration. Compare wall time and total runner minutes
after running the new workflow; additional runners trade parallel capacity
for shorter feedback time.

## Local development

`./leonaid test-integration|test-e2e|test-emdash [shard...]` are the CI
entry points themselves (`tools/ci/integration.sh`, `e2e.sh`, `emdash.sh`,
decision E-027): CI calls the same commands with the shards of its bin.
Without shards every shard of `select_suites.py` runs (Integration plus
Contract). Golden Journey (`./leonaid test-golden-journey`), mail relay and
backup/upgrade acceptance have their own commands.

Compatible individual commands (for example `./leonaid test-actions`) and
aggregates automatically reuse a private fixture under `.local/test-stack`.
The first call installs it; later calls reset its data and seed the next test.
Application input changes rebuild images with Docker's layer cache. Changes to
migrations, Compose, environment, pinned images or fixture/provisioning inputs
invalidate and initialize the data fixture again. This is synthetic test data,
not an application backup/restore test. When the invocation ends, the fixture's
containers are stopped (volumes, images and the saved data stay), so an idle
checkout holds no Twenty, database or application memory.

Checkouts with the synthetic `.env.local` (`./leonaid bootstrap --synthetic-env`,
the default for a fresh agent worktree under `.claude/worktrees/`) initialize
from a host-wide cache instead of a full setup: `~/.cache/leonaid/fixtures/<key>`
(or `$LEONAID_FIXTURE_CACHE`), keyed by `tools/testing/ci_fixture.py key`, in
the CI fixture format with synthetic data and public synthetic credentials only.
The first checkout builds an entry under an exclusive lock; concurrent checkouts
wait for it instead of building it again. Each stack imports the entry into its
own volumes, so isolation is unchanged. An entry holds the volume archives and
golden PDFs (about 130 MB today). Pruning keeps at most the three most recently
used entries (`LEONAID_FIXTURE_CACHE_KEEP`) and 4096 MB
(`LEONAID_FIXTURE_CACHE_MAX_MB`); entries in use or used within the last hour
are never pruned. `./leonaid fixture-cache` shows the cache;
`./leonaid fixture-cache clear` removes every entry not in use.
Host ports and `LEONAID_COMPOSE_PROJECT` are per checkout; every other value must match.
When `.env.example` gains a setting, the test run asks for `./leonaid bootstrap`,
which rewrites the synthetic file with the new setting.
`LEONAID_FIXTURE_CACHE=off` forces a private setup. Bootstrap never replaces an
`.env.local` with generated secrets; delete it (and the checkout's dev data) first.

The existing development stack is never adopted or reset. The test fixture uses
its own project, volumes and networks without host ports. One process holds the
checkout lock for the whole invocation; another local test refuses immediately
instead of resetting running tests. Different worktrees remain independent.

```sh
./leonaid test-actions             # cache-backed targeted feature test
./leonaid test-e2e pwa             # one CI shard, exactly as its CI leg runs it
./leonaid test-env-stop            # remove only this checkout's test fixture
LEONAID_TEST_FRESH=1 ./leonaid test-actions  # isolated fresh setup and teardown
./leonaid test-recovery            # explicitly run backup/recovery acceptance
./leonaid test-surveys permissions limits # survey shards on one stack, as a CI leg
```

## Parallel test stacks

Feature leaves are independent (each starts from the restored fixture), so a
suite such as `./leonaid test-e2e` runs them on two private stacks when
MemAvailable is at least 14 GB at start (`LEONAID_PARALLEL_MIN_MEM_GB`), else
on one. `LEONAID_TEST_STACKS=N` sets the count explicitly. The additional stack
imports the prepared fixture (host cache or CI's) and is removed at the end;
without a prepared fixture the suite stays on one stack. With
`LEONAID_STACK_SLOTS_DIR` set (the host's slot directory), every additional
stack must lock a free `slot-<n>.lock` (`LEONAID_STACK_SLOTS`, default 5), so
the host-wide slot cap holds; with no free slot the suite runs fewer stacks.
With several stacks each leaf's output is printed as one block when it ends.
CI keeps one stack unless `LEONAID_TEST_STACKS` is set. A stack whose reset
fails is retired: its leaf runs on a healthy stack and the suite fails with
the problem listed. INT/TERM starts no further leaf, terminates running ones
and removes the stacks only after every worker ended.

## Local checks

`./leonaid check` keeps every gate but runs independent groups in parallel and
prints each group's buffered output with its duration: the stdlib-only checks
in one container (`tools/dx/stdlib_checks.sh`), browser-image checks, ruff,
mypy, Python contracts, the exhaustive survey disclosure solver proof in four
deterministic pytest shards (`tools/dx/pytest_shard.py`), frontend typecheck
(all packages concurrently, `tools/dx/run-parallel.mjs`) and prettier, node and
infra checks. Any failed group fails the check.

`./leonaid check-fast` is the pre-push subset (about 20–30 s): ruff, mypy, unit
tests without the solver proof, the TypeScript packages changed against
`origin/main` (`LEONAID_CHECK_BASE`) plus their dependents
(`tools/dx/fast_plan.py`), prettier on changed files and conflict markers. It
does not replace `check` before a PR. `./leonaid install-pre-push-hook`
installs it as a git pre-push hook for every worktree of the clone (never over a
foreign hook or into a `core.hooksPath` outside the repository); `git push
--no-verify` skips it once. The hook checks the working tree and warns when that
differs from what is pushed (uncommitted changes, another ref than `HEAD`).

Both commands run at most `LEONAID_CHECK_JOBS` groups at once (default: half the
CPUs, at least 2); lower it on a busy shared host. Relative imports between
workspaces (for example `apps/campaign-site` → `apps/public`) count as
dependencies for check-fast, and a new workspace with its own check that
`fast_plan.py` does not know selects every package.

## Shared image tags

Test stacks and standalone suites (`build_shared_images` in
`tools/testing/owned_teardown.sh`) reuse images across checkouts by content.
`python3 tools/testing/image_tags.py <service>` hashes the Docker platform, the
build section, the Dockerfile, `.dockerignore` and every file the Dockerfile
copies from its context (after `.dockerignore`, with file modes); the harness
hashes the build section from the project's own `docker compose config`, so
overlays with other args, targets or Dockerfiles get their own tags. A stack
whose hash exists as `leonaid-local/<service>:<hash>` and is younger than seven
days (`LEONAID_IMAGE_MAX_AGE_DAYS`; the Dockerfiles upgrade OS packages) only
tags it as `<project>-<service>` (about 0.8 s for seven images instead of 8–25 s
of `compose build`). Otherwise it builds, then records the tag under the
pre-build hash only if the inputs still hash the same (not in CI). A FROM or
`COPY --from` without digest, `ADD` of a URL, mounts other than `type=cache`,
build secrets/ssh, symlinks leaving the context or unknown `.dockerignore`
syntax make it build without sharing (the CLI exits non-zero). Teardown removes
only `<project>-*` tags; the four most recently used content tags per service
are kept (`LEONAID_IMAGE_KEEP`). CI may push the same hash as
`ghcr.io/bjoernschotte/leonaid-ci/<service>:<hash>`.

## Shared package caches

`./leonaid` toolchain containers (`bootstrap`, `check`, `test-unit`, …) share
one uv and one bun download cache per user: `~/.cache/leonaid/packages/{uv,bun}`
(0700; `LEONAID_PACKAGE_CACHE` moves it). Installs stay `--frozen`; uv installs
with `UV_LINK_MODE=clone` and bun copies with `copy_file_range`, so on a
filesystem with reflinks (ZFS block cloning, btrfs) `.venv` and `node_modules`
share blocks with the cache. On this host a fresh worktree's `bootstrap` takes
about 7 s instead of 33 s, and its `node_modules` allocates 75 MB instead of
640 MB. `bootstrap` removes the old checkout-local `.cache/uv` and `.cache/bun`.

## Stale dependency guard

`./leonaid bootstrap` stamps `.venv` and `node_modules` with a checksum of
what decides their content: the lockfile (`uv.lock`, `bun.lock`; installs are
`--frozen`, so every dependency change in `pyproject.toml` or a `package.json`
changes it, while scripts, versions and tool config do not) and the pinned
toolchain image (`UV_IMAGE`, `BUN_IMAGE`). Commands that run the Python or Bun
toolchain (`check`, `check-fast`, `test-unit`, …) stop with "… is stale … run
`./leonaid bootstrap`" when a merge, branch switch or Renovate update changed
them, instead of failing later with missing modules. An install without a
stamp (from before this guard) or a missing install only warns, in commands
and in `doctor`; a stale stamp is an error in both.
`LEONAID_SKIP_DEPENDENCY_CHECK=1` skips the guard.

## Build once, test and release the same images

The Build job makes sure every image of `tools/release/docker-bake.hcl` (the
one list of LeonAid images) exists as
`ghcr.io/<owner>/leonaid/<name>:inputs-<hash>`, with provenance and SBOM
attestations and the OCI labels (`revision` is the commit that built it; the
CalVer exists only as the promoted tag). The tag is content-addressed
(`tools/release/build_images.py`): an existing input tag whose image `main`'s
Build job attested is reused and never replaced; only missing (or unattested)
images are built, pushed by digest and then tagged. Only `main` pushes and
attests `inputs-<hash>`; edge and the release promote only attested digests
([trust](#trust-only-main-builds)).

### Image keys

The key of an image (`tools/release/image_inputs.py`) is a hash of exactly
the committed files its build reads, at the built commit: the bake file, the
image's context and Dockerfile path, the Dockerfile text (base images and OS
package minimums are pinned there), the context's `.dockerignore` and every
file the Dockerfile copies from the context after `.dockerignore`, as path,
git mode and git object id. The sources come from the Dockerfile itself (the
parser of `tools/testing/image_tags.py`), so there is no second list to keep
in step. Whatever the parser cannot account for (a `FROM` without digest,
`ADD` of a URL, a variable in a source, a bind mount, a source that is not
committed) fails the Build job instead of keeping a stale key.
`tools/release/image_inputs_test.py` is the guard: it hashes the real
Dockerfiles at `HEAD`, proves that docs, CI and test changes keep every key,
and that a change rebuilds exactly the images that read it (for example
`apps/web` only `web`, `packages/ui` the four images that copy it, `src/`
only `core`; `core` copies no frontend sources).

So a commit that touches only docs, CI or one app reuses every other image
with its digest. The release pins the same digest again, `./leonaid upgrade`
writes it by digest alone (`<name>@sha256:…`, no tag) and Compose leaves the
service's container running; only changed images are recreated. The
`main`/version tags stay registry tags for people. Change
`VERSION` in `image_inputs.py` to rebuild every image once (a change of the
key definition).

The build procedure is part of every key (`PROCEDURE` in `image_inputs.py`:
the bake file, `tools/ci/bake.sh`, the scripts the build-cache action runs,
`build_images.py`, `image_inputs.py` and the modules they import, the
build-cache action and the `build` job of `ci.yml`, cut out as text). A
change there rebuilds all seven images, so no image built the old way is
reused under the new procedure. Other jobs of `ci.yml` are not part of it.

### Trust: only main builds

A key says what an image is built from, not who built it. A pull request
could change the build procedure in a way the key does not see (a step that
edits the checkout before the build) and push an image under a key that
`main` then reuses. Therefore only reviewed code pushes `inputs-<hash>`:
`tools/ci/bake.sh` passes `--untrusted` to `build_images.py` for pull
requests and for any branch other than `main`, which then
pushes `branch-inputs-<hash>`. The pull request's test jobs use those
digests (`LEONAID_PREBUILT_IMAGES`); `main`, the edge channel and the release
resolve only `inputs-<hash>`. Trade-off: the release no longer promotes the
very digests the pull request tested but those `main` built from the merged
code with the same inputs, and the Build job of a push to `main` builds the
changed images once more (layer cache from `main`; about one to three
minutes for one or two images, so edge is published that much later).

The tag name alone is no proof: pull request builds hold `packages: write`
(they push their own images), so a same-repository pull request with a
changed build script could still push `inputs-<hash>` itself. Therefore
only images with provenance are trusted (`tools/release/provenance.py`):

- The `ci.yml` job `attest` runs only on `main` (push, nightly, dispatch;
  the trusted path of `bake.sh`) after the Build job and is the only job with
  `id-token: write` and `attestations: write`. It signs one GitHub artifact
  attestation (Sigstore, `actions/attest` pinned by SHA) for the images the
  Build job built in this run: subjects `<repository>@<digest>`, predicate
  type `https://leonaid.org/attestations/image-inputs/v1`, predicate
  `{commit, images: [{name, repository, digest, key}]}` (the Build job's
  output `attest`, written by `build_images.py --attest`). The certificate
  names the workflow file and the git ref of the run; a pull request run
  signs as `refs/pull/<n>/merge` and cannot obtain a certificate for
  `refs/heads/main`.
- A digest counts as main's only if `gh attestation verify
  oci://<repository>@<digest> --repo <owner>/<repo> --signer-workflow
  <owner>/<repo>/.github/workflows/ci.yml --source-ref refs/heads/main
  --deny-self-hosted-runners --predicate-type <type>` succeeds and the
  predicate names the same repository, digest and input key. The key check
  stops a pull request from retagging an older genuine `main` image under a
  newer key (a downgrade). By hand:
  `GITHUB_REPOSITORY=<owner>/<repo> python3 tools/release/provenance.py verify <repository>@<digest> <key>`.
- `build_images.py` reuses an `inputs-<hash>` image only if it verifies.
  On `main` it otherwise rebuilds the image and points the tag at its own
  build (warning annotation "Unattested image"): an attested image wins over
  the first push. A concurrent `main` run's attested tag stays. Pull request
  builds read `inputs-<hash>` only if it verifies, else their own
  `branch-inputs-<hash>`; they never write `inputs-<hash>`.
- `promote.py` verifies every digest before anything else and refuses the
  whole promotion if one fails: edge (`release-files.sh --move`) and
  `release.yml` (`--resolve`, before the scan record is reused or the scan
  runs, and again in the promotion, which also requires the scanned digests
  with `--expect`). Order in a release: verify, reuse the scan record or
  scan, verify and promote.
- Jobs that verify hold `attestations: read` and pass `GH_TOKEN`; gh reads
  the manifest with the job's registry login.
  `tools/ci/workflow_contract.py` enforces the job, its condition and
  permissions, the pinned action, the predicate type and the verifying
  jobs' permissions.

Guaranteed now: every digest `main` reuses, edge publishes and a release
promotes was built by a run of `.github/workflows/ci.yml` on
`refs/heads/main` on a GitHub-hosted runner, for exactly that image and
input key. No pull request, fork or same-repository, can place an image
there, nor retag an older `main` image under a new key. What the guarantee
rests on: only commits that passed the required checks reach `main` (the
ruleset), and `main`'s own build scripts are honest.

Cost: the Build job verifies every reused image (about 1 to 3 s per image,
the first alone, then in parallel); the attest job adds one short job
(about 20 to 40 s with runner start) before edge on pushes that built an
image; edge and the release verify seven digests each (a few seconds).
Migration: images built before attestations have none. This change touches
the build procedure (`build_images.py`, `promote.py`, `provenance.py`, the
Build job), so every key changes and the first `main` build after the merge
rebuilds and attests all seven images once (about five minutes); nothing
older is promoted afterwards. Fix releases from `release/*` branches are not
trusted (their dispatch signs another ref, and no ruleset protects those
branches): a release promotes only images built on `main`.

Layers come
from a registry cache, `<name>:buildcache` (`mode=max`), which only runs on
`main` write (`tools/ci/bake.sh`, `.github/actions/build-cache`).

Its output `images` (`<name>=<repository>@<digest>` words) goes to every
image-consuming job, which exports it as `LEONAID_PREBUILT_IMAGES`. The test
harness keeps building through `build_shared_images` and `shared_stack.py`:
`tools/testing/image_tags.py` pulls a missing content-hash tag from there when
the stack's build section is the base `compose.yml` one, so every suite runs
exactly the pushed images and no suite builds them again. An overlay that
changes a build (EmDash proof images, alert sink) still builds locally. The
job `image-runtime` pulls the pushed images back for the runtime checks
(`tools/ci/build.sh`), and the Vulnerability gate scans them.

`release.yml` builds nothing: `tools/release/promote.py` computes the input
key of every image at the tag commit and resolves `inputs-<hash>` first,
refuses a version tag
that names another digest (the same digest counts as promoted, so a rerun
resumes a partial promotion), tags `<name>:<version>` with `docker buildx imagetools create`
from the digest and reads every tag back, after the full Vulnerability gate
passed on exactly these digests ([Vulnerability gate](#vulnerability-gate)).
`gh workflow run release.yml --ref main -f dry-run=true` checks and scans a
commit without tagging anything. Both use
`tools/release/release-files.sh` (promotion, `release-images.env`, both
manifests, `SHA256SUMS`).

Edge channel (decision 2026-12-18): edge is an early-warning build. After
every push to `main`, the `ci.yml` job `edge` runs right after the Build job
and the runtime checks of its images (`image-runtime`),
without waiting for Lint, Unit, Security, the Vulnerability gate or the CI
gate. It runs the same script with version `edge-<short sha>` and the moving
image tag `main` (`--move`), moves the git tag `edge` to the commit and
replaces the assets of the GitHub pre-release `edge` (same file names as a
release; a pre-release is never `releases/latest`). Staging installs it with
`./leonaid upgrade --channel edge`. It runs only after a successful Build
job, never in a cancelled run, and only while the commit is still the tip of
`main` (one at a time; a rerun of an old run never moves edge backwards),
after the job `attest` (or when it was skipped because the Build job built
nothing), and promotes only attested digests ([trust](#trust-only-main-builds)).
It is outside the CI gate. The checks still run on `main` and stay visible (a
red run opens the watchdog issue); staging may therefore receive a build
whose checks fail. A release does not trust edge: `./leonaid release` and
`release.yml` both require a successful `CI gate` check run on the tagged
commit. The promotion resolves and tags the seven images in parallel (about
10 s instead of 56 s for seven images one after the other).

Measured before the change (2026-12-18, push runs on `main` that reused the
pull request's images): Build 65 to 99 s, edge published 5.3 to 8.2 minutes
after the push (after the CI gate at 4.2 to 7.0 minutes, plus the 63 to 86 s
edge job).

`edge-scan` (after `edge` and the Vulnerability gate) attaches the scan record
of this push, `vulnerability-scan.json`, to the edge pre-release while the
edge tag is still this commit; the `edge` job removes the previous build's
record when it publishes ([Vulnerability gate](#vulnerability-gate)).

Staging is the edge stack on the homelab cluster: the `edge` job writes the
build to the branch `deploy/edge`, and Argo CD deploys it within minutes.

`upgrade-rehearsal` (after `edge`, only when that run published edge) does
what the staging VM did: it installs the newest release from its published
images and files, adds data, runs `./leonaid upgrade --channel edge` to this
push's build (the edge job's release files as an artifact, so a newer push
cannot swap them) and checks that the installation serves and kept its data
(`tools/upgrade_rehearsal/rehearse.sh`). `./leonaid release` and
`release.yml` require it green on the release commit; it is outside the CI
gate.

`ghcr-cleanup.yml` deletes, weekly, image versions older than 30 days whose
tags are all `inputs-*`/`branch-inputs-*`/`tree-*`/`sha-*`. A version that a release or `main` also tags is
kept; untagged versions (attestations, buildcache layers) are not touched.

Fork pull requests cannot push: their Build job and test jobs warm a job-local
Buildx builder from the public registry cache (`bake.sh warm`, OCI export to
`/dev/null`; a cache-only export left lazy records that later Compose builds
did not reuse) and the harness builds from it.

## Vulnerability gate

`tools/security/vulnerability-scan.sh` always scans every target: the
checkout (Trivy), `uv.lock`/`bun.lock` (OSV-Scanner), every own image and
every third-party image `infra/security/image-scan-scope.json` lists as
runtime. `tools/security/vuln_policy.py gate` judges the reports: a fixable
HIGH/CRITICAL finding without a valid waiver in
`infra/security/vulnerability-allowlist.json` is unwaived. Whether an
unwaived finding blocks depends on the event:

| Event | Unwaived finding in a target the change touches | in any other target |
|---|---|---|
| Pull request (base: the PR base commit) | blocks | `WARNING`: annotation and job summary |
| Push to `main` (base: the previous `main` commit) | blocks | `WARNING`; `nightly-watchdog.yml` lists every unwaived finding of the run in ONE issue (label `security-remediation`), updates it after each post-merge and nightly run (the body records the run; an older run finishing later is ignored) and closes it only after a passing gate (`vuln-gate: OK`) |
| Nightly, dispatch, local run | every finding blocks (no base) | |
| `release.yml` | every finding blocks, on exactly the digests it promotes | |

A target is touched (`changed_targets`, tested in `vuln_policy_test.py`)
when the diff against the base

- adds it or changes its reference: a third-party image whose pin in
  `infra/locks/external-systems.lock` changed, or a system newly scanned in
  the scope file;
- changes a build input of an own image: its Dockerfile or its context's
  `.dockerignore` (context and Dockerfile from `BUILDS` in
  `tools/testing/image_tags.py`; base images and OS packages are set in the
  Dockerfile), or a dependency manifest inside its build context
  (`MANIFESTS`: lockfiles, `package.json`, `pyproject.toml`, `go.mod`, ...);
- changes a dependency manifest anywhere (checkout scan and lockfile audit);
- removes waiver coverage for it (an allowlist entry deleted or a target
  dropped from it).

An unknown own image, an unreadable base or a base commit that cannot be
fetched (`LEONAID_SCAN_BASE`, the script fetches it shallowly) makes every
finding block. Policy errors (an expired or invalid waiver, a missing report)
always fail. So a new upstream advisory no longer stops unrelated pull
requests or `main`/edge; it shows up as a warning, the issue and a red
nightly, and only a change to the affected target, the nightly and a release
must deal with it.

The release refuses any unwaived finding: `release.yml` resolves the
`inputs-<hash>` digests of the commit (`promote.py --resolve`), and before any tag the full
gate must have passed on exactly those images and the pinned third-party
images; the promotion refuses digests other than the resolved ones
(`--expect`). `./leonaid release` already refuses while the
`security-remediation` issue is open (skipped with `--no-ci-check`), and the
nightly run still scans everything with every finding blocking.

The full gate runs once per push to `main`, not again in the release (target:
a release workflow of about one minute instead of four). On a push the
Vulnerability gate runs with `LEONAID_REQUIRE_PREBUILT=1` (`image_tags.py`
pulls every digest the Build job pushed and refuses any local image or build)
and `LEONAID_SCAN_RECORD=1`: `vulnerability-scan.sh` judges the same reports a
second time without the per-change rule and writes `vulnerability-scan.json`
(`tools/security/scan_record.py`): commit, git tree, the scanned image
digests, scan time, the Trivy advisory snapshot (`trivy-version.json`), the
scanner images, the run link and `result` (`pass` only when the full gate
passed). `edge-scan` attaches it to the edge pre-release. `release.yml`
downloads it and skips its own scan only when the record

- passed,
- names the git tree of the tagged commit (the tree fixes the checkout, both
  lockfiles, the third-party pins and the waivers),
- names exactly the digests the release resolved, and
- is at most 24 hours old (`--max-age-hours 24`);

and `vuln_policy.py check` still passes today (no waiver expired since the
scan). It prints `release: reusing the edge scan record of these digests; no
rescan` in the job summary. Otherwise (no record, edge moved to another
commit, an older scan, a failed scan) it runs the full gate on the resolved
digests as before, with `LEONAID_SCAN_RECORD=1`. Either record is attached to
the GitHub release as `vulnerability-scan.json` and kept as the
`release-vulnerability` artifact.

## Runner disk budget

GitHub-hosted `ubuntu-24.04` runners differ: AWS-hosted ones have a 72 GB disk
with about 14 GB free, Azure-hosted ones 145 GB with 86 GB free. Every job
that builds or loads LeonAid images therefore runs
`tools/ci/free-runner-disk.sh start` right after checkout and
`tools/ci/free-runner-disk.sh wait` right before its suite. Deletion overlaps
cache import and fixture restore and frees about 18 GB. `start` skips the
deletion when at least `LEONAID_FREE_DISK_MIN_GB` (default 40) GB are free:
on Azure runners the deletion only cost 30–120 s of metadata I/O.

The Security job builds all own images and scans every pinned third-party
image on one runner. Measured on an Azure runner (145 GB disk), the job
consumes about 19 GB: Playwright image 2.7 GB, Trivy and Java advisory DBs
3.3 GB, own images about 7 GB (daemon images plus the Buildx builder volume),
third-party images about 3 GB. Hosted runners differ in free disk; an AWS
runner ran out while building the own images.

- `tools/ci/free-runner-disk.sh start|wait` deletes preinstalled toolchains
  LeonAid never uses (Android SDK, .NET, GHC, CodeQL) in the background, in
  parallel per subdirectory. It refuses to run outside GitHub Actions.
- `tools/security/pulled-images.sh` removes a pinned image right after its use
  only when that exact digest was absent before. Locally present images,
  including any other tags of the same image, stay untouched.
- In CI, `tools/ci/security.sh` runs the vulnerability gate beside the policy
  checks and the security stack test (`LEONAID_SCAN_KEEP_PULLED=1`: the
  third-party images stay until the job ends, because the stack may use them).
  The scan pulls the third-party images in the background while the advisory
  databases download and the own images build; each image is pulled again
  right before its scan, so a failed head start cannot skip a target. The gate
  still requires a report for every target on every event.

`tools/ci/workflow_contract.py` requires both steps in every job that uses the
build cache (except the single-image API contract and SBOM jobs), in the cold
rehearsal and in the nightly recovery proofs.

## Five-minute workflow budget

The next optimization stage prepares a synthetic initialization template in
`test-fixture.yml`. Its exact cache key covers schema, application initialization
inputs, tool versions and fixture code. A miss rebuilds it in an isolated source
copy without reading `.env.local`, `.local`, artifacts or existing Docker volumes.
All credentials are deliberately synthetic and generated from `.env.example`.
The template contains initialized stopped volumes, fixed PDF fixtures and its own
synthetic CRM integration token. It never contains feature-test mutations.

Each consumer verifies provenance, input key, file digests and archive paths;
links and devices in archives are rejected. It then materializes a fresh set of
project-owned volumes. No consumer mounts the cache writable. Existing leases and
inventory guards still exclude concurrent reset/use. Local development continues
to use its private checkout fixture; CI activation cannot overwrite a local
worktree's environment.

Functional E2E groups and survey checks run in bins on independent runners
(see "Job layout and runner budget"). Long legs appear first in each matrix;
GitHub creates jobs in matrix order but does not guarantee start order.
Survey pairs are lifecycle/contracts, request-limits/concurrency,
responses/payload-limits, preview/branding, and analysis/export-permissions.
The single aggregate adapter joins the independent foundation harnesses.
Each paired service check finishes and releases its lease before its owner
resets the private fixture and starts the next check. No reset overlaps tests. Short E2E
pairs share initialization with a guarded reset between leaves: invitations and
sessions, actions and templates, assignments and activities, public actions and
activity feed. Schema/outbox share a runner; the Survey package check joins foundation.
The aggregate adapter runs once alongside the standalone foundation checks
against the production validator image, including real stop/start failure handling; it needs no
database, prepared fixture, frontend or browser. This avoids queuing dozens of one-leaf jobs. Optional Compose
profiles are independent of the genuine cold-start/restart persistence check.
Survey Runner browser coverage and its durable-operation verification now belong
only to the runner check, not also to contracts. Passing/failing infrastructure
browser diagnostics run in independent jobs and retain their teardown and secret
scan assertions. The Survey profile starts admin/public frontends without the
PWA except in Journey, whose member probe follows the /admin/ to /app/
redirect; API readiness continues to check its real dependencies.
The four Journey cases run with two browser workers, each owning its survey,
recipients and proof files. Authoring, responses, exports and deletion stay
sequential within a case. No reset happens between concurrent cases; the owner
holds its fixture lease until all cases and final SQL/object checks finish.
Survey legs prefetch Playwright and no Twenty.

Golden Journey compares the digest of normalized first-round results from a
prepared environment (two functional rounds) and an independent fresh installation
(one round). Session files and business reports do not cross jobs. Seed acceptance
separates cold installation/idempotency from mutation/real operator reset: only
the latter's starting state comes from the template; the tested reset still
creates empty volumes through the unchanged operator CLI.

The budget is 40s for images/tools, 50s for services/data, 150s for tests, 30s for
cleanup/reporting and 30s reserve. It is a target, not a timeout that hides failures.
A new template build and GitHub queue time are included when reporting complete
workflow time, and must be measured separately from a warm template hit. Increasing
parallel groups requires corresponding runner capacity. Cold installation and
migration checks remain enabled. Since E-072 the selected heavy suites run
before the merge again (see "Tiers"); the `full-ci` label runs the complete
suite for a single pull request.
