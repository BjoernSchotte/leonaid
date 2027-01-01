#!/usr/bin/env python3
"""Select the expensive CI suites a run has to execute.

One test tier before the merge (decision E-072, replacing the fast and
post-merge tiers of E-018/E-019; there is no merge queue: GitHub offers none
for a personal-account repository):

* ``pull_request`` into main: the always-on checks (lint/types, unit, build,
  security, vulnerability gate, docs) plus every suite the changed paths
  select: stack suites by their inputs, E2E leaves by module paths, specs and
  the reverse import graph (``e2e_owners``), for shared infrastructure and
  unmapped paths every non-E2E suite plus the short ``smoke`` leg (login, one
  list view, one public order), the security proofs of ``REQUIRED_PROOFS``
  (E-019) and the backup, upgrade and pilot proofs whose inputs changed
  (``RECOVERY_OWNERS``). Shards are bin-packed into parallel legs.
* ``pull_request`` with the ``full-ci`` label: the complete suite, every
  E2E leaf included, plus the recovery proofs of the changed paths.
* ``push`` to main: no stack suite. The pull request proved its selection
  before the merge; Build (it writes the shared layer cache) and the
  stack-free checks (lint/types, unit, security, vulnerability gate) run.
* nightly ``schedule`` and ``workflow_dispatch``: everything, every E2E leaf,
  the nightly survey shards and every recovery proof. The nightly run also
  catches what two pull requests merged against an older main break together.

Each changed path is matched against ``RULES``; the first matching rule wins.
A path that no rule matches selects every non-E2E suite, so a new directory
is safe by default and only becomes cheaper once someone maps it here
deliberately. Shared infrastructure (Compose, locks, CI, test harness,
migrations, platform, dependency manifests, the ``leonaid`` CLI) is mapped
the same way explicitly.

The script only uses the standard library: it runs in the workflow on the
plain runner Python and in ``./leonaid check`` inside the pinned image.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Matrix order is the request order: long jobs first.
INTEGRATION_SHARDS = (
    "seed-reset",
    "typst",
    "storage",
    "documents",
    "profiles",
    "crm-gateway",
    "crm-import",
    "twenty-install",
    "policy",
    "schema",
    "outbox",
    "delivery",
    # The live OpenAPI contract on the prepared fixture (tools/openapi/test.sh).
    "api-contract",
    # Browser-free API contracts on the Golden fixture (E-026).
    "privacy",
    "acquisition-contracts",
)
E2E_SHARDS = (
    "public-catalog",
    "membership",
    "invoices",
    "commitments",
    "pwa",
    "pwa-offline",
    "pwa-offline-webkit",
    "action-admin",
    "public-orders",
    "identity",
    "tasks",
    "knowledge",
    "inbox",
    "leitsystem-ui",
    "operations",
    "invoice-flows",
)
# Survey shards (./leonaid test-surveys): the flag ``surveys`` selects them
# on pull requests by their paths, with full-ci and nightly. The survey-stack shards of a leg
# share one stack; the nightly recovery shards run only on schedule and
# dispatch, each in a leg of its own.
SURVEY_SHARDS = (
    "permissions",
    "limits",
    "runner",
    "editor",
    "analysis",
    "exports",
    "lifecycle",
    "invitations",
    "journey",
)
SURVEY_NIGHTLY = ("recovery", "exports-recovery", "restic", "pilot")
# Short browser smoke leg (tools/ci/e2e.sh smoke): real login, one list view,
# one public order. Runs alone in its leg.
SMOKE = "smoke"
EMDASH_GROUPS = (
    "krapfentaxi-orders",
    "krapfentaxi-deadlines",
    "campaign-edge",
    "static",
)
# Backup, recovery and pilot proofs (ci.yml job backup-recovery, one
# ./leonaid command each, the long ones in RECOVERY_PARTS). Every one
# runs nightly and on dispatch; a pull request (and full-ci) runs a command
# only when one of its operator inputs changed (RECOVERY_OWNERS, E-069,
# E-072). They are not part of everything(): application code, Dockerfiles,
# migrations and the test harness are proven by the stack suites of the same
# pull request (every proof uses the images of HEAD; none upgrades the
# application from an older release), and the nightly run repeats them all.
RECOVERY_COMMANDS = (
    "test-backup",
    # Runs tools/upgrade/test.sh (./leonaid test-upgrade) and checks its evidence.
    "test-pilot-release",
    "test-pilot-backup",
    "test-pilot-deployment",
    "test-pilot-install",
    "test-pilot-import",
    "test-mail-relay",
)
# The long proofs run their parts on a runner each (./leonaid COMMAND PART).
RECOVERY_PARTS: dict[str, tuple[str, ...]] = {
    "test-pilot-install": ("install", "cms", "release"),
    "test-pilot-release": ("upgrade", "failure", "rollback"),
}
# The operator inputs each proof script exercises beyond the application
# images (tools/<name>/test.sh and the leonaid functions it calls).
_PILOT = (
    # The production overlay extends the base Compose file.
    "infra/compose/compose.yml",
    "infra/pilot/**",
    # The start command of the Twenty server.
    "infra/twenty/start.sh",
    # upgrade: maintenance.sh and twenty-queue-store.sh.
    "infra/upgrade/**",
    "tools/backup/**",
    "infra/backup/**",
    "tools/pilot_release/**",
    "tools/pilot_deployment/**",
    # The decision gate of pilot-deploy and pilot-install.
    "tools/pilot_decisions/**",
    "specs/leonaid-pilot/DECISIONS.md",
)
RECOVERY_OWNERS: dict[str, tuple[str, ...]] = {
    "test-backup": ("tools/backup/**", "infra/backup/**"),
    # Old external images (infra/upgrade/compose.source.yml) to the pinned
    # ones: a pin bump is exactly what this proof upgrades.
    "test-pilot-release": (
        "tools/upgrade/**",
        "infra/upgrade/**",
        "infra/locks/images.env",
        "infra/locks/external-systems.lock",
        "tools/backup/**",
        "tools/pilot_release/**",
    ),
    "test-pilot-backup": ("tools/pilot_backup/**", "tools/backup/**"),
    "test-pilot-deployment": _PILOT,
    "test-pilot-install": (
        *_PILOT,
        "tools/pilot_install/**",
        "tools/pilot_alerting/**",
        "infra/observability/pilot/**",
        "tools/proxy/caddyfiles.py",
    ),
    "test-pilot-import": ("tools/pilot_import/**",),
    "test-mail-relay": ("tools/mail_relay/**",),
}
# The leonaid CLI is shared infrastructure. Only a change inside an operator
# function or command arm (ops_unit) also selects the proofs that drive the
# operator commands through the CLI; the other proofs run their scripts
# directly.
CLI = "leonaid"
CLI_PROOFS = ("test-pilot-deployment", "test-pilot-install")
# Whole-workflow or whole-job suites.
FLAGS = ("contract", "golden", "surveys", "api", "pins")

# Fewer, fatter jobs. A runner job costs about two minutes before its first
# test (checkout, build-layer import, bootstrap, fixture, image pulls), so the
# selected shards are bin-packed into at most MAX_BINS jobs per kind of about
# TARGET_SECONDS of test time each. Every shard still runs exactly once, each
# on its own fresh stack (tools/ci/integration.sh, e2e.sh). Integration
# seconds are bin times, E2E seconds leaf sums; refresh them from the
# "ci-integration: bin: <shard> passed (<n>s)" lines when a shard grows a lot.
INTEGRATION_SECONDS = {
    # Bin times of run 42615740437 (#201 merged, 2026-11-09). A bin's first
    # shard also pays its stack's preparation, so these are leg costs.
    "seed-reset": 212,
    "typst": 48,
    "storage": 46,
    "documents": 113,
    "profiles": 70,
    "crm-gateway": 58,
    "crm-import": 29,
    "twenty-install": 37,
    "policy": 31,
    "schema": 189,
    "outbox": 44,
    "delivery": 8,
    "api-contract": 34,
    "privacy": 83,
    "acquisition-contracts": 92,
    # The Contract job (tools/ci/contract.sh) rides in an Integration bin.
    "contract": 95,
}
# The PWA leaf runs as three (tools/ci/e2e.sh pwa, pwa-offline,
# pwa-offline-webkit).
PWA = ("pwa", "pwa-offline", "pwa-offline-webkit")
E2E_SECONDS = {
    # Leaf sums of run 42606864760 (2026-11-09). E-043: leitsystem-ui 243 s
    # minus the dashboard leaf's stack start and reset (39 s).
    "public-catalog": 114,
    "membership": 49,
    "invoices": 70,
    "commitments": 70,
    "pwa": 119,
    # +10 s: the offline tour journey (pwa-offline-tour, 9.5 s locally).
    "pwa-offline": 199,
    "pwa-offline-webkit": 84,
    "action-admin": 35,
    "public-orders": 134,
    "identity": 37,
    "tasks": 93,
    "knowledge": 45,
    "inbox": 32,
    "leitsystem-ui": 204,
    "operations": 122,
    "invoice-flows": 161,
    # Estimate: three single tests on two prepared stacks.
    SMOKE: 240,
}
# Test-step medians of 2026-11-09..16 (about 110 runs each), each shard on
# its own stack then.
SURVEY_SECONDS = {
    "editor": 149,
    "lifecycle": 146,
    "runner": 146,
    "journey": 138,
    "permissions": 125,
    "exports": 124,
    "analysis": 117,
    "invitations": 112,
    "limits": 98,
}
# EmDash bins are fixed: the order proof alone is the longest job of the run.
EMDASH_BINS = (
    ("krapfentaxi-orders",),
    # The stack-free static group rides with the shortest stack case.
    ("krapfentaxi-deadlines", "static"),
    ("campaign-edge",),
)
EMDASH_SECONDS = {
    # Run 42530398039 (#163): orders 344 s, deadlines 273 s, campaign-edge
    # 346 s, static 105 s.
    "krapfentaxi-orders": 344,
    "krapfentaxi-deadlines": 273,
    "campaign-edge": 346,
    "static": 105,
}
# Average test seconds per leg; MAX_BINS caps the count. 300 s per leg
# minus about 110 s of fixed preparation (E-043).
TARGET_SECONDS = 190
# ci.yml timeout-minutes of each leg kind (workflow_contract.py keeps them
# equal). A leg's estimate is its shards' seconds plus LEG_SETUP_SECONDS; the
# selector warns at LOAD_WARNING of the timeout, before a growing shard table
# turns into timeouts.
JOB_TIMEOUT_MINUTES = {"integration": 45, "e2e": 90, "emdash": 60, "surveys": 45}
LEG_SETUP_SECONDS = 150
# Every Integration shard and EmDash group boots its own stack; E2E leaves of
# one fixture kind share one (tools/ci/e2e.sh).
SHARD_SETUP_SECONDS = {"integration": 90, "e2e": 0, "emdash": 90, "surveys": 0}
LOAD_WARNING = 0.75
# E-043: the smallest counts at which every packed leg fits 300 s.
# Surveys: four legs keep the longest under the E2E and EmDash legs (nine
# single-shard legs paid about 80 s of job setup each, E-069).
MAX_BINS = {"integration": 6, "e2e": 8, "surveys": 4}
# Integration shards that never start Twenty. Every other leg prefetches its
# image beside the layer import: run 42569824316 pulled it lazily for 31 s
# and 39 s inside the first leaf of two legs (acquisition-contracts, privacy).
TWENTY_FREE = frozenset({"delivery", "schema-outbox", "schema", "outbox"})

# Security proofs a pull request always runs when it reaches what they guard
# (decision E-019): a pull request into main selects each one
# whenever a changed path matches its patterns, also for shared and unmapped
# paths. Integration / policy is the authorization negative contract
# (sessions and foreign-action access against real PostgreSQL and Twenty),
# including the inputs it reads: the Golden fixtures, the seed and Twenty
# provisioning, the Compose stack and proxy it starts, and the Golden PDF
# renderer its seed calls.
REQUIRED_PROOFS: dict[str, tuple[str, ...]] = {
    "policy": (
        "src/leonaid/**",
        "migrations/**",
        "alembic.ini",
        "tools/policy/**",
        "tools/sessions/**",
        # Since #148 the proof borrows the prepared fixture.
        "tools/testing/shared_stack.py",
        "tools/testing/borrow_stack.sh",
        "tools/testing/shared-runtime.yml",
        ".github/workflows/test-fixture.yml",
        ".github/actions/test-fixture/**",
        "tests/fixtures/golden/**",
        "tools/twenty/**",
        "tools/seed/**",
        "infra/compose/**",
        "infra/proxy/**",
        "tools/typst/render_golden.sh",
    ),
    # Privacy erasure/suppression and the legal approval/activation: no
    # other proof covers these server rules (rv-177 H1, M2).
    "privacy": (
        "tools/privacy/**",
        "tools/legal_configuration/**",
        "src/leonaid/domain/privacy.py",
        "src/leonaid/application/privacy.py",
        "src/leonaid/adapters/postgres/privacy.py",
        "src/leonaid/modules/inbox/privacy.py",
        "src/leonaid/application/legal_configuration.py",
        "src/leonaid/adapters/postgres/legal_configuration.py",
        "src/leonaid/domain/legal_configuration.py",
    ),
    # The campaign renderer switch is system-admin only (cutover and
    # rollback, tests/integration/test_campaign_renderer_api.py, E-028).
    "schema": (
        "tests/integration/test_campaign_renderer_api.py",
        "src/leonaid/adapters/postgres/campaign_aliases.py",
        "src/leonaid/application/campaign_renderer.py",
    ),
}
ALL = "*"
# Lint and types, Unit, Security and the Vulnerability gate: they run on
# every event, a push to main included: semantic conflicts between pull
# requests green against an older main, and new advisories, show up right
# after the merge (E-072).
# Build always runs: on main it writes the shared layer cache.
CHECKS = "checks"
# ci.yml's only schedule: the nightly run executes every E2E leaf.
NIGHTLY_SCHEDULE = "7 3 * * *"
# The lead sets it on risky pull requests: the complete suite before merge.
# The former full-e2e label is gone: only adding full-ci starts a run.
FULL_CI_LABEL = "full-ci"


def recovery(*commands: str) -> frozenset[str]:
    return frozenset(f"recovery:{command}" for command in commands)


def integration(*shards: str) -> frozenset[str]:
    return frozenset(f"integration:{shard}" for shard in shards)


def e2e(*shards: str) -> frozenset[str]:
    return frozenset(f"e2e:{shard}" for shard in shards)


EMDASH = frozenset({"emdash"})
NONE: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Rule:
    patterns: tuple[str, ...]
    suites: frozenset[str] | str
    reason: str


RULES: tuple[Rule, ...] = (
    # Fixture prose is test input (tools/golden/test.sh reads its README).
    Rule(("tests/fixtures/**",), ALL, "shared test fixtures"),
    # Prose never feeds a stack suite; docs.yml and the checks cover it.
    Rule(("**/*.md", "**/*.mdx"), NONE, "documentation"),
    # CI entry points drive only their own suites.
    Rule(("tools/ci/emdash.sh",), EMDASH, "EmDash CI entry point"),
    Rule(
        ("tools/ci/e2e.sh",),
        e2e(*E2E_SHARDS),
        "E2E CI entry point",
    ),
    Rule(
        ("tools/ci/integration.sh",),
        integration(*INTEGRATION_SHARDS) | {"contract"},
        "Integration CI entry point (also runs Contract)",
    ),
    Rule(("tools/ci/contract.sh",), frozenset({"contract"}), "Contract CI entry point"),
    # Gates of always-running jobs: Lint and types / Unit, Build, Security and
    # the CI gate itself run on every event, so their scripts and checkers
    # select no stack suite. tools/ci/lint-types.sh runs the *_test.py files.
    Rule(
        (
            "tools/ci/*_test.py",
            "tools/ci/axe_helper.py",
            "tools/ci/build.sh",
            "tools/ci/conflict_markers.py",
            "tools/ci/core_oneoff_user.py",
            "tools/ci/gate.py",
            "tools/ci/legacy_ui.py",
            "tools/ci/lint-types.sh",
            "tools/ci/no_test_doubles.py",
            "tools/ci/reviewed_network_faults.json",
            "tools/ci/security.sh",
            "tools/ci/unit.sh",
            "tools/ci/workflow_contract.py",
        ),
        NONE,
        "always-on CI gate",
    ),
    # Workflows that run no ci.yml suite. Each gated workflow selects itself.
    Rule(
        (
            ".github/workflows/docs.yml",
            ".github/workflows/docs-watchdog.yml",
            ".github/workflows/nightly-watchdog.yml",
            ".github/workflows/pin-drift.yml",
            ".github/workflows/release.yml",
        ),
        NONE,
        "workflow without stack suites",
    ),
    Rule((".github/workflows/pins.yml",), frozenset({"pins"}), "pins workflow"),
    # Shared infrastructure: wins over every narrower rule below.
    Rule(
        (
            ".github/**",
            "tools/ci/**",
            # The images every stack suite runs (.github/actions/build-cache).
            "tools/release/docker-bake.hcl",
            "tools/testing/**",
            "tools/seed/**",
            "tools/twenty/**",
            "tools/typst/**",
            # network_override.py and infrastructure.sh serve every stack.
            "tools/surveys/**",
            "infra/compose/**",
            "infra/locks/**",
            "infra/proxy/**",
            "migrations/**",
            "alembic.ini",
            "src/leonaid/platform/**",
            "src/leonaid/bootstrap/**",
            "src/leonaid/adapters/postgres/**",
            "package.json",
            "bun.lock",
            "uv.lock",
            "pyproject.toml",
            ".tool-versions",
            "leonaid",
            "playwright.config.mjs",
            ".dockerignore",
            ".env.example",
            ".gitignore",
            "tests/e2e/*.config.mjs",
            "tests/e2e/csp-guard.mjs",
            "packages/testkit/**",
        ),
        ALL,
        "shared infrastructure",
    ),
    # Documentation and specifications: the Documentation workflow and the
    # always-on checks cover them; no stack suite reads them.
    Rule(
        ("specs/leonaid-poc/openapi-breaking-approvals.json",),
        frozenset({"api"}),
        "API approvals",
    ),
    Rule(
        ("specs/emdash-campaign-microsite-spike/**",), EMDASH, "EmDash route inventory"
    ),
    # Operator tools that only the CLI and their own recovery proofs use
    # (RECOVERY_OWNERS adds the proof; Lint and Unit cover their code).
    Rule(
        (
            "tools/pilot_import/**",
            "tools/pilot_backup/**",
            "tools/upgrade/**",
            # Proved by ci.yml's Upgrade rehearsal on every push to main.
            "tools/upgrade_rehearsal/**",
            "tools/mail_relay/**",
            "tools/pilot_alerting/**",
        ),
        NONE,
        "operator tool with its own recovery proof",
    ),
    # Pilot plan, decisions and readiness documents feed the Contract job.
    Rule(("specs/leonaid-pilot/**",), frozenset({"contract"}), "pilot contracts"),
    Rule(
        (
            "apps/docs/**",
            "specs/**",
            "LICENSE",
            ".editorconfig",
            ".prettierrc.json",
            ".prettierignore",
            "tests/unit/**",
        ),
        NONE,
        "documentation or always-on gate",
    ),
    # EmDash campaign site.
    Rule(
        ("apps/campaign-site/**", "tools/emdash_spike/**", "infra/emdash-spike/**"),
        EMDASH,
        "EmDash campaign site",
    ),
    # Surveys module.
    Rule(
        (
            "src/leonaid/modules/surveys/**",
            "packages/surveys/**",
            "packages/features/src/surveys/**",
            "tests/e2e/surveys-*.spec.mjs",
        ),
        frozenset({"surveys"}),
        "surveys module",
    ),
    # Tasks module.
    Rule(
        (
            "src/leonaid/modules/tasks/**",
            "packages/features/src/tasks/**",
            "tests/e2e/tasks-*.spec.mjs",
            "tests/e2e/modules-tasks.spec.mjs",
        ),
        # Its server rules are contracts in Integration / schema.
        e2e("tasks") | integration("schema"),
        "tasks module",
    ),
    # tools/schema/test.sh also runs the tasks schema contract.
    Rule(("tools/tasks/**",), e2e("tasks") | integration("schema"), "tasks proofs"),
    # Materials module: its contracts run in Integration / schema.
    Rule(
        (
            "src/leonaid/modules/materials/**",
            "packages/features/src/materials/**",
            "tools/materials/**",
        ),
        e2e("knowledge") | integration("schema"),
        "materials module",
    ),
    # Knowledge module.
    Rule(
        (
            "src/leonaid/modules/knowledge/**",
            "packages/features/src/knowledge/**",
            "tests/e2e/modules-knowledge.spec.mjs",
            "tests/e2e/knowledge-editor.spec.mjs",
        ),
        e2e("knowledge"),
        "knowledge module",
    ),
    # tools/schema/test.sh also runs the knowledge schema contracts.
    Rule(
        ("tools/knowledge/**",),
        e2e("knowledge") | integration("schema"),
        "knowledge proofs",
    ),
    # Inbox module.
    Rule(
        (
            "src/leonaid/modules/inbox/**",
            "packages/features/src/inbox/**",
            "tests/e2e/public-inbox-retry.spec.mjs",
            "apps/public/src/components/PublicInbox.astro",
            "apps/public/src/lib/modules.ts",
        ),
        e2e("inbox") | integration("schema"),
        "inbox module",
    ),
    # tools/schema/test.sh also runs the inbox schema contracts.
    Rule(
        ("tools/inbox/**",),
        e2e("inbox") | integration("schema"),
        "inbox proofs",
    ),
    # The shared axe scan serves every browser suite, the survey specs and the
    # EmDash order proof, so it selects everything on purpose.
    Rule(("tests/e2e/axe.mjs",), ALL, "shared axe scan"),
    # Shared list helpers of the module specs.
    Rule(("tests/e2e/task-list.mjs",), e2e("tasks"), "task list helper"),
    Rule(
        ("tests/e2e/material-list.mjs",),
        e2e("knowledge"),
        "material list helper",
    ),
    Rule(("tests/e2e/delivery-board.spec.mjs",), e2e("invoices"), "delivery board"),
    # Leitsystem shell proofs (tools/ci/e2e.sh leitsystem-ui).
    Rule(
        (
            "tools/ui_system/**",
            "tools/ux_acceptance/**",
            "tools/dashboard/**",
            "tests/e2e/ui-system.spec.mjs",
            "tests/e2e/ui-system.spec.mjs-snapshots/**",
            "tests/e2e/axe-helper.spec.mjs",
            "tests/e2e/ux-acceptance.spec.mjs",
            "tests/e2e/command-palette.spec.mjs",
            "tests/e2e/command-palette-faults.spec.mjs",
            "tests/e2e/dashboard.spec.mjs",
        ),
        e2e("leitsystem-ui"),
        "Leitsystem UI proofs",
    ),
    Rule(
        (
            "tools/operations/**",
            "tools/feature_flags/**",
            "tests/e2e/operations.spec.mjs",
            "tests/e2e/feature-flags.spec.mjs",
        ),
        e2e("operations"),
        "operations proofs",
    ),
    Rule(
        ("tools/privacy/**", "tools/legal_configuration/**"),
        integration("privacy"),
        "privacy and legal configuration contracts",
    ),
    Rule(
        (
            "tools/invoice_delivery/**",
            "tools/invoice_settlements/**",
            "tests/e2e/invoice-delivery.spec.mjs",
            "tests/e2e/order-cancellation-send.spec.mjs",
            "tests/e2e/invoice-settlements.spec.mjs",
            "tests/e2e/invoices-keyboard.spec.mjs",
        ),
        e2e("invoice-flows"),
        "invoice flow proofs",
    ),
    # Integration shards with their own proof directories.
    Rule(("tools/delivery/**",), integration("delivery"), "delivery proofs"),
    Rule(("tools/compose/**",), integration("profiles"), "Compose profiles"),
    Rule(("tools/core/**",), integration("seed-reset"), "Core smoke (in seed-reset)"),
    Rule(
        (
            "tools/schema/**",
            "tests/integration/test_order_cancellation_api.py",
            "tests/integration/test_cancellation_invoice_api.py",
            "tests/integration/test_donations_api.py",
            "tests/integration/test_order_donations_api.py",
            "tests/integration/test_offline_capture_api.py",
            "tests/integration/test_buyer_mails_api.py",
            "tests/integration/test_list_exports_api.py",
            "tests/integration/test_campaign_renderer_api.py",
            "tests/integration/test_push_api.py",
        ),
        integration("schema"),
        "schema proofs",
    ),
    Rule(("tools/outbox/**",), integration("outbox"), "outbox proofs"),
    Rule(("tools/storage/**",), integration("storage"), "storage proofs"),
    Rule(
        (
            "tools/documents/**",
            "tests/e2e/documents.spec.mjs",
            "tests/e2e/donations.spec.mjs",
        ),
        integration("documents"),
        "document proofs",
    ),
    Rule(("tools/policy/**",), integration("policy"), "policy proofs"),
    # E2E leaves with their own proof directories and specs.
    Rule(
        ("tools/invoices/**", "tests/e2e/invoices.spec.mjs"),
        e2e("invoices"),
        "invoice proofs",
    ),
    Rule(
        (
            "tools/commitments/**",
            "tests/e2e/commitments.spec.mjs",
        ),
        e2e("commitments"),
        "commitment proofs",
    ),
    Rule(
        ("tests/e2e/pwa-offline*.spec.mjs",),
        e2e("pwa-offline", "pwa-offline-webkit"),
        "PWA offline specs",
    ),
    Rule(("tests/e2e/pwa*.spec.mjs",), e2e("pwa"), "PWA specs"),
    Rule(("tools/pwa/**",), e2e(*PWA), "PWA proofs"),
    Rule(
        (
            "tests/e2e/identity.spec.mjs",
            "tests/e2e/members-keyboard.spec.mjs",
            "tests/e2e/member-list.mjs",
            "tests/e2e/z-account-status.spec.mjs",
        ),
        e2e("identity"),
        "identity specs",
    ),
    # EmDash proofs import tools/identity and tools/public_orders helpers.
    Rule(("tools/identity/**",), e2e("identity") | EMDASH, "identity proofs"),
    Rule(
        ("tools/public_orders/**",),
        e2e("public-orders", "public-catalog") | integration("delivery") | EMDASH,
        "public order proofs",
    ),
    Rule(
        ("tests/e2e/public-orders.spec.mjs",), e2e("public-orders"), "public order spec"
    ),
    Rule(
        (
            "tools/action_admin/**",
            "tests/e2e/action-admin.spec.mjs",
            "tests/e2e/delivery-windows.spec.mjs",
        ),
        e2e("action-admin"),
        "action admin proofs",
    ),
    Rule(
        (
            "tools/invitations/**",
            "tools/sessions/**",
            "tests/e2e/invitations.spec.mjs",
            "tests/e2e/sessions.spec.mjs",
            "tests/e2e/member-list.mjs",
        ),
        e2e("membership"),
        "membership proofs",
    ),
    Rule(
        (
            "tools/matching/**",
            "tools/assignments/**",
            "tools/activities/**",
            "tools/activity_feed/**",
            "tools/actions/**",
            "tools/templates/**",
            "tools/sponsor_search/**",
        ),
        integration("acquisition-contracts"),
        "acquisition and action contracts",
    ),
    Rule(
        (
            "tools/public_actions/**",
            "tests/e2e/public-actions.spec.mjs",
            "tests/e2e/public-audit.spec.mjs",
            "tools/multi_host/**",
            "tests/e2e/multi-host.spec.mjs",
        ),
        e2e("public-catalog"),
        "public catalog proofs",
    ),
    Rule(
        (
            "tools/golden_journey/**",
            "tools/golden/**",
            "tests/e2e/golden-journey.spec.mjs",
        ),
        frozenset({"golden"}),
        "Golden Journey",
    ),
    Rule(
        (
            "tools/pilot_contract/**",
            "tools/pilot_decisions/**",
            "tools/pilot_readiness/**",
            "tools/mail_domain/**",
            "tools/testkit/**",
        ),
        frozenset({"contract"}),
        "Contract job inputs",
    ),
    Rule(
        ("tools/openapi/**", "tests/contract/**"),
        frozenset({"api", "contract"}),
        "API contract",
    ),
    Rule(
        (
            "tools/pins/**",
            "tools/sbom/**",
            "tools/security/**",
            "infra/security/**",
            "renovate.json",
        ),
        frozenset({"pins"}),
        "dependency policy (Security always runs)",
    ),
    # Frontend feature folders.
    Rule(
        ("packages/features/src/commitments/**",),
        e2e("commitments", "invoices") | integration("delivery") | {"golden"},
        "commitment UI",
    ),
    Rule(
        ("packages/features/src/invoices/**",),
        e2e("invoices") | {"golden"},
        "invoice UI",
    ),
    # "Meine Tour" also works offline (krapfentaxi-touren §9): its offline
    # journey runs in the pwa-offline leaf (tests/e2e/pwa-offline-tour).
    Rule(
        (
            "packages/features/src/delivery/my-tour.tsx",
            "apps/web/src/my-tour.test.tsx",
        ),
        e2e("invoices", "pwa-offline"),
        "Meine Tour, online and offline",
    ),
    # "Benachrichtigungen" and the browser side of Web Push (ADR-0017).
    Rule(
        (
            "packages/features/src/push/**",
            "apps/web/src/push-notifications.test.tsx",
        ),
        e2e("pwa"),
        "push notifications of the PWA",
    ),
    # The offline queue, device store and tour copy of the PWA.
    Rule(
        ("packages/features/src/offline/**",),
        e2e("pwa-offline", "pwa-offline-webkit"),
        "PWA offline UI",
    ),
    # The delivery board, the tour planner and "Meine Tour" with their web
    # component tests; the delivery journeys run in the invoices leaf.
    Rule(
        (
            "packages/features/src/delivery/**",
            "apps/web/src/delivery-board.test.tsx",
            "apps/web/src/delivery-tours.test.tsx",
            "apps/web/src/driver-note.test.tsx",
            "apps/web/src/my-tour.test.tsx",
            "apps/web/src/tour-map.test.tsx",
            "apps/web/src/tour-model.test.ts",
        ),
        e2e("invoices"),
        "delivery UI",
    ),
    Rule(
        ("packages/features/src/acquisition/**",),
        e2e(*PWA) | {"golden"},
        "acquisition UI",
    ),
    Rule(
        ("packages/features/src/action-admin/**",),
        e2e("action-admin"),
        "action admin UI",
    ),
    Rule(
        ("packages/features/src/activity-feed/**",),
        e2e("public-catalog"),
        "activity feed UI",
    ),
    # Flag evaluation: the flag proofs (operations), the flag-gated tours
    # (invoices) and the PWA's flags, cached for the offline start.
    Rule(
        ("packages/features/src/feature-flags/openfeature-provider.tsx",),
        e2e("operations", "invoices", *PWA),
        "feature flag provider",
    ),
    # The PWA shell, its service worker and offline page.
    Rule(("apps/pwa/**",), e2e(*PWA), "PWA app"),
    # The EmDash proofs import the Krapfentaxi intro and assets.
    Rule(
        (
            "apps/public/package.json",
            "apps/public/src/assets/krapfentaxi/**",
            "apps/public/src/components/KrapfentaxiIntro.astro",
        ),
        e2e("public-orders") | EMDASH,
        "public Krapfentaxi page",
    ),
    Rule(
        ("apps/public/src/pages/surveys/**",), frozenset({"surveys"}), "public surveys"
    ),
    # The public site: order form, catalog, sign-in and invitation pages.
    Rule(
        ("apps/public/**",),
        e2e("public-orders", "public-catalog", "identity", "membership"),
        "public site",
    ),
)

# Historical path filters of the two formerly filtered workflows. The
# selector keeps them, so those workflows run as often as before while their
# checks now always report.
API_PATHS = (
    "apps/**",
    "packages/api-client/**",
    "packages/features/**",
    "src/leonaid/**",
    "tests/contract/**",
    "tests/unit/**",
    "tools/openapi/**",
    "infra/compose/**",
    "leonaid",
    "pyproject.toml",
    "uv.lock",
    "package.json",
    "bun.lock",
    "specs/leonaid-poc/openapi-breaking-approvals.json",
)
# Documentation-only changes no longer start the real API stack.
API_EXCLUDED = ("apps/docs/**", "apps/campaign-site/**", "**/*.md", "**/*.mdx")
PINS_PATHS = (
    ".github/workflows/pins.yml",
    ".tool-versions",
    "bun.lock",
    "infra/locks/**",
    "infra/security/**",
    "package.json",
    "pyproject.toml",
    "renovate.json",
    "tools/pins/**",
    "tools/security/vuln_policy*.py",
    "tools/sbom/**",
    "uv.lock",
)


@cache
def compile_pattern(pattern: str) -> re.Pattern[str]:
    """Translate a path glob: ``*`` stays in one segment, ``**`` crosses them."""
    out = []
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            out.append(".*")
            index += 2
        elif pattern[index] == "*":
            out.append("[^/]*")
            index += 1
        else:
            out.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(out) + r"\Z")


def matches(path: str, patterns: Iterable[str]) -> bool:
    return any(compile_pattern(pattern).match(path) for pattern in patterns)


def operator_input(path: str, owned: Iterable[str]) -> bool:
    """Whether PATH is an operator input of a recovery proof. Runbooks inside
    an owned directory are not; a Markdown file a proof reads is named itself
    (the decision register)."""
    if path.endswith((".md", ".mdx")):
        return path in owned
    return matches(path, owned)


def everything() -> frozenset[str]:
    return frozenset(
        integration(*INTEGRATION_SHARDS) | e2e(*E2E_SHARDS) | EMDASH | frozenset(FLAGS)
    )


def everything_but_e2e() -> frozenset[str]:
    return everything() - e2e(*E2E_SHARDS)


# On pull requests seed-reset (about 265 s) runs only for its own inputs;
# complete runs (nightly, full-ci) keep it (E-042).
SEED_RESET_PATHS = ("tools/seed/**", "tools/core/**", "tests/fixtures/golden/**")

# The Golden journey's second installation starts from nothing instead of the
# prepared fixture (about 8 minutes, the longest job of most pull requests).
# It proves that both give the same result, so a pull request runs it only
# when an input of the installation or the fixture changes; the nightly run
# and full-ci always do.
GOLDEN_REPEAT = "golden:repeat"
GOLDEN_REPEAT_PATHS = (
    "tools/golden_journey/**",
    "tests/e2e/golden-journey.spec.mjs",
    "tests/fixtures/golden/**",
    "tools/seed/**",
    "tools/core/**",
    "tools/twenty/**",
    "tools/typst/**",
    "tools/testing/**",
    "migrations/**",
    "infra/compose/**",
    "infra/locks/**",
    ".github/workflows/test-fixture.yml",
    ".github/actions/test-fixture/**",
)

# E2E leaves that own a Python module, by module stem. The stem matches in
# leonaid.application, leonaid.domain, leonaid.adapters.postgres and
# leonaid.modules.<stem>.*. A changed module selects the owners of every
# module that imports it, directly or transitively (``e2e_owners``).
E2E_OWNERS: dict[str, tuple[str, ...]] = {
    "tasks": ("tasks",),
    "materials": ("knowledge",),
    "inbox": ("inbox",),
    "knowledge": ("knowledge",),
    "acquisition": PWA,
    "sponsor_matching": PWA,
    "crm_matching": PWA,
    "activities": PWA,
    "assignments": PWA,
    "activity_feed": ("public-catalog",),
    "activity_projection": ("public-catalog",),
    "campaign_aliases": ("public-catalog",),
    "campaign_renderer": ("public-catalog",),
    "action_progress": ("action-admin",),
    "actions": ("action-admin", "public-catalog"),
    "action_templates": ("action-admin",),
    "commitments": ("commitments",),
    "order_cancellation": ("commitments",),
    "delivery": ("action-admin", "invoices"),
    "delivery_board": ("invoices",),
    "delivery_tours": ("invoices",),
    "delivery_completion": ("action-admin", "invoices"),
    "invoices": ("invoices", "invoice-flows"),
    "invoice_documents": ("invoices",),
    "invoice_deliveries": ("invoice-flows",),
    "invoice_settlements": ("invoice-flows",),
    "invoice_payments": ("invoice-flows",),
    "invoice_payment_state": ("invoice-flows",),
    "identity": ("identity", "membership"),
    "sessions": ("membership",),
    "email_changes": ("membership",),
    "invitations": ("membership",),
    "policies": ("identity",),
    "feature_flags": ("operations",),
    "operations": ("operations",),
    "dashboard": ("leitsystem-ui",),
    "search": ("leitsystem-ui",),
    "sponsor_search": ("leitsystem-ui",),
    "public_orders": ("public-orders",),
    # Push notifications: the page and the service worker handlers run in
    # the pwa leaf; sending is proven in Integration / schema.
    "push": ("pwa",),
}
# Leaves that send mail, sync the CRM or deliver invoices through the outbox.
_MESSAGING = (
    "membership",
    "invoice-flows",
    "public-orders",
    *PWA,
)
ALL_E2E = "*"
# Modules the reverse import graph cannot reach: LeonAid wires adapters and
# entry points by dependency injection (bootstrap/, entrypoints/), so the
# import edges point from them to the application, never back. Mapped by
# module prefix, checked in order; the first match wins. ALL_E2E: the
# module serves every leaf (HTTP surface, wiring, platform).
MODULE_OWNERS: tuple[tuple[str, tuple[str, ...] | str], ...] = (
    ("leonaid.adapters.mail", ("membership", "invoice-flows", "public-orders")),
    (
        "leonaid.adapters.twenty",
        (*PWA, "public-orders"),
    ),
    ("leonaid.adapters.typst", ("invoices", "invoice-flows")),
    ("leonaid.adapters.storage", ("knowledge", "inbox", "invoices")),
    ("leonaid.adapters.feature_flags", ("operations",)),
    ("leonaid.adapters.web_push", ("pwa",)),
    ("leonaid.adapters.operations", ("operations",)),
    ("leonaid.adapters.postgres.outbox", _MESSAGING),
    ("leonaid.entrypoints.worker.outbox", _MESSAGING),
    ("leonaid.entrypoints.worker.retention", ("operations",)),
    ("leonaid.entrypoints.fastapi.order_proxy", ("public-orders", "public-catalog")),
    ("leonaid.entrypoints.fastapi.maintenance", ("operations",)),
    # The HTTP surface (routes, schemas, security, app), the worker
    # process, the wiring, configuration and the platform serve every leaf.
    ("leonaid.entrypoints.fastapi", ALL_E2E),
    ("leonaid.entrypoints.worker", ALL_E2E),
    ("leonaid.entrypoints", ALL_E2E),
    ("leonaid.bootstrap", ALL_E2E),
    ("leonaid.platform", ALL_E2E),
    ("leonaid.configuration", ALL_E2E),
    ("leonaid.adapters", ALL_E2E),
    ("leonaid.application.platform", ALL_E2E),
    ("leonaid.domain.platform", ALL_E2E),
    ("leonaid.domain.identifiers", ALL_E2E),
    ("leonaid", ALL_E2E),
)
# Fallback prefixes of MODULE_OWNERS; every other prefix is specific and
# unioned with the stem owners of the module's importers.
CATCH_ALL_PREFIXES = frozenset({"leonaid", "leonaid.adapters"})
# Reviewed modules that no browser leaf exercises. Keep this short; every
# entry needs a reason. Anything else without an owner runs every leaf.
E2E_NEUTRAL: dict[str, str] = {
    "leonaid.entrypoints.monitoring": "Prometheus exporter and log sink; "
    "covered by the Integration and Compose proofs, no browser path",
    "leonaid.entrypoints.fastapi.prometheus": "metrics endpoint, no browser path",
    "leonaid.entrypoints.crm_match_keys": "operator CLI (pilot repair units), "
    "covered by Integration / crm-gateway",
    "leonaid.entrypoints.material_cleanup": "operator CLI, covered by the "
    "materials schema contracts in Integration / schema",
    "leonaid.application.documents": "document proofs run in Integration / "
    "documents, including their browser coverage",
    "leonaid.adapters.postgres.documents": "document proofs run in Integration / "
    "documents, including their browser coverage",
    # Erasure, suppression and the legal activation: browser-free
    # contracts in Integration / privacy, the admin UI in web vitest (#177).
    # The other privacy modules reach leaves through their importers.
    "leonaid.application.legal_configuration": "privacy and legal contracts run in Integration / privacy",
    "leonaid.adapters.postgres.privacy": "privacy and legal contracts run in Integration / privacy",
    "leonaid.adapters.postgres.legal_configuration": "privacy and legal contracts run in Integration / privacy",
}

OWNER_PACKAGES = (
    "leonaid.application.",
    "leonaid.domain.",
    "leonaid.adapters.postgres.",
    "leonaid.modules.",
)


@cache
def import_graph(root: Path) -> dict[str, frozenset[str]]:
    """Reverse import graph of src/leonaid: module -> modules importing it."""
    source = root / "src"
    modules: dict[str, Path] = {}
    for path in sorted((source / "leonaid").rglob("*.py")):
        parts = list(path.relative_to(source).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules[".".join(parts)] = path
    importers: dict[str, set[str]] = {name: set() for name in modules}
    for name, path in modules.items():
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        targets: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                targets.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    anchor = package.split(".")
                    anchor = anchor[: len(anchor) - node.level + 1]
                    base = ".".join([*anchor, base] if base else anchor)
                targets.add(base)
                targets.update(f"{base}.{alias.name}" for alias in node.names)
        for target in targets:
            # "import leonaid.a.b" also imports its packages.
            while target:
                if target in importers and target != name:
                    importers[target].add(name)
                target = target.rpartition(".")[0]
    return {name: frozenset(found) for name, found in importers.items()}


def module_of(path: str) -> str | None:
    if not (path.startswith("src/leonaid/") and path.endswith(".py")):
        return None
    parts = path[len("src/") : -len(".py")].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def stem_owners(module: str) -> set[str]:
    for package in OWNER_PACKAGES:
        if module.startswith(package):
            stem = module[len(package) :].split(".")[0]
            return set(E2E_OWNERS.get(stem, ()))
    return set()


def matches_module(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(prefix + ".")


def e2e_owners(path: str, root: Path | None = None) -> set[str] | None:
    """E2E leaves a changed src/leonaid module reaches; None for other paths.

    1. The module and everything that imports it (transitively) are mapped
       by stem through E2E_OWNERS.
    2. A specific MODULE_OWNERS prefix of the module itself is added
       (adapters and entry points wired by dependency injection; ALL_E2E
       for the HTTP surface, wiring and platform).
    3. A reviewed E2E_NEUTRAL module adds nothing beyond its stem owners.
    4. A module with no owner at all selects every leaf (CATCH_ALL).
    """
    module = module_of(path)
    if module is None:
        return None
    graph = import_graph((root or ROOT).resolve())
    seen = {module}
    queue = [module]
    while queue:
        for importer in graph.get(queue.pop(), ()):
            if importer not in seen:
                seen.add(importer)
                queue.append(importer)
    owners: set[str] = set()
    for name in seen:
        owners |= stem_owners(name)
    neutral = any(matches_module(module, n) for n in E2E_NEUTRAL)
    for prefix, mapped in MODULE_OWNERS:
        if not matches_module(module, prefix):
            continue
        if prefix in CATCH_ALL_PREFIXES:
            # Fallback only: an unmapped module without stem owners.
            if owners or neutral:
                return owners
        elif neutral:
            return owners
        return owners | (set(E2E_SHARDS) if mapped == ALL_E2E else set(mapped))
    return owners if (owners or neutral) else set(E2E_SHARDS)


# A top-level function, with a brace or a subshell body: name() { or name() (
_FUNCTION = re.compile(r"^([A-Za-z_]\w*)\(\)\s*([({])")
_ARM = re.compile(r"^  ([a-z0-9|*-]+)\)")
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
_OPS_UNIT = re.compile(
    r"^pilot[_-]|^(?:upgrade_release|crm_admin|upgrade|backup|restore|crm-admin)$"
)


def shell_units(text: str) -> list[str]:
    """Unit of every line of a shell script (index = line number, 1-based):
    its function, else the top-level ``case`` arm above it, else ""."""
    units = [""]
    current, closer = "", ""
    for line in text.splitlines():
        if not closer and (found := _FUNCTION.match(line)):
            # The body ends at the first bare closer at column zero.
            current, closer = found.group(1), "}" if found.group(2) == "{" else ")"
        elif not closer and (found := _ARM.match(line)):
            current = found.group(1)
        units.append(current)
        if closer and line == closer:
            current, closer = "", ""
    return units


def changed_units(old: str, new: str, diff: str) -> frozenset[str]:
    """Functions and case arms a ``git diff -U0`` of one file touches, on
    both sides (removed lines in ``old``, added lines in ``new``)."""
    before, after = shell_units(old), shell_units(new)
    touched: set[str] = set()
    for hunk in _HUNK.finditer(diff):
        for start, count, units in (
            (hunk.group(1), hunk.group(2), before),
            (hunk.group(3), hunk.group(4), after),
        ):
            first = int(start)
            for line in range(first, first + (1 if count is None else int(count))):
                if 0 < line < len(units):
                    touched.add(units[line])
    return frozenset(touched)


def ops_unit(unit: str) -> bool:
    """An operator function or command arm of the leonaid CLI."""
    return any(_OPS_UNIT.search(label) for label in unit.split("|"))


def changed_cli_units(base: str, head: str) -> frozenset[str] | None:
    """Units of the leonaid CLI the diff touches; None when git cannot say."""
    try:
        diff = git("diff", "-U0", "--no-renames", base, head, "--", CLI)
        old = git("show", f"{base}:{CLI}")
        new = git("show", f"{head}:{CLI}")
    except subprocess.CalledProcessError:
        return None
    return changed_units(old, new, diff)


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], check=True, capture_output=True, text=True
    ).stdout


def classify(path: str) -> tuple[frozenset[str], str]:
    for rule in RULES:
        if matches(path, rule.patterns):
            if rule.suites == ALL:
                return everything(), rule.reason
            return frozenset(rule.suites), rule.reason
    return everything(), "unmapped path"


def pack(
    names: Sequence[str], seconds: Mapping[str, int], max_bins: int
) -> list[list[str]]:
    """Longest-processing-time-first bin packing, deterministic.

    The bin count is the smallest that keeps the average at TARGET_SECONDS,
    capped at ``max_bins``. Bins come back longest first.
    """
    if not names:
        return []
    ordered = sorted(names, key=lambda name: (-seconds[name], name))
    total = sum(seconds[name] for name in ordered)
    count = max(1, min(max_bins, len(ordered), math.ceil(total / TARGET_SECONDS)))
    bins: list[list[str]] = [[] for _ in range(count)]
    loads = [0] * count
    for name in ordered:
        index = min(range(count), key=lambda i: (loads[i], i))
        bins[index].append(name)
        loads[index] += seconds[name]
    order = sorted(range(count), key=lambda i: (-loads[i], i))
    return [bins[i] for i in order]


def integration_unit(suite: str) -> str | None:
    """The Integration leg unit of a suite key (a shard or Contract)."""
    if suite == "contract":
        return suite
    if suite.startswith("integration:"):
        return suite.split(":", 1)[1]
    return None


def matrix(
    bins: Sequence[Sequence[str]], bootstrap: Callable[[Sequence[str]], str]
) -> list[dict[str, str]]:
    """GitHub matrix legs: stable id for artifacts, readable title for the UI."""
    return [
        {
            "id": str(number),
            "count": str(len(bins)),
            "title": ", ".join(names),
            "shards": " ".join(names),
            "bootstrap": bootstrap(names),
        }
        for number, names in enumerate(bins, start=1)
    ]


def integration_bootstrap(names: Sequence[str]) -> str:
    return "toolchains" if set(names) <= TWENTY_FREE else "seed"


def emdash_bootstrap(names: Sequence[str]) -> str:
    return "toolchains" if set(names) == {"static"} else "browser"


@dataclass(frozen=True)
class Selection:
    full: bool
    reason: str
    suites: frozenset[str]
    explanation: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    # "pr" (pull request), "full" (full-ci label), "post-merge" (push to
    # main) or "complete" (schedule, dispatch, a PR without a readable diff).
    tier: str = "complete"
    # Lint and types, Unit, Security and the Vulnerability gate (CHECKS).
    checks: bool = True
    # Schedule and dispatch: the nightly survey shards and every recovery
    # command run too.
    nightly: bool = False

    def shards(self, prefix: str, names: Sequence[str]) -> list[str]:
        return [n for n in names if f"{prefix}:{n}" in self.suites]

    def integration_units(self) -> list[str]:
        units = self.shards("integration", INTEGRATION_SHARDS)
        return units + (["contract"] if "contract" in self.suites else [])

    def integration_bins(self) -> list[list[str]]:
        return pack(
            self.integration_units(), INTEGRATION_SECONDS, MAX_BINS["integration"]
        )

    def e2e_bins(self) -> list[list[str]]:
        bins = pack(self.shards("e2e", E2E_SHARDS), E2E_SECONDS, MAX_BINS["e2e"])
        # The smoke leg runs alone (tools/ci/e2e.sh) and only when not every
        # E2E leaf runs anyway.
        if SMOKE in self.suites and not e2e(*E2E_SHARDS) <= self.suites:
            bins.append([SMOKE])
        return bins

    def survey_bins(self) -> list[list[str]]:
        if "surveys" not in self.suites:
            return []
        bins = pack(SURVEY_SHARDS, SURVEY_SECONDS, MAX_BINS["surveys"])
        return bins + ([[shard] for shard in SURVEY_NIGHTLY] if self.nightly else [])

    def recovery_commands(self) -> list[str]:
        """Every command nightly; otherwise those whose own paths changed."""
        commands = (
            list(RECOVERY_COMMANDS)
            if self.nightly
            else self.shards("recovery", RECOVERY_COMMANDS)
        )
        return [
            f"{command} {part}".strip()
            for command in commands
            for part in RECOVERY_PARTS.get(command, ("",))
        ]

    def golden_parts(self) -> list[str]:
        repeat = self.tier != "pr" or GOLDEN_REPEAT in self.suites
        return ["primary", "repeat"] if repeat else ["primary"]

    def emdash_bins(self) -> list[list[str]]:
        return [list(b) for b in EMDASH_BINS] if "emdash" in self.suites else []

    def outputs(self) -> dict[str, str]:
        result = {
            "full": json.dumps(self.full),
            "reason": self.reason,
            "integration": json.dumps(
                matrix(self.integration_bins(), integration_bootstrap)
            ),
            "e2e": json.dumps(matrix(self.e2e_bins(), lambda _: "browser")),
            "emdash": json.dumps(matrix(self.emdash_bins(), emdash_bootstrap)),
            "survey_legs": json.dumps(matrix(self.survey_bins(), lambda _: "browser")),
            "recovery": json.dumps(self.recovery_commands()),
            "golden_parts": json.dumps(self.golden_parts()),
            "tier": self.tier,
            CHECKS: json.dumps(self.checks),
        }
        for flag in FLAGS:
            result[flag] = json.dumps(flag in self.suites)
        return result


@dataclass(frozen=True)
class Mapped:
    """What the changed paths select."""

    suites: frozenset[str]
    explanation: tuple[tuple[str, str, tuple[str, ...]], ...]


def map_paths(
    changed: Sequence[str],
    root: Path | None,
    cli_units: frozenset[str] | None = None,
) -> Mapped:
    """Suites per changed path (``RULES``, import graph, API/pins filters,
    required security proofs, recovery owners). ``cli_units``: the leonaid
    functions and command arms the diff touches; None (unknown) counts as an
    operator change."""
    suites: set[str] = set()
    explanation = []
    for path in changed:
        selected, reason = classify(path)
        if selected == everything():
            # Unknown or shared: every non-E2E suite, the smoke leg, and the
            # E2E leaves the import graph maps.
            owners = e2e_owners(path, root)
            selected = everything_but_e2e() | {SMOKE} | e2e(*(owners or ()))
            if not matches(path, SEED_RESET_PATHS):
                selected -= {"integration:seed-reset"}
            if owners is not None:
                reason = (
                    f"{reason}; import graph: {', '.join(sorted(owners)) or 'no leaf'}"
                )
        if matches(path, API_PATHS) and not matches(path, API_EXCLUDED):
            # The live API contract rides in an Integration leg.
            selected = selected | {"api", "integration:api-contract"}
        if "golden" in selected and matches(path, GOLDEN_REPEAT_PATHS):
            selected = selected | {GOLDEN_REPEAT}
        if matches(path, PINS_PATHS):
            selected = selected | {"pins"}
        selected = selected | integration(
            *(
                unit
                for unit, guarded in REQUIRED_PROOFS.items()
                if matches(path, guarded)
            )
        )
        selected = selected | recovery(
            *(c for c, owned in RECOVERY_OWNERS.items() if operator_input(path, owned))
        )
        if path == CLI:
            ops = sorted(u for u in cli_units or () if ops_unit(u))
            if cli_units is None or ops:
                selected = selected | recovery(*CLI_PROOFS)
                reason += f"; operator commands: {', '.join(ops) or 'unknown diff'}"
        suites |= selected
        explanation.append((path, reason, tuple(sorted(selected))))
    if e2e(*E2E_SHARDS) <= suites:
        # Every leaf runs; the smoke leg would only repeat three of them.
        suites.discard(SMOKE)
    return Mapped(frozenset(suites), tuple(explanation))


def select(
    event: str,
    paths: Sequence[str],
    base_ref: str = "",
    schedule: str = "",
    full_ci: bool = False,
    root: Path | None = None,
    post_merge: bool = False,
    cli_units: frozenset[str] | None = None,
) -> Selection:
    """Suites for an event (see the module docstring for the tiers).

    ``base_ref`` is accepted for the workflow's call and ignored: a pull
    request into another branch runs like one into main.

    ``push`` with ``post_merge`` (ci.yml on main) runs no test suite: its
    pull request ran them before the merge (E-072). A ``push`` without it
    (pins.yml) runs the complete suite.
    """
    if event == "push" and post_merge:
        return Selection(
            False,
            "push to main: the pull request ran its suites before the merge; "
            "Build and the stack-free checks only (the nightly run repeats everything)",
            NONE,
            tier="post-merge",
        )
    if event != "pull_request":
        return Selection(
            True,
            f"{event}: complete suite",
            everything(),
            nightly=event in ("schedule", "workflow_dispatch"),
        )
    changed = sorted({p.strip() for p in paths if p.strip()})
    if not changed:
        return Selection(
            True, "pull_request without a readable diff: complete suite", everything()
        )
    mapped = map_paths(changed, root, cli_units)
    if full_ci:
        return Selection(
            True,
            f"pull_request with the {FULL_CI_LABEL} label: complete suite before the merge",
            everything() | {x for x in mapped.suites if x.startswith("recovery:")},
            mapped.explanation,
            tier="full",
        )
    return Selection(
        mapped.suites >= everything(),
        "pull_request: the suites of the changed paths",
        mapped.suites,
        mapped.explanation,
        tier="pr",
    )


def changed_paths(base: str, head: str) -> list[str]:
    # --no-renames reports both sides of a rename: a moved proof still
    # selects the suite that owned its old location.
    return git("diff", "--name-only", "--no-renames", base, head).splitlines()


def leg_estimate(kind: str, names: Sequence[str], seconds: Mapping[str, int]) -> int:
    """Estimated leg runtime: job setup, per-shard stack boot and test time."""
    return (
        LEG_SETUP_SECONDS
        + SHARD_SETUP_SECONDS[kind] * len(names)
        + sum(seconds[name] for name in names)
    )


def load_warnings(selection: Selection) -> list[str]:
    """Legs whose estimated runtime nears their job timeout."""
    warnings = []
    for kind, bins, seconds in (
        ("integration", selection.integration_bins(), INTEGRATION_SECONDS),
        ("e2e", selection.e2e_bins(), E2E_SECONDS),
        ("emdash", selection.emdash_bins(), EMDASH_SECONDS),
        (
            "surveys",
            [b for b in selection.survey_bins() if set(b) <= set(SURVEY_SECONDS)],
            SURVEY_SECONDS,
        ),
    ):
        limit = JOB_TIMEOUT_MINUTES[kind] * 60
        for number, names in enumerate(bins, start=1):
            estimate = leg_estimate(kind, names, seconds)
            if estimate > LOAD_WARNING * limit:
                warnings.append(
                    f"{kind} leg {number} ({', '.join(names)}) is estimated at "
                    f"{estimate} s, over {LOAD_WARNING:.0%} of its {limit} s "
                    "timeout: raise MAX_BINS or split a shard"
                )
    return warnings


def summary(selection: Selection) -> str:
    outputs = selection.outputs()
    lines = [
        "### Suite selection",
        "",
        f"**{selection.reason}**",
        "",
        "| Suite | Selected |",
        "|---|---|",
    ]
    for key, bins in (
        ("integration", selection.integration_bins()),
        ("e2e", selection.e2e_bins()),
        ("emdash", selection.emdash_bins()),
        ("surveys", selection.survey_bins()),
    ):
        jobs = "<br>".join(f"{n}: {', '.join(b)}" for n, b in enumerate(bins, 1))
        lines.append(f"| {key} | {jobs or '—'} |")
    for key in FLAGS:
        lines.append(f"| {key} | `{outputs[key]}` |")
    lines.append(f"| {CHECKS} | `{outputs[CHECKS]}` |")
    lines.append(f"| recovery | `{outputs['recovery']}` |")
    if selection.explanation and not selection.full:
        lines += ["", "| Changed path | Rule | Suites |", "|---|---|---|"]
        for path, reason, suites in selection.explanation[:200]:
            lines.append(f"| `{path}` | {reason} | {', '.join(suites) or '—'} |")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event")
    parser.add_argument(
        "--list",
        choices=("integration", "e2e", "emdash"),
        help="print every shard of a kind (./leonaid test-<kind> without shards)",
    )
    parser.add_argument("--base", help="git base revision for pull_request")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument(
        "--schedule", default="", help="cron of a scheduled run (github.event.schedule)"
    )
    parser.add_argument(
        "--labels",
        default="",
        help=f"pull request labels, comma-separated; {FULL_CI_LABEL} runs the "
        "complete suite",
    )
    parser.add_argument(
        "--base-ref",
        default="",
        help="pull request base branch (ignored; kept for the workflow call)",
    )
    parser.add_argument(
        "--paths-file", help="newline-separated changed paths instead of git diff"
    )
    parser.add_argument(
        "--post-merge",
        action="store_true",
        help="push only: the push to main after a merge; runs no test suite (E-072)",
    )
    parser.add_argument("--explain", action="store_true", help="print per-path rules")
    args = parser.parse_args(argv)
    if args.list:
        kinds = {
            "integration": INTEGRATION_SHARDS,
            "e2e": E2E_SHARDS,
            "emdash": EMDASH_GROUPS,
        }
        print(" ".join(kinds[args.list]))
        return 0
    if not args.event:
        parser.error("--event is required")

    paths: list[str] = []
    cli_units: frozenset[str] | None = None
    # Only a pull request selects by its diff.
    if args.event == "pull_request":
        if args.paths_file:
            paths = Path(args.paths_file).read_text(encoding="utf-8").splitlines()
        elif args.base:
            try:
                paths = changed_paths(args.base, args.head)
            except subprocess.CalledProcessError as error:
                print(
                    f"select-suites: WARNING: git diff failed: {error.stderr}",
                    file=sys.stderr,
                )
                paths = []
            if CLI in paths:
                cli_units = changed_cli_units(args.base, args.head)
    labels = {label.strip() for label in args.labels.split(",") if label.strip()}
    selection = select(
        args.event,
        paths,
        args.base_ref,
        schedule=args.schedule,
        full_ci=FULL_CI_LABEL in labels,
        post_merge=args.post_merge,
        cli_units=cli_units,
    )
    outputs = selection.outputs()
    for warning in load_warnings(selection):
        print(f"::warning title=CI leg near timeout::{warning}")

    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            for key, value in outputs.items():
                handle.write(f"{key}={value}\n")
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as handle:
            handle.write(summary(selection))
    if args.explain:
        for path, reason, suites in selection.explanation:
            print(f"{path}\t{reason}\t{','.join(suites) or '-'}")
    print(json.dumps(outputs, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
