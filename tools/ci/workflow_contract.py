#!/usr/bin/env python3
"""Check the stable, branch-protectable GitHub Actions job contract.

Pull requests run every suite tools/ci/select_suites.py selects for their
changed paths (decision E-072; drafts nothing, the full-ci label
everything); a push to main runs Build and the stack-free checks, the
nightly run and dispatch
run everything. One aggregate gate per workflow is the required check.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.ci import gate as gate_script  # noqa: E402
from tools.ci import select_suites  # noqa: E402
from tools.release import provenance  # noqa: E402

REQUIRED_JOBS = {
    "backup-recovery",
    "build",
    "e2e",
    "emdash-cases",
    "gate",
    "golden-journey",
    "golden-parts",
    "image-runtime",
    "integration-shards",
    "lint",
    "security",
    "select",
    "surveys",
    "survey-gate",
    "unit",
    "vulnerability",
}
# Jobs without own test output: selector, Build, gates, Golden comparison.
NO_EVIDENCE = {"select", "build", "gate", "survey-gate", "golden-journey"}
# Removed pure summary jobs: tools/ci/gate.py already requires every selected
# matrix leg, and each summary cost a runner slot per run.
REMOVED_SUMMARIES = ("integration", "e2e-summary", "emdash-proofs")
# Not part of the CI gate: the gates themselves (survey-gate mirrors the
# CI gate), the edge channel, which publishes right after the Build job on
# main, the attestation of main's images it waits for, and the edge scan
# record attached after the Vulnerability gate.
OUTSIDE_GATE = {
    "gate",
    "api-gate",
    "survey-gate",
    "attest",
    "edge",
    "edge-scan",
    "upgrade-rehearsal",
}
# Permissions that sign artifact attestations; only ci.yml's attest job.
SIGNING = {("id-token", "write"), ("attestations", "write")}
# Jobs that run tools/release/promote.py or build_images.py and so verify
# attestations with gh: (workflow, job).
VERIFYING = {("ci.yml", "build"), ("ci.yml", "edge"), ("release.yml", "release")}

# Editor load race (PR #37) and Caddy body drain (PR #38) were only visible here.
EMDASH_GROUPS = (
    "krapfentaxi-orders",
    "krapfentaxi-deadlines",
    "campaign-edge",
    "static",
)

# Proofs that run nowhere else; dropping a shard silently stops the proof.
INTEGRATION_SHARDS = ("delivery",)
# Module browser proofs; each module's journeys run only in its own leaf.
E2E_SHARDS = (
    "tasks",
    "knowledge",
    "inbox",
    "leitsystem-ui",
    "operations",
    "invoice-flows",
)

# Always-on jobs of ci.yml; the CI gate requires each. Build runs beside the
# selector (on main it writes the shared layer cache), the runtime checks of
# its images right after it; the checks run on every event
# (select_suites.CHECKS).
CHECK_JOBS = ("lint", "unit", "security", "vulnerability")
# Workflows whose push to main runs no test suite (select-suites.yml
# post-merge: the pull request ran them, E-072): runs on main are never
# cancelled, the watchdog reports a red one, and the full-ci label runs the
# complete suite before the merge.
POST_MERGE = ("ci.yml",)
# The ruleset still requires "Survey gate" (decision E-027): ci.yml's job
# survey-gate mirrors the CI gate, which requires the survey shards.
SURVEY_GATE = "survey-gate"

# Workflows whose gate is a required check. Each must run on pull_request
# (never merge_group), must not use path filters and must end in its gate.
GATED_WORKFLOWS = {
    "ci.yml": "CI gate",
    "pins.yml": "Dependency pins gate",
}
# Required without a gate: a single always-running job.
UNGATED_REQUIRED = {"docs.yml": "Bilingual site artifact"}
# Scheduled re-pin of moved image tags (tools/pins/image_digests.py).
PIN_DRIFT = "pin-drift.yml"
# Scheduled workflows that open a pull request with GITHUB_TOKEN.
PR_BOTS = ("pin-drift.yml",)
PIN_DRIFT_PERMISSIONS = {
    ("actions", "write"),
    ("contents", "write"),
    ("pull-requests", "write"),
}
# Scheduled runs on main have no pull request that shows their result; the
# watchdog keeps an issue open while one is red or overdue. docs.yml has its
# own publication watchdog.
NIGHTLY_WATCHDOG = "nightly-watchdog.yml"
OWN_WATCHDOG = {"docs.yml", "docs-watchdog.yml", NIGHTLY_WATCHDOG}
# Image digests (not action SHAs) in a workflow; GITHUB_TOKEN cannot rewrite it.
DIGEST_PIN = re.compile(r"[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}")

# The only commands tools/ci/retry-infra.sh may wrap; tests are never retried.
RETRYABLE = re.compile(
    r"tools/ci/retry-infra\.sh (?:\./leonaid bootstrap|sh tools/ci/bootstrap-prefetch\.sh"
    r" (?:toolchains|seed|browser|survey|journey|emdash|pilot|release-(?:upgrade|failure|rollback)|\"\$1\"|\"\$BOOTSTRAP_PROFILE\")"
    r"|docker pull \"\$[A-Z_]+\"|gh workflow run \"\$workflow\")"
)
# Small AWS-hosted runners start with about 14 GB free disk; every job that
# builds or loads LeonAid images must free about 18 GB first. Jobs using the
# build cache need it unless listed as light (one or two small images).
FREE_DISK_LIGHT = {("pins.yml", "sbom")}
# Composite-action steps whose failure is retried once by the next steps.
FIRST_ATTEMPTS = {
    ".github/actions/build-cache/action.yml": "bake",
    ".github/actions/test-fixture/action.yml": "restore",
}

# Static gates the "Lint and types" job must run (tools/ci/lint-types.sh);
# ./leonaid check alone never runs in CI.
STATIC_GATES = (
    "conflict_markers_test.py",
    "conflict_markers.py",
    "axe_helper_test.py",
    "axe_helper.py",
    "legacy_ui_test.py",
    "legacy_ui.py",
    "base_path_literals_test.py",
    "base_path_literals.py",
    "core_oneoff_user_test.py",
    "core_oneoff_user.py",
    "select_suites_test.py",
    "gate_test.py",
)

JOB_HEADER = re.compile(r"(?m)^  ([a-z0-9-]+):\n")


def job_block(text: str, job: str) -> str:
    marker = f"\n  {job}:\n"
    start = text.find(marker)
    if start < 0:
        return ""
    start += 1
    following = JOB_HEADER.search(text, start + len(marker) - 1)
    return text[start : following.start() if following else len(text)]


def jobs_of(text: str) -> list[str]:
    body = text[text.find("\njobs:\n") :]
    return JOB_HEADER.findall(body)


def needs_of(block: str) -> set[str]:
    inline = re.search(r"(?m)^    needs: \[([^\]]*)\]$", block)
    if inline:
        return {item.strip() for item in inline.group(1).split(",") if item.strip()}
    single = re.search(r"(?m)^    needs: ([a-z0-9-]+)$", block)
    if single:
        return {single.group(1)}
    listed = re.search(r"(?m)^    needs:\n((?:      - [a-z0-9-]+\n)+)", block)
    if listed:
        return set(re.findall(r"- ([a-z0-9-]+)", listed.group(1)))
    return set()


def triggers(text: str) -> str:
    start = text.find("\non:\n")
    end = text.find("\npermissions:", start)
    return text[start:end] if start >= 0 else ""


def check(path: Path) -> list[str]:
    """Contract of ci.yml (the text-mutation tests target this file)."""
    text = path.read_text(encoding="utf-8")
    problems: list[str] = []
    for job in sorted(REQUIRED_JOBS):
        if f"\n  {job}:\n" not in text:
            problems.append(f"Job missing: {job}")
    # Summaries have no test output; their matrix legs publish evidence.
    # Plus the upgrade rehearsal's evidence; the edge job's release files are
    # one more upload, a hand-over made only when edge published them.
    evidence_jobs = len(REQUIRED_JOBS - NO_EVIDENCE) + 1
    if text.count("actions/upload-artifact@") < evidence_jobs + 1:
        problems.append("Not every job publishes evidence artifacts.")
    if text.count("if: always()") < evidence_jobs:
        problems.append("Not every artifact upload also runs after failures.")
    if "tools/ci/run-job.sh" not in text:
        problems.append("Shared log/sanitizing wrapper is missing.")
    if "./leonaid test-integration" not in text or "./leonaid test-e2e" not in text:
        problems.append("Integration/E2E do not use the local test paths.")
    if "services:" in text:
        problems.append("Workflow must not define services that differ from Compose.")
    for summary in REMOVED_SUMMARIES:
        if f"\n  {summary}:\n" in text:
            problems.append(
                f"Summary job {summary} duplicates the CI gate and costs a runner."
            )
    problems.extend(check_summary(text, "golden-journey", "golden-parts", "Golden"))
    shards = job_block(text, "integration-shards")
    if "bin: ${{ fromJSON(needs.select.outputs.integration) }}" not in shards:
        problems.append("Integration shards must come from the suite selector.")
    if "./leonaid test-integration $SHARDS" not in shards:
        problems.append("Integration bins must run every shard of the bin.")
    for shard in INTEGRATION_SHARDS:
        if shard not in select_suites.INTEGRATION_SHARDS:
            problems.append(f"Integration shard missing: {shard}")
    leaves = job_block(text, "e2e")
    if "bin: ${{ fromJSON(needs.select.outputs.e2e) }}" not in leaves:
        problems.append("E2E leaves must come from the suite selector.")
    if "./leonaid test-e2e $SHARDS" not in leaves:
        problems.append("E2E bins must run every leaf of the bin.")
    for shard in E2E_SHARDS:
        if shard not in select_suites.E2E_SHARDS:
            problems.append(f"E2E shard missing: {shard}")
    for job, key in (
        ("integration-shards", "integration"),
        ("e2e", "e2e"),
        ("emdash-cases", "emdash"),
        ("golden-parts", "golden"),
    ):
        block = job_block(text, job)
        found = re.search(r"(?m)^    if: (.*)$", block)
        condition = found.group(1) if found else ""
        if "select" not in needs_of(block) or not re.search(
            rf"needs\.select\.outputs\.{re.escape(key)} (?:!= '\[\]'|== 'true')",
            condition,
        ):
            problems.append(f"{job} must depend on the suite selector output {key}.")
        if "needs.select.result == 'success'" not in condition:
            problems.append(f"{job} must not run when the suite selector failed.")
    if "bin: ${{ fromJSON(needs.select.outputs.survey_legs) }}" not in job_block(
        text, "surveys"
    ) or "./leonaid test-surveys $SHARDS" not in job_block(text, "surveys"):
        problems.append(
            "Survey legs must come from the suite selector and run every shard."
        )
    recovery = job_block(text, "backup-recovery")
    if (
        "command: ${{ fromJSON(needs.select.outputs.recovery) }}" not in recovery
        or "needs.select.outputs.recovery != '[]'" not in recovery
        or "--selectable backup-recovery=recovery" not in job_block(text, "gate")
    ):
        problems.append(
            "Recovery commands must come from the suite selector, and the CI "
            "gate must require the selected ones."
        )
    for job, kind in (
        ("integration-shards", "integration"),
        ("e2e", "e2e"),
        ("emdash-cases", "emdash"),
        ("surveys", "surveys"),
    ):
        block = job_block(text, job)
        timeout = re.search(r"(?m)^    timeout-minutes: (\d+)$", block)
        if (
            not timeout
            or int(timeout.group(1)) != select_suites.JOB_TIMEOUT_MINUTES[kind]
        ):
            problems.append(
                f"{job}: timeout-minutes must equal select_suites.JOB_TIMEOUT_MINUTES"
                f"[{kind!r}] (the selector's load warning uses it)."
            )
        step = re.search(r'(?m)^      LEONAID_CI_STEP_SECONDS: "(\d+)"$', block)
        if (
            not step
            or not timeout
            or int(step.group(1)) > int(timeout.group(1)) * 60 - 120
        ):
            problems.append(
                f"{job}: LEONAID_CI_STEP_SECONDS must stop the suite at least 2 "
                "minutes before timeout-minutes, so evidence is still uploaded."
            )
        name = re.search(r"(?m)^    name: (.*)$", block)
        if not name or "matrix.bin.id" not in name.group(1) or "title" in name.group(1):
            problems.append(
                f"{job}: the leg name must be stable (bin id/count), shards go to the summary."
            )
    build = job_block(text, "build")
    if needs_of(build) or (
        "\n    if: github.event.pull_request.draft != true\n" not in build
    ):
        problems.append(
            "build must run on every event (drafts excepted) without waiting "
            "for another job: every test job waits for it."
        )
    runtime = job_block(text, "image-runtime")
    if (
        needs_of(runtime) != {"build"}
        or "\n    if: " in runtime
        or "run: bash tools/ci/run-job.sh build bash tools/ci/build.sh\n" not in runtime
    ):
        problems.append(
            "image-runtime must check the pushed images after every Build job."
        )
    gate = job_block(text, "gate")
    for job in CHECK_JOBS:
        block = job_block(text, job)
        found = re.search(r"(?m)^    if: (.*)$", block)
        condition = found.group(1) if found else ""
        if (
            "select" not in needs_of(block)
            or "needs.select.result == 'success'" not in condition
            or f"needs.select.outputs.{select_suites.CHECKS} == 'true'" not in condition
            or f"--selectable {job}={select_suites.CHECKS}" not in gate
        ):
            problems.append(
                f"{job} must run whenever the selector succeeded and selected "
                "the checks, and the CI gate must require it as selectable."
            )
    if (
        "write: ${{ github.ref == 'refs/heads/main' && github.event_name != "
        "'pull_request' && 'true' || 'false' }}"
        not in build
        or len(re.findall(r"(?<!over)write: ", text))
        != len(re.findall(r"(?<!over)write: ", build))
    ):
        problems.append(
            "ci.yml: only the Build job of runs on main may write the shared cache."
        )
    for job in jobs_of(text):
        block = job_block(text, job)
        if (
            job != "build"
            and "uses: ./.github/actions/build-cache" in block
            and "images: ${{ needs.build.outputs.images }}" not in block
        ):
            problems.append(
                f"ci.yml: {job} must use the images the Build job pushed, not rebuild them."
            )
    problems.extend(check_emdash(text))
    problems.extend(check_edge(text))
    problems.extend(check_tiers(text, "ci.yml"))
    problems.extend(check_drafts(text, "ci.yml"))
    problems.extend(check_gate(text, "ci.yml"))
    problems.extend(check_retries(text, "ci.yml"))
    problems.extend(check_free_disk(text, "ci.yml"))
    problems.extend(check_nightly(text))
    problems.extend(check_post_merge(text, "ci.yml"))
    return problems


def check_edge(text: str) -> list[str]:
    """Edge is an early-warning build: published right after the Build job.

    It never waits for the checks or the CI gate (decision 2026-12-18), never
    publishes after a failed or cancelled Build, never moves backwards, and
    the scan record of exactly its digests follows it for release.yml.
    """
    problems: list[str] = []
    edge = job_block(text, "edge")
    found = re.search(r"(?m)^    if: (.*)$", edge)
    condition = found.group(1) if found else ""
    if needs_of(edge) != {"build", "image-runtime", "attest"} or "needs.gate" in edge:
        problems.append(
            "ci.yml: edge must need only the Build, image-runtime and attest "
            "jobs; it does not wait for the checks or the CI gate."
        )
    for part in (
        "!cancelled()",
        "github.event_name == 'push'",
        "github.ref == 'refs/heads/main'",
        "needs.build.result == 'success'",
        "needs.image-runtime.result == 'success'",
        "(needs.attest.result == 'success' || needs.attest.result == 'skipped')",
    ):
        if part not in condition:
            problems.append(f"ci.yml: edge must run only with {part}.")
    if (
        "      group: leonaid-edge\n      cancel-in-progress: false\n" not in edge
        or edge.count('git/ref/heads/main" --jq .object.sha') < 2
    ):
        problems.append(
            "ci.yml: edge must run one at a time and check main's tip before "
            "promoting and before publishing (never move edge backwards)."
        )
    scan = job_block(text, "edge-scan")
    found = re.search(r"(?m)^    if: (.*)$", scan)
    condition = found.group(1) if found else ""
    if (
        needs_of(scan) != {"edge", "vulnerability"}
        or "needs.edge.result == 'success'" not in condition
        or 'git/ref/tags/edge" --jq .object.sha' not in scan
        or "vulnerability-scan.json" not in scan
    ):
        problems.append(
            "ci.yml: edge-scan must attach the Vulnerability gate's scan record "
            "after edge, only while the edge tag is this commit."
        )
    rehearsal = job_block(text, "upgrade-rehearsal")
    found = re.search(r"(?m)^    if: (.*)$", rehearsal)
    condition = found.group(1) if found else ""
    if (
        needs_of(rehearsal) != {"edge"}
        or "needs.edge.outputs.published == 'true'" not in condition
        or '--target-files "$RUNNER_TEMP/edge-release-files"' not in rehearsal
        or '--require-commit "$GITHUB_SHA"' not in rehearsal
    ):
        problems.append(
            "ci.yml: upgrade-rehearsal must upgrade to the release files this "
            "push's edge job published, and only after it published them."
        )
    vulnerability = job_block(text, "vulnerability")
    for variable in ("LEONAID_REQUIRE_PREBUILT", "LEONAID_SCAN_RECORD"):
        if (
            f"      {variable}: ${{{{ github.event_name == 'push' && '1' || '' }}}}\n"
            not in vulnerability
        ):
            problems.append(
                f"ci.yml: the Vulnerability gate must set {variable}=1 on a push "
                "to main (the scan record names exactly the scanned digests)."
            )
    return problems


def check_release(text: str) -> list[str]:
    """A release needs the CI gate of its commit and a full scan of its digests.

    Edge no longer waits for the checks, so release.yml asks for the CI gate
    itself. The full vulnerability gate runs unless a passed scan record of
    the same tree and digests younger than 24 hours exists, and the promotion
    accepts only the resolved (scanned) digests.
    """
    problems: list[str] = []
    if (
        "check-runs?check_name=CI%20gate" not in text
        or '"completed success") echo "release: the CI gate of $REVISION is green" ;;'
        not in text
        or "      checks: read\n" not in text
    ):
        problems.append(
            "release.yml: the release must require a successful CI gate on its commit."
        )
    if (
        "check-runs?check_name=Upgrade%20rehearsal" not in text
        or '"completed success") echo "release: the upgrade rehearsal of $REVISION is green" ;;'
        not in text
    ):
        problems.append(
            "release.yml: the release must require a successful upgrade rehearsal "
            "on its commit."
        )
    if (
        "python3 tools/security/scan_record.py check" not in text
        or "--max-age-hours 24 &&" not in text
        or "vuln_policy.py check /workspace" not in text
    ):
        problems.append(
            "release.yml: a reused scan record must be checked (same tree and "
            "digests, passed, at most 24 hours old, waivers valid today)."
        )
    gate = re.search(
        r"(?m)^      - name: Run the full HIGH/CRITICAL vulnerability gate on these digests\n"
        r"        if: steps\.record\.outputs\.reuse != 'true'\n"
        r"(?:        .*\n)*?"
        r"        run: bash tools/ci/run-job\.sh vulnerability sh tools/security/vulnerability-scan\.sh\n",
        text,
    )
    if not gate or 'LEONAID_REQUIRE_PREBUILT: "1"' not in gate.group(0):
        problems.append(
            "release.yml: without a reusable record the full vulnerability gate "
            "must run on exactly the resolved digests."
        )
    if '--expect "$OUT/scanned-images.txt"' not in text:
        problems.append(
            "release.yml: the promotion must refuse digests other than the scanned ones."
        )
    return problems


def job_permissions(block: str) -> set[tuple[str, str]]:
    found = re.search(r"(?m)^    permissions:\n((?:      .*\n)+)", block)
    if not found:
        return set()
    return set(re.findall(r"(?m)^      ([a-z-]+): ([a-z]+)$", found.group(1)))


def check_attestations(workflows: Path) -> list[str]:
    """Only main's images carry the attestation edge and release require.

    The attest job of ci.yml is the only job that may sign (id-token: write
    in ci.yml, attestations: write anywhere); it runs only on main after
    the Build job, signs the predicate the Build job wrote, with the
    predicate type tools/release/provenance.py verifies, through
    actions/attest pinned by commit SHA. Every job that verifies has
    attestations: read and a GH_TOKEN for gh.
    """
    problems: list[str] = []
    for path in sorted(workflows.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        # verify() pins the signer to ci.yml, so another workflow's OIDC
        # token (docs.yml deploys Pages with it) signs nothing that counts;
        # it must still not store attestations.
        signing = SIGNING if path.name == "ci.yml" else {("attestations", "write")}
        top = re.search(r"(?m)^permissions:\n((?:  .*\n|#.*\n)+)", text)
        if top and signing & set(
            re.findall(r"(?m)^  ([a-z-]+): ([a-z]+)$", top.group(1))
        ):
            problems.append(
                f"{path.name}: signing permissions only in ci.yml's attest job."
            )
        for job in jobs_of(text):
            if (path.name, job) == ("ci.yml", "attest"):
                continue
            if signing & job_permissions(job_block(text, job)):
                problems.append(
                    f"{path.name}: job {job} must not hold "
                    + " or ".join(
                        f"{scope}: {level}" for scope, level in sorted(signing)
                    )
                    + "; only ci.yml's attest job signs."
                )
    ci = (workflows / "ci.yml").read_text(encoding="utf-8")
    attest = job_block(ci, "attest")
    found = re.search(r"(?m)^    if: (.*)$", attest)
    condition = found.group(1) if found else ""
    if (
        needs_of(attest) != {"build", "image-runtime"}
        or job_permissions(attest) != SIGNING
        or "github.event_name != 'pull_request'" not in condition
        or "github.ref == 'refs/heads/main'" not in condition
        or "always()" in condition
        or "cancelled()" in condition
        or not re.search(r"(?m)^        uses: actions/attest@[0-9a-f]{40} # v", attest)
        or f"          predicate-type: {provenance.PREDICATE_TYPE}\n" not in attest
        or "          predicate: ${{ needs.build.outputs.attest }}\n" not in attest
        or "attest: ${{ steps.images.outputs.attest }}" not in job_block(ci, "build")
    ):
        problems.append(
            "ci.yml: the attest job must run only on main after a successful "
            "Build and its image-runtime checks, hold exactly id-token: write and attestations: write, and "
            "sign the Build job's predicate with actions/attest (pinned by SHA) "
            "as " + provenance.PREDICATE_TYPE + "."
        )
    action = (workflows.parent / "actions/build-cache/action.yml").read_text(
        encoding="utf-8"
    )
    for name, job in sorted(VERIFYING):
        block = job_block((workflows / name).read_text(encoding="utf-8"), job)
        steps = block.split("\n      - ")[1:]
        if job == "build":
            # The build-cache action runs tools/ci/bake.sh in these steps.
            steps = action.split("\n    - ")[1:]
        verifying = [
            step
            for step in steps
            if re.search(r"promote\.py|release-files\.sh|tools/ci/bake\.sh push", step)
        ]
        if (
            ("attestations", "read") not in job_permissions(block)
            or not verifying
            or not all("GH_TOKEN:" in step for step in verifying)
        ):
            problems.append(
                f"{name}: job {job} verifies attestations and needs "
                "attestations: read and GH_TOKEN."
            )
    return problems


def check_free_disk(text: str, name: str) -> list[str]:
    """Image jobs start freeing disk before preparing images, wait before use."""
    problems: list[str] = []
    for job in jobs_of(text):
        block = job_block(text, job)
        cache = block.find("uses: ./.github/actions/build-cache")
        if cache < 0 or (name, job) in FREE_DISK_LIGHT:
            continue
        start = block.find("run: sh tools/ci/free-runner-disk.sh start")
        finish = block.find("run: sh tools/ci/free-runner-disk.sh wait")
        prepared = max(cache, block.find("uses: ./.github/actions/test-fixture"))
        suites = [
            index
            for index in (
                block.find("tools/ci/run-job.sh"),
                block.find("./leonaid test-"),
            )
            if index >= 0
        ]
        if not (
            0 <= start
            and (cache < 0 or start < cache)
            and prepared < finish
            and (not suites or finish < min(suites))
        ):
            problems.append(
                f"{name}: job {job} must free runner disk: free-runner-disk.sh "
                "start before image preparation, wait before its suite."
            )
    return problems


def check_summary(text: str, job: str, leaves: str, label: str) -> list[str]:
    """A summary passes only for success, or for a skip the selector ordered."""
    block = job_block(text, job)
    problems: list[str] = []
    for required in (
        f"needs: [select, {leaves}]",
        "if: ${{ !cancelled()",
        f"needs.{leaves}.result",
        'test "$SELECT" = success',
        'test "$RESULT" = success',
        'else test "$RESULT" = skipped',
    ):
        if required not in block:
            problems.append(f"{label} summary check must require all selected jobs.")
            break
    return problems


def check_emdash(text: str) -> list[str]:
    """EmDash regressions surfaced only in these proofs; keep them gating."""
    problems: list[str] = []
    cases = job_block(text, "emdash-cases")
    binned = [group for bin_ in select_suites.EMDASH_BINS for group in bin_]
    for group in EMDASH_GROUPS:
        if group not in select_suites.EMDASH_GROUPS:
            problems.append(f"EmDash proof group missing: {group}")
        if binned.count(group) != 1:
            problems.append(f"EmDash proof group {group} must be in exactly one bin.")
    if "bin: ${{ fromJSON(needs.select.outputs.emdash) }}" not in cases:
        problems.append("EmDash proof groups must come from the suite selector.")
    if (
        "./leonaid test-emdash $EMDASH_GROUPS" not in cases
        or "tools/ci/run-job.sh" not in cases
    ):
        problems.append("EmDash proofs do not run through ./leonaid test-emdash.")
    if "continue-on-error" in cases or re.search(
        r"(?i)retry", cases.replace("tools/ci/retry-infra.sh", "")
    ):
        problems.append("EmDash proofs must not retry or ignore failures.")
    return problems


DRAFT = "github.event.pull_request.draft != true"
# Only events that change what is tested start a run: no mirror runs, so no
# hold, no refresh and no title-edit concurrency group (E-024/E-025).
PR_TYPES = frozenset({"opened", "reopened", "synchronize", "ready_for_review"})
# Environment the gate step hands to tools/ci/gate.py: drafts fail.
GATE_CONTEXT = (
    "DRAFT: ${{ github.event.pull_request.draft == true }}",
    "BASE_REF: ${{ github.base_ref }}",
)
FULL_CI = select_suites.FULL_CI_LABEL


def pull_request_types(on: str) -> set[str]:
    """Activity types of the pull_request trigger, inline or block list."""
    found = re.search(r"\n  pull_request:\n((?:    .*\n|      .*\n)*)", on + "\n")
    if not found:
        return set()
    body = found.group(1)
    types = re.search(r"(?ms)^    types:(.*?)(?=^    [a-z_-]+:|\Z)", body)
    if not types:
        return set()
    text = re.sub(r"(?m)#.*$", "", types.group(1))
    return set(re.findall(r"[a-z_]+", text))


def check_drafts(text: str, name: str) -> list[str]:
    """Pull requests run on exactly PR_TYPES; drafts run no suite.

    Every job without a `needs` (and every always()/!cancelled() job that
    does not wait for a successful selector) must skip drafts. The gate runs
    anyway and fails a draft (tools/ci/gate.py).
    """
    problems: list[str] = []
    if pull_request_types(triggers(text)) != PR_TYPES:
        problems.append(
            f"{name}: pull_request must list exactly opened, reopened, "
            "synchronize and ready_for_review."
        )
    if "-mirror-" in text or "hold_gate" in text:
        problems.append(f"{name}: no mirror runs and no hold job.")
    gated = name in GATED_WORKFLOWS
    labelled = name in POST_MERGE
    for job in jobs_of(text):
        block = job_block(text, job)
        if job == SURVEY_GATE:
            continue
        if gated and job == "gate":
            context = GATE_CONTEXT + (('FULL_CI_GATE: "true"',) if labelled else ())
            if "permissions:" not in block or not all(
                item in block for item in context
            ):
                problems.append(
                    f"{name}: the gate must hand the draft context to gate.py."
                )
            continue
        condition = re.search(r"(?m)^    if: (.*)$", block)
        needs = needs_of(block)
        always = condition is not None and (
            "always()" in condition.group(1) or "!cancelled()" in condition.group(1)
        )
        runs_on_pr = condition is None or not re.search(
            r"github\.event_name == 'schedule'|github\.event\.schedule == "
            r"|github\.event_name == 'push'|needs: build",
            condition.group(1),
        )
        if not ((not needs or always) and runs_on_pr):
            continue
        if (
            needs
            and always
            and condition is not None
            and (
                "needs.select.result == 'success'" in condition.group(1)
                or "tools/ci/gate.py" in block
            )
        ):
            continue
        if not gated and "if: github.event.pull_request.draft == true" in block:
            # A single required job (docs.yml) fails a draft at once.
            continue
        if condition is None or DRAFT not in condition.group(1):
            problems.append(f"{name}: job {job} must not run for a draft.")
    return problems


def check_tiers(text: str, name: str) -> list[str]:
    problems: list[str] = []
    on = triggers(text)
    if "\n  pull_request:" not in on:
        problems.append(f"{name}: must run on pull_request.")
    # GitHub's merge queue is not available for a personal-account repository.
    if "\n  merge_group:" in on:
        problems.append(f"{name}: merge_group is dead here (no merge queue).")
    if "paths:" in on or "paths-ignore:" in on:
        problems.append(f"{name}: required CI must not use path filters.")
    if name in GATED_WORKFLOWS:
        select = job_block(text, "select")
        if "uses: ./.github/workflows/select-suites.yml" not in select:
            problems.append(f"{name}: the select job must use select-suites.yml.")
    return problems


def check_gate(text: str, name: str) -> list[str]:
    problems: list[str] = []
    block = job_block(text, "gate")
    title = GATED_WORKFLOWS[name]
    if f"    name: {title}\n" not in block:
        problems.append(f"{name}: aggregate gate '{title}' missing.")
        return problems
    if "    if: ${{ always()" not in block:
        problems.append(f"{name}: the gate must run after failures (always()).")
    if (
        "python3 tools/ci/gate.py" not in block
        or "NEEDS: ${{ toJSON(needs) }}" not in block
    ):
        problems.append(
            f"{name}: the gate must evaluate every need with tools/ci/gate.py."
        )
    missing = set(jobs_of(text)) - OUTSIDE_GATE - needs_of(block)
    if missing:
        problems.append(
            f"{name}: the gate does not require: {', '.join(sorted(missing))}"
        )
    if name == "ci.yml":
        alias = job_block(text, SURVEY_GATE)
        if (
            "    name: Survey gate\n" not in alias
            or "    needs: gate\n" not in alias
            or "    if: ${{ always()" not in alias
            or 'run: test "$RESULT" = success' not in alias
        ):
            problems.append(
                "ci.yml: the required 'Survey gate' must mirror the CI gate "
                "(job survey-gate, needs: gate)."
            )
    return problems


def check_retries(text: str, name: str) -> list[str]:
    problems: list[str] = []
    if "continue-on-error" in text:
        problems.append(f"{name}: continue-on-error hides failures.")
    for line in text.splitlines():
        if re.search(r"(?i)retry", line) and not line.lstrip().startswith("#"):
            if not RETRYABLE.search(line):
                problems.append(
                    f"{name}: only infrastructure commands may be retried: {line.strip()}"
                )
    return problems


NIGHTLY_CRON = '"7 3 * * *"'


def check_nightly(text: str) -> list[str]:
    """One schedule: the nightly complete run.

    The former 3-hourly run is replaced by the post-merge runs; another
    schedule would compete with pull requests for the 20 runners.
    """
    problems: list[str] = []
    on = triggers(text)
    if not re.search(r"\n  schedule:\n    - cron: ", on) or NIGHTLY_CRON not in on:
        problems.append("ci.yml: nightly complete run (schedule) missing.")
    if len(re.findall(r"(?m)^    - cron: ", on)) != 1:
        problems.append(
            "ci.yml: the nightly run is the only schedule; pull requests prove "
            "their changes before the merge."
        )
    return problems


def check_post_merge(text: str, name: str) -> list[str]:
    """Every push to main runs (Build, selector); only PR runs are cancelled."""
    problems: list[str] = []
    on = triggers(text)
    push = re.search(r"\n  push:\n    branches:\n((?:      - .*\n)+)", on + "\n")
    if not push or not re.search(r"(?m)^      - main$", push.group(1)):
        problems.append(
            f"{name}: every push to main must run (Build writes the cache)."
        )
    cancel = re.search(r"(?m)^  cancel-in-progress: (.*)$", text)
    if not cancel or cancel.group(1) != "${{ github.event_name == 'pull_request' }}":
        problems.append(
            f"{name}: only pull-request runs may be cancelled; every post-merge "
            "run must finish (E-019)."
        )
    select = job_block(text, "select")
    if (
        "post-merge: true" not in select
        or "uses: ./.github/workflows/select-suites.yml" not in select
    ):
        problems.append(
            f"{name}: a push to main must run no test suite "
            "(select-suites.yml post-merge: true)."
        )
    return problems


# Reusable workflows that call the Actions API: a called workflow's own
# top-level permissions cap what its caller grants.
ACTIONS_READ = ("test-fixture.yml",)


def check_actions_read(root: Path) -> list[str]:
    problems: list[str] = []
    for name in ACTIONS_READ:
        text = (root / ".github/workflows" / name).read_text(encoding="utf-8")
        permissions = re.search(r"(?m)^permissions:\n((?:  .*\n|#.*\n)+)", text)
        granted = (
            set(re.findall(r"(?m)^  ([a-z-]+): ([a-z]+)$", permissions.group(1)))
            if permissions
            else set()
        )
        if ("actions", "read") not in granted:
            problems.append(
                f"{name}: top-level permissions need actions: read (the API "
                "lookups would only work for a public repository)."
            )
    return problems


def check_first_attempts(root: Path) -> list[str]:
    problems: list[str] = []
    for relative, step in FIRST_ATTEMPTS.items():
        text = (root / relative).read_text(encoding="utf-8")
        if (
            text.count("continue-on-error: true") != 1
            or f"id: {step}\n      continue-on-error: true" not in text
        ):
            problems.append(
                f"{relative}: only the '{step}' first attempt may continue on error."
            )
        if text.count(f"if: steps.{step}.outcome == 'failure'") < 2:
            problems.append(
                f"{relative}: a failed '{step}' first attempt must be retried once."
            )
    return problems


def check_static_gates(root: Path) -> list[str]:
    text = (root / "tools/ci/lint-types.sh").read_text(encoding="utf-8")
    return [
        f"tools/ci/lint-types.sh must run tools/ci/{gate}."
        for gate in STATIC_GATES
        if not re.search(rf"python /workspace/tools/ci/{re.escape(gate)}(\s|$)", text)
    ]


def check_pin_drift(root: Path) -> list[str]:
    """The re-pin PR must get every required check, and must be pushable.

    Pushes and PRs made with GITHUB_TOKEN start no workflows, so pin-drift.yml
    dispatches each required workflow on its branch. GITHUB_TOKEN also cannot
    change workflow files, so no workflow may carry a digest of its own.
    """
    workflows = root / ".github/workflows"
    problems: list[str] = []
    for bot in PR_BOTS:
        problems.extend(check_pr_bot(workflows, bot))
    for path in sorted(workflows.glob("*.y*ml")):
        if DIGEST_PIN.search(path.read_text(encoding="utf-8")):
            problems.append(
                f"{path.name}: read images from infra/locks/images.env; a digest "
                "in a workflow blocks the automatic re-pin."
            )
    return problems


def check_pr_bot(workflows: Path, bot: str) -> list[str]:
    """One GITHUB_TOKEN pull-request bot: exact permissions, dispatches."""
    text = (workflows / bot).read_text(encoding="utf-8")
    problems: list[str] = []
    permissions = re.search(r"(?m)^permissions:\n((?:  .*\n|#.*\n)+)", text)
    granted = (
        set(re.findall(r"(?m)^  ([a-z-]+): ([a-z]+)$", permissions.group(1)))
        if permissions
        else set()
    )
    if granted != PIN_DRIFT_PERMISSIONS:
        problems.append(
            f"{bot}: permissions must be exactly "
            + ", ".join(
                f"{scope}: {level}" for scope, level in sorted(PIN_DRIFT_PERMISSIONS)
            )
        )
    if "GH_TOKEN: ${{ github.token }}" not in text or "secrets." in text:
        problems.append(f"{bot}: must use GITHUB_TOKEN and no other secret.")
    dispatch = re.search(
        r"for workflow in ([^;\n]+); do\n(?:(?!\s+done\n).*\n)*?"
        r"\s+sh tools/ci/retry-infra\.sh gh workflow run \"\$workflow\" ",
        text,
    )
    dispatched = set(dispatch.group(1).split()) if dispatch else set()
    required = set(GATED_WORKFLOWS) | set(UNGATED_REQUIRED)
    if dispatched != required:
        problems.append(
            f"{bot}: must dispatch exactly the required workflows "
            f"{', '.join(sorted(required))}; dispatches {', '.join(sorted(dispatched)) or 'none'}"
        )
    for name in sorted(required):
        if "\n  workflow_dispatch:" not in triggers(
            (workflows / name).read_text(encoding="utf-8")
        ):
            problems.append(f"{name}: needs workflow_dispatch for the re-pin PR.")
    return problems


def workflow_name(text: str) -> str:
    match = re.search(r"(?m)^name: (.+)$", text)
    return match.group(1).strip() if match else ""


def check_nightly_watchdog(root: Path) -> list[str]:
    """Every scheduled workflow must alert when its scheduled run fails."""
    workflows = root / ".github/workflows"
    path = workflows / NIGHTLY_WATCHDOG
    if not path.exists():
        return [f"{NIGHTLY_WATCHDOG}: scheduled failures must open an issue."]
    text = path.read_text(encoding="utf-8")
    problems: list[str] = []
    permissions = re.search(r"(?m)^permissions:\n((?:  .*\n|#.*\n)+)", text)
    granted = (
        set(re.findall(r"(?m)^  ([a-z-]+): ([a-z]+)$", permissions.group(1)))
        if permissions
        else set()
    )
    if granted != {("actions", "read"), ("issues", "write")}:
        problems.append(
            f"{NIGHTLY_WATCHDOG}: permissions must be exactly actions: read, issues: write"
        )
    if "GH_TOKEN: ${{ github.token }}" not in text or "secrets." in text:
        problems.append(
            f"{NIGHTLY_WATCHDOG}: must use GITHUB_TOKEN and no other secret."
        )
    if not re.search(r"\n  schedule:\n    - cron: ", triggers(text)):
        problems.append(
            f"{NIGHTLY_WATCHDOG}: must also run on a schedule (overdue runs)."
        )
    listened = re.search(r"(?ms)^    workflows:\s*\[([^\]]*)\]$", text)
    names = (
        {item.strip() for item in listened.group(1).split(",")} if listened else set()
    )
    watched = re.search(r'(?m)^      WATCHED: "([^"]*)"$', text)
    # Scheduled entries only: a post-merge entry (file:push) does not watch
    # the workflow's schedule.
    files = (
        {
            entry.split(":", 1)[0]
            for entry in watched.group(1).split()
            if not entry.endswith(":push")
        }
        if watched
        else set()
    )
    # A workflow with several schedules runs different checks per cron; a
    # green frequent run must not hide a red nightly one. Each such workflow
    # needs a run name for its nightly cron and a title-tracked entry.
    entries = watched.group(1).split() if watched else []
    monitor = job_block(text, "monitor")
    for name in POST_MERGE:
        if f"{name}:push" not in entries:
            problems.append(
                f"{NIGHTLY_WATCHDOG}: must report a red post-merge run of {name} "
                f"({name}:push)."
            )
    if "github.event.workflow_run.event == 'push'" not in monitor:
        problems.append(
            f"{NIGHTLY_WATCHDOG}: must react to completed post-merge runs (push)."
        )
    for candidate in sorted(workflows.glob("*.yml")):
        candidate_text = candidate.read_text(encoding="utf-8")
        if candidate.name in OWN_WATCHDOG:
            continue
        crons = re.findall(r'(?m)^    - cron: "([^"]+)"$', triggers(candidate_text))
        if len(crons) < 2:
            continue
        run_name = re.search(r"(?m)^run-name: (.*)$", candidate_text)
        if not run_name or "nightly" not in run_name.group(1):
            problems.append(
                f"{candidate.name}: several schedules need a run-name marking the nightly run."
            )
        if f"{candidate.name}:30:nightly" not in entries:
            problems.append(
                f"{NIGHTLY_WATCHDOG}: must track {candidate.name}'s nightly run "
                f"({candidate.name}:30:nightly)."
            )
    for candidate in sorted(workflows.glob("*.yml")):
        if candidate.name in OWN_WATCHDOG:
            continue
        candidate_text = candidate.read_text(encoding="utf-8")
        if not re.search(r"\n  schedule:\n    - cron: ", triggers(candidate_text)):
            continue
        if candidate.name not in files:
            problems.append(
                f"{NIGHTLY_WATCHDOG}: scheduled workflow {candidate.name} is not watched."
            )
        if workflow_name(candidate_text) not in names:
            problems.append(
                f"{NIGHTLY_WATCHDOG}: does not react to completed runs of {candidate.name}."
            )
    return problems


def check_repository(root: Path) -> list[str]:
    workflows = root / ".github/workflows"
    problems = check(workflows / "ci.yml")
    for name in GATED_WORKFLOWS:
        if name == "ci.yml":
            continue
        text = (workflows / name).read_text(encoding="utf-8")
        if name in POST_MERGE:
            problems.extend(check_post_merge(text, name))
        problems.extend(check_tiers(text, name))
        problems.extend(check_drafts(text, name))
        problems.extend(check_gate(text, name))
        problems.extend(check_retries(text, name))
        problems.extend(check_free_disk(text, name))
    for name, job in UNGATED_REQUIRED.items():
        text = (workflows / name).read_text(encoding="utf-8")
        problems.extend(check_tiers(text, name))
        problems.extend(check_drafts(text, name))
        problems.extend(check_retries(text, name))
        if f"name: {job}\n" not in text:
            problems.append(f"{name}: required job '{job}' missing.")
    select = (workflows / "select-suites.yml").read_text(encoding="utf-8")
    if "tools/ci/select_suites.py --event" not in select:
        problems.append("select-suites.yml must run tools/ci/select_suites.py.")
    if gate_script.FULL_CI_LABEL != select_suites.FULL_CI_LABEL:
        problems.append(
            "tools/ci/gate.py FULL_CI_LABEL must equal select_suites.FULL_CI_LABEL."
        )
    ci = (workflows / "ci.yml").read_text(encoding="utf-8")
    api = job_block(ci, "api-gate")
    if (
        "    name: API contract gate\n" not in api
        or "python3 tools/ci/gate.py" not in api
        or not all(item in api for item in GATE_CONTEXT)
        or not {"select", "lint", "integration-shards"} <= needs_of(api)
        or f"--selectable lint={select_suites.CHECKS}" not in api
        or "tools/openapi/breaking.py" not in job_block(ci, "lint")
    ):
        problems.append(
            "ci.yml: 'API contract gate' must require Lint (OpenAPI breaking "
            "check) and the Integration legs (api-contract) through gate.py."
        )
    problems.extend(check_first_attempts(root))
    problems.extend(check_actions_read(root))
    problems.extend(check_static_gates(root))
    problems.extend(check_pin_drift(root))
    problems.extend(check_nightly_watchdog(root))
    problems.extend(check_attestations(workflows))
    problems.extend(
        check_release((workflows / "release.yml").read_text(encoding="utf-8"))
    )
    for name in ("nightly-watchdog.yml", "docs-watchdog.yml"):
        on = triggers((workflows / name).read_text(encoding="utf-8"))
        if "\n  workflow_run:\n" in on and "\n    branches: [main]\n" not in on:
            problems.append(
                f"{name}: workflow_run must listen to runs on main only "
                "(branches: [main]); pull-request runs only start skipped runs."
            )
    return problems


def main() -> None:
    argument = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    # Accept the repository root or (historically) the ci.yml path.
    root = argument.parents[2] if argument.is_file() else argument
    problems = check_repository(root.resolve())
    if problems:
        for problem in problems:
            print(f"ci-workflow-contract: ERROR: {problem}", file=sys.stderr)
        raise SystemExit(1)
    print(
        "ci-workflow-contract: OK: tiers, schedules, drafts, gates, selector, infra-only "
        "retries, shards and failure artifacts"
    )


if __name__ == "__main__":
    main()
