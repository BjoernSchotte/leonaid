#!/usr/bin/env python3
"""Prove the suite selection (pull request, post-merge, full, nightly) against real paths."""

from __future__ import annotations

import contextlib
import difflib
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from tools.ci import select_suites as s  # noqa: E402

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else HERE.parents[1]).resolve()
FAILURES: list[str] = []


def expect(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def pr(*paths: str) -> s.Selection:
    """A pull request: every suite its changed paths select (E-072)."""
    return s.select("pull_request", list(paths))


def post_merge() -> s.Selection:
    """The push to main after a merge (ci.yml select-suites post-merge)."""
    return s.select("push", [], post_merge=True)


def broad(selection: s.Selection, *owners: str, seed: bool = False) -> bool:
    """Shared paths: non-E2E suites (E-042 seed-reset), smoke, mapped leaves;
    recovery proofs come on top by their own paths."""
    base = s.everything_but_e2e() - (set() if seed else {"integration:seed-reset"})
    smoke = set() if set(owners) >= set(s.E2E_SHARDS) else {s.SMOKE}
    stack = {
        x
        for x in selection.suites
        if not x.startswith("recovery:") and x != s.GOLDEN_REPEAT
    }
    return not selection.full and stack == base | smoke | s.e2e(*owners)


def full(selection: s.Selection) -> bool:
    return bool(selection.full and selection.suites == s.everything())


BINNED = ("integration", "e2e", "emdash")


def flat(selection: s.Selection) -> dict[str, Any]:
    """Selector outputs; matrix bins flattened to their shard names."""
    raw = {
        k: json.loads(v)
        for k, v in selection.outputs().items()
        if k not in ("reason", "tier")
    }
    for key in BINNED:
        raw[key] = [shard for leg in raw[key] for shard in leg["shards"].split()]
    return raw


def outputs(*paths: str) -> dict[str, Any]:
    """Pull-request outputs of the paths."""
    return flat(pr(*paths))


def label_tier(labels: str) -> str:
    """The tier the command line gives a pull request with these labels."""
    with tempfile.TemporaryDirectory() as directory:
        paths = Path(directory) / "paths"
        paths.write_text("apps/web/src/app.tsx\n", encoding="utf-8")
        printed = io.StringIO()
        saved = {
            key: os.environ.pop(key, None)
            for key in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY")
        }
        try:
            with contextlib.redirect_stdout(printed):
                s.main(
                    [
                        "--event",
                        "pull_request",
                        "--paths-file",
                        str(paths),
                        "--labels",
                        labels,
                    ]
                )
        finally:
            for key, value in saved.items():
                if value is not None:
                    os.environ[key] = value
    return str(json.loads(printed.getvalue().splitlines()[-1])["tier"])


def stack_suites(result: dict[str, Any]) -> dict[str, Any]:
    """Only what starts a runner: matrix shards plus the flags."""
    return {
        k: v for k, v in result.items() if k in BINNED or (v is True and k != s.CHECKS)
    }


# Path -> exactly the suites it must start (flags that are true, shard lists).
PRECISE: tuple[tuple[str, dict[str, Any]], ...] = (
    # Gate data of always-running jobs: Security judges the allowlist, the
    # pins workflow checks the policy; no stack suite reads it.
    ("infra/security/vulnerability-allowlist.json", {"pins": True}),
    ("infra/security/image-scan-scope.json", {"pins": True}),
    ("tools/ci/reviewed_network_faults.json", {}),
    ("tools/ci/gate.py", {}),
    ("tools/ci/gate_test.py", {}),
    ("tools/ci/workflow_contract.py", {}),
    ("tools/ci/security.sh", {}),
    ("tools/ci/lint-types.sh", {}),
    ("tools/ci/build.sh", {}),
    ("specs/leonaid-poc/KNOWN-LIMITS.md", {}),
    ("apps/docs/src/content/docs/de/index.mdx", {}),
    (".github/workflows/docs.yml", {}),
    (".github/workflows/nightly-watchdog.yml", {}),
    (".github/workflows/release.yml", {}),
    (".github/workflows/pins.yml", {"pins": True}),
    ("tools/ci/contract.sh", {"contract": True, "integration": ["contract"]}),
    (
        "tools/ci/e2e.sh",
        {"e2e": sorted(s.E2E_SHARDS)},
    ),
    (
        "tools/ci/integration.sh",
        {
            "contract": True,
            "integration": sorted([*s.INTEGRATION_SHARDS, "contract"]),
        },
    ),
    ("tools/ci/emdash.sh", {"emdash": sorted(s.EMDASH_GROUPS)}),
    ("tools/delivery/foundation.py", {"integration": ["delivery"]}),
    ("tools/pwa/test.sh", {"e2e": ["pwa", "pwa-offline", "pwa-offline-webkit"]}),
    (
        "tests/e2e/pwa-offline-queue.spec.mjs",
        {"e2e": ["pwa-offline", "pwa-offline-webkit"]},
    ),
    ("tests/e2e/pwa-audit.spec.mjs", {"e2e": ["pwa"]}),
)


def case_labels(script: Path) -> set[str]:
    """Labels of the two-space-indented shell `case` arms in tools/ci/<name>.sh."""
    labels: set[str] = set()
    for line in script.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^  ([a-z0-9|-]+)\)$", line)
        if match:
            labels.update(match.group(1).split("|"))
    return labels


def area_cases() -> None:
    """A module runs the suites of its area and of the areas that import it."""
    donations = pr("src/leonaid/entrypoints/fastapi/routes/donations.py")
    expect(
        {"integration:documents", "integration:schema", "integration:policy", s.SMOKE}
        <= donations.suites
        and not {"emdash", "surveys", "golden", "integration:crm-gateway"}
        & donations.suites,
        f"the donation routes run their own area: {sorted(donations.suites)}",
    )
    # The adapter has no importer but the wiring; its name gives the area.
    expect(
        "integration:delivery"
        in pr("src/leonaid/adapters/postgres/delivery_tours.py").suites,
        "a PostgreSQL adapter belongs to the area of its name",
    )
    typst = s.area_suites("src/leonaid/adapters/typst/invoice_renderer.py", ROOT)
    expect(
        typst is not None and "integration:typst" in typst,
        f"the renderer runs the Typst proofs: {typst}",
    )
    for path in (
        "src/leonaid/bootstrap/worker.py",
        "src/leonaid/platform/http.py",
        "src/leonaid/configuration.py",
        "src/leonaid/domain/errors.py",
        "src/leonaid/entrypoints/fastapi/security.py",
        "src/leonaid/entrypoints/fastapi/routes/common.py",
        "src/leonaid/domain/brand_new_thing.py",
        "migrations/versions/0052_x.py",
    ):
        expect(s.area_suites(path, ROOT) is None, f"{path} has no single area")
    # Every route module has a reviewed area, except the platform's own.
    routes = ROOT / "src/leonaid/entrypoints/fastapi/routes"
    for module in sorted(routes.glob("*.py")):
        if module.stem in ("__init__", "common", "platform"):
            continue
        area = s.ROUTE_AREAS.get(module.stem, module.stem)
        expect(
            area in s.AREA_SUITES and area in s.E2E_OWNERS,
            f"routes/{module.name}: no entry {area!r} in AREA_SUITES and E2E_OWNERS",
        )


HUB = "src/leonaid/entrypoints/fastapi/schemas.py"
COMMON = "src/leonaid/entrypoints/fastapi/routes/common.py"
HUB_TEXT = """from pydantic import BaseModel

Money = int


class Order(BaseModel):
    total: Money


class OrderList(BaseModel):
    orders: "list[Order]"


class Tour(BaseModel):
    stops: int
"""


def hub_cases() -> None:
    """A change of a shared file selects by the definitions it touches."""
    expect(set(s.HUBS) == {HUB, COMMON}, "the hub cases cover every hub")
    for path, module in s.HUBS.items():
        expect(s.module_of(path) == module, f"{path} is not {module}")
        expect((ROOT / path).is_file(), f"hub {path} does not exist")

    def touched(old: str, new: str) -> frozenset[str] | None:
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory, "old"), Path(directory, "new")
            before.write_text(old, encoding="utf-8")
            after.write_text(new, encoding="utf-8")
            hunks = []
            a, b = old.splitlines(), new.splitlines()
            for tag, i, j, k, m in difflib.SequenceMatcher(
                None, a, b, autojunk=False
            ).get_opcodes():
                if tag != "equal":
                    # git's -U0 header: an empty side names the line before.
                    hunks.append(f"@@ -{i + (j > i)},{j - i} +{k + (m > k)},{m - k} @@")
        return s.changed_definitions(old, new, "\n".join(hunks))

    for label, old, new, want in (
        ("a field", "total: Money", "total: Money = 0", {"Order"}),
        ("an alias", "Money = int", "Money = float", {"Money"}),
        (
            "a new class",
            "class Tour(",
            "class New:\n    x = 1\n\n\nclass Tour(",
            {"New"},
        ),
        ("a removed field", "    stops: int\n", "    pass\n", {"Tour"}),
        ("a comment", "\n\nclass Tour", "\n# About tours.\n\nclass Tour", set()),
        ("a statement", "class Tour(", "Order.model_rebuild()\n\n\nclass Tour(", None),
        ("a syntax error", "class Tour(", "class (", None),
    ):
        expect(old in HUB_TEXT, f"{label}: bad case")
        got = touched(HUB_TEXT, HUB_TEXT.replace(old, new))
        expect(
            got == (None if want is None else frozenset(want)),
            f"{label} touches {want}, got {got}",
        )

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        routes = root / "src/leonaid/entrypoints/fastapi/routes"
        routes.mkdir(parents=True)
        (root / HUB).write_text(HUB_TEXT, encoding="utf-8")
        package = "leonaid.entrypoints.fastapi"
        (root / COMMON).write_text(
            f"from {package}.schemas import Order, Tour\n\n\n"
            "def order_response() -> Order:\n    return Order(total=1)\n\n\n"
            "def tour_response() -> Tour:\n    return Tour(stops=1)\n",
            encoding="utf-8",
        )
        for name, text in {
            "commitments": f"from {package}.routes.common import order_response\n",
            "delivery": f"from {package}.routes.common import tour_response\n",
            "exports": f"from {package}.schemas import OrderList\n",
            "star": f"from {package}.schemas import *\n",
            "search": "from pydantic import BaseModel\n",
        }.items():
            (routes / f"{name}.py").write_text(text, encoding="utf-8")
        for names, want_users in (
            # Money reaches Order, OrderList and order_response.
            ({"Money"}, {"commitments", "exports", "star"}),
            ({"Tour"}, {"delivery", "star"}),
            ({"OrderList"}, {"exports", "star"}),
        ):
            users = {Path(u).stem for u in s.hub_users(HUB, frozenset(names), root)}
            expect(users == want_users, f"{names} is used by {want_users}, got {users}")

    def changed(names: frozenset[str] | None) -> s.Selection:
        return s.select("pull_request", [HUB], root=ROOT, hubs={HUB: names})

    donation = changed(frozenset({"DonationResponse"}))
    expect(
        "integration:documents" in donation.suites
        and not donation.suites >= s.everything_but_e2e(),
        f"a donation schema runs the donation suites: {sorted(donation.suites)}",
    )
    expect(
        changed(None).suites == pr(HUB).suites
        and set(s.E2E_SHARDS) <= {x[4:] for x in changed(None).suites},
        "an unknown change of a hub runs everything",
    )


CLI_TEXT = """set -eu
# A comment.
limit=3

usage() {
  echo "upgrade, then seed"
}
compose() {
  docker compose "$@"
}
seed_all() {
  compose up
}
upgrade() {
  compose pull
  write_pins
}
write_pins() {
  cat tools/seed_all/x
}
check_contract() {
  echo ok
}
case "$1" in
  seed)
    seed_all
    ;;
  upgrade)
    upgrade
    ;;
  test-pilot-contract)
    check_contract
    ;;
  *)
    usage
    ;;
esac
"""


def cli_cases() -> None:
    """A CLI change starts the stack suites only when they can reach it."""
    for units, want in (
        ({"upgrade"}, frozenset()),
        ({"write_pins", "usage"}, frozenset()),
        ({"check_contract"}, frozenset({"contract"})),
        ({"seed_all"}, None),
        ({"upgrade", "compose"}, None),
        ({""}, None),
    ):
        got = s.cli_suites(frozenset(units), CLI_TEXT)
        expect(got == want, f"CLI units {units} reach {want}, got {got}")
    moved = CLI_TEXT.replace("# A comment.\n", "# Another comment.\n\n")
    expect(
        s.changed_units(CLI_TEXT, moved, "@@ -2,1 +2,2 @@") == frozenset(),
        "comments and blank lines between functions are no change",
    )
    expect(
        s.changed_units(CLI_TEXT, CLI_TEXT, "@@ -3,1 +3,1 @@") == {""},
        "a top-level assignment is one",
    )
    helped = s.select("pull_request", ["leonaid"], cli_units=frozenset({"usage"}))
    expect(
        not helped.suites
        & (s.everything_but_e2e() - {"api", "pins"}) - {"integration:api-contract"},
        f"a new help text runs no stack suite: {sorted(helped.suites)}",
    )
    # The arms the stack suites call are listed: a new call fails here.
    text = (ROOT / s.CLI).read_text(encoding="utf-8")
    labels = {x for unit in s.shell_units(text) for x in unit.split("|")}
    listed = {*s.CLI_STACK_ARMS, *s.CLI_CONTRACT_ARMS}
    expect(listed <= labels, f"unknown CLI arms: {sorted(listed - labels)}")
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    called = set(re.findall(r"run-job\.sh \S+ \./leonaid ([a-z][a-z0-9-]*)", workflow))
    called |= set(
        re.findall(r"run-job\.sh \"[^\"]+\" \./leonaid ([a-z][a-z0-9-]*)", workflow)
    )
    expect(len(called) >= 5, f"ci.yml runs the suites through the CLI: {called}")
    for script in sorted((ROOT / "tools").rglob("*.sh")):
        relative = script.relative_to(ROOT).as_posix()
        # The always-on checks and the operator proofs (RECOVERY_OWNERS).
        if relative.startswith(("tools/pilot_", "tools/upgrade", "tools/backup")):
            continue
        if relative in ("tools/ci/unit.sh", "tools/ci/lint-types.sh"):
            continue
        called |= set(
            re.findall(
                r'root/leonaid" +([a-z][a-z0-9-]*)', script.read_text(encoding="utf-8")
            )
        )
    expect(called <= listed, f"CLI_STACK_ARMS lacks {sorted(called - listed)}")
    # Every PostgreSQL contract runs somewhere.
    schema = (ROOT / "tools/schema/test.sh").read_text(encoding="utf-8")
    for contract in sorted((ROOT / "tests/integration").glob("test_*.py")):
        expect(
            f"/repo/tests/integration/{contract.name}" in schema,
            f"tools/schema/test.sh does not run {contract.name}",
        )


def main() -> int:
    # Schedules, dispatch and a push without post-merge (pins.yml) run
    # everything.
    for event in ("push", "schedule", "workflow_dispatch"):
        selection = s.select(event, [])
        expect(full(selection), f"{event} without a diff must select everything")
    for event in ("schedule", "workflow_dispatch"):
        expect(full(s.select(event, ["README.md"])), f"{event} ignores paths")
    # E-072: the push to main after a merge runs no test suite; its pull
    # request ran them. Build and the stack-free checks still run.
    merged = post_merge()
    merged_out = merged.outputs()
    expect(
        merged.suites == frozenset()
        and not merged.full
        and merged.tier == "post-merge"
        and merged_out["checks"] == "true"
        and json.loads(merged_out["recovery"]) == []
        and json.loads(merged_out["survey_legs"]) == []
        and all(json.loads(merged_out[k]) == [] for k in BINNED)
        and not any(json.loads(merged_out[flag]) for flag in s.FLAGS),
        f"the push after a merge runs no suite: {merged_out}",
    )
    expect(
        s.select("push", ["brand-new/thing.py"], post_merge=True).suites == frozenset(),
        "the post-merge push ignores paths",
    )
    # No readable diff is never an excuse to skip.
    expect(full(pr()), "an empty PR diff must select everything")
    expect(pr("README.md").outputs()["checks"] == "true", "a PR always runs checks")
    # Unknown paths select every non-E2E suite plus smoke, before the merge.
    for path in (
        "brand-new/thing.py",
        "tools/new_module/test.sh",
        "src/leonaid/domain/brand_new_thing.py",
    ):
        owners = s.e2e_owners(path, ROOT) or set()
        expect(
            broad(pr(path), *owners),
            f"unmapped {path}: all non-E2E suites plus smoke and its leaves",
        )
        expect(pr(path).tier == "pr", f"unmapped {path}: pull-request tier")
    # Shared infrastructure: every non-E2E suite plus smoke, E2E only mapped.
    for path in (
        ".github/workflows/ci.yml",
        ".github/workflows/select-suites.yml",
        ".github/workflows/test-fixture.yml",
        ".github/actions/build-cache/action.yml",
        "tools/ci/select_suites.py",
        "tools/ci/run-job.sh",
        "tools/ci/free-runner-disk.sh",
        "tools/ci/sanitize_artifacts.py",
        "tools/release/docker-bake.hcl",
        "tools/testing/shared_stack.py",
        "infra/compose/compose.yml",
        "infra/locks/images.env",
        "infra/proxy/Caddyfile",
        "migrations/versions/0041_tasks.py",
        "src/leonaid/platform/http.py",
        "src/leonaid/bootstrap/api.py",
        "src/leonaid/adapters/postgres/outbox.py",
        "src/leonaid/entrypoints/fastapi/schemas.py",
        "src/leonaid/domain/errors.py",
        "package.json",
        "bun.lock",
        "uv.lock",
        "pyproject.toml",
        "leonaid",
        "tools/surveys/network_override.py",
        "tests/fixtures/golden/v1/README.md",
    ):
        owners = s.e2e_owners(path, ROOT) or set()
        expect(
            broad(pr(path), *owners, seed=s.matches(path, s.SEED_RESET_PATHS)),
            f"shared {path}: all non-E2E suites, smoke, mapped leaves {owners}",
        )
    # Documentation-only PRs run no stack suite at all.
    docs_paths = (
        "apps/docs/src/content/docs/en/user/how-to/plan-tasks.md",
        "apps/docs/product-contracts.json",
        "specs/modular-platform/README.md",
        "tools/delivery/README.md",
        "README.md",
    )
    docs = outputs(*docs_paths)
    expect(
        docs["integration"] == []
        and docs["e2e"] == []
        and docs["emdash"] == []
        and docs["recovery"] == []
        and not any(docs[flag] for flag in s.FLAGS),
        f"docs-only change selected stack suites: {docs}",
    )
    # Module-local changes stay local.
    tasks = outputs(
        "src/leonaid/modules/tasks/api.py", "tests/e2e/tasks-views.spec.mjs"
    )
    # E-072: the PR runs its E2E leaf before the merge.
    expect(tasks["e2e"] == ["tasks"], f"tasks module: {tasks}")
    expect(
        sorted(tasks["integration"]) == ["api-contract", "policy", "schema"]
        and tasks["emdash"] == [],
        f"tasks module: schema contracts, the API and policy contracts: {tasks}",
    )
    expect(
        tasks["api"] is True and tasks["surveys"] is False and tasks["recovery"] == [],
        f"tasks module: {tasks}",
    )
    delivery = outputs("tools/delivery/foundation.py")
    expect(
        delivery["integration"] == ["delivery"] and delivery["e2e"] == [],
        f"delivery: {delivery}",
    )
    # The regression of 2026-12-15: a Leitsystem spec change runs its leaf
    # on the pull request, not only after the merge.
    leitsystem = outputs("tests/e2e/ui-system.spec.mjs")
    expect(
        leitsystem["e2e"] == ["leitsystem-ui"] and leitsystem["integration"] == [],
        f"ui-system spec: the leitsystem-ui leaf before the merge: {leitsystem}",
    )
    # The delivery UI selects the invoices leaf, a component test no stack at
    # all; the API contract comes from its path filter (API_PATHS).
    for path, leaves in (
        ("packages/features/src/delivery/tours.css", ["invoices"]),
        ("apps/web/src/delivery-tours.test.tsx", []),
        ("apps/pwa/src/draft-check.test.ts", []),
        ("packages/ui/src/components/x.test.tsx", []),
    ):
        ui = outputs(path)
        expect(
            ui["e2e"] == leaves
            and set(ui["integration"]) <= {"api-contract"}
            and ui["emdash"] == []
            and not pr(path).full,
            f"delivery UI {path}: the leaves {leaves} only: {ui}",
        )
    # "Meine Tour" and the offline queue also select the offline journey.
    for path in ("packages/features/src/delivery/my-tour.tsx",):
        tour = outputs(path)
        expect(
            sorted(tour["e2e"]) == ["invoices", "pwa-offline"] and not pr(path).full,
            f"Meine Tour {path}: invoices and pwa-offline: {tour}",
        )
    for path in (
        "packages/features/src/offline/tour-cache.ts",
        "packages/features/src/offline/queue.ts",
        "tests/e2e/pwa-offline-tour.spec.mjs",
    ):
        offline = outputs(path)
        expect(
            sorted(offline["e2e"]) == ["pwa-offline", "pwa-offline-webkit"]
            and not pr(path).full,
            f"offline UI {path}: the offline leaves: {offline}",
        )
    # The PWA shell, service worker and offline page: the PWA leaves.
    for path in (
        "apps/pwa/src/app.tsx",
        "apps/pwa/public/sw.js",
        "apps/pwa/public/offline.js",
        "apps/pwa/public/offline.html",
    ):
        pwa = outputs(path)
        expect(
            sorted(pwa["e2e"]) == sorted(s.PWA) and not pr(path).full,
            f"PWA app {path}: the PWA leaves: {pwa}",
        )
    flags = outputs("packages/features/src/feature-flags/openfeature-provider.tsx")
    expect(
        sorted(flags["e2e"]) == sorted(("invoices", "operations", *s.PWA)),
        f"flag provider: operations, invoices and the PWA leaves: {flags}",
    )
    public = outputs("apps/public/src/components/PublicOrder.astro")
    expect(
        sorted(public["e2e"])
        == ["identity", "membership", "public-catalog", "public-orders"]
        and public["emdash"] == []
        and not pr("apps/public/src/components/PublicOrder.astro").full,
        f"public site: its leaves, no EmDash: {public}",
    )
    intro = outputs("apps/public/src/components/KrapfentaxiIntro.astro")
    expect(
        intro["e2e"] == ["public-orders"]
        and sorted(intro["emdash"]) == sorted(s.EMDASH_GROUPS),
        f"Krapfentaxi intro: public orders and the EmDash proofs: {intro}",
    )
    expect(
        outputs("apps/public/src/pages/surveys/[surveyId].astro")["surveys"] is True,
        "public survey page: the survey suites",
    )
    # The inbox rule still wins for its public component.
    expect(
        outputs("apps/public/src/components/PublicInbox.astro")["e2e"] == ["inbox"],
        "public inbox component: the inbox leaf",
    )
    campaign = outputs(
        "apps/campaign-site/emdash-editor-patch.mjs",
        "tools/emdash_spike/auth-patch-proof.mjs",
    )
    expect(
        sorted(campaign["emdash"]) == sorted(s.EMDASH_GROUPS),
        f"campaign site: {campaign}",
    )
    expect(
        campaign["e2e"] == []
        and campaign["integration"] == []
        and campaign["api"] is False,
        f"campaign site must not start Core suites: {campaign}",
    )
    surveys = outputs(
        "packages/surveys/src/index.ts", "tests/e2e/surveys-editor.spec.mjs"
    )
    expect(surveys["surveys"] is True and surveys["e2e"] == [], f"surveys: {surveys}")
    # Cross-suite helpers select every suite that imports them.
    orders = outputs("tools/public_orders/contract.py")
    expect(
        orders["emdash"] != [] and "public-orders" in orders["e2e"],
        f"public orders: {orders}",
    )
    expect("delivery" in orders["integration"], f"public orders: {orders}")
    identity = outputs("tools/identity/contract.py")
    expect(
        identity["emdash"] != [] and identity["e2e"] == ["identity"],
        f"identity: {identity}",
    )
    # Formerly path-filtered workflows keep their historical filters.
    expect(
        outputs("infra/security/vulnerability-allowlist.json")["pins"] is True,
        "pins filter",
    )
    expect(outputs("tools/openapi/generate.py")["api"] is True, "API filter")
    expect(
        outputs("tests/unit/test_x.py")["api"] is True, "API filter keeps tests/unit"
    )
    expect(outputs("tests/unit/test_x.py")["e2e"] == [], "unit tests run no stack")
    # A pull request into another branch runs like one into main.
    expect(
        s.select("pull_request", ["tools/delivery/x.py"], "md/stage2c").suites
        == s.select("pull_request", ["tools/delivery/x.py"], "main").suites,
        "no stacked tier",
    )
    core = pr("tools/core/smoke.py")
    expect(
        core.integration_units() == ["seed-reset"],
        f"a long shard runs before the merge: {core.integration_bins()}",
    )
    # Every Integration unit selected (tools/ci/integration.sh): nothing is
    # dropped, and the legs stay within MAX_BINS (runner budget).
    wide = pr("tools/ci/integration.sh")
    wide_bins = wide.integration_bins()
    expect(
        len(wide_bins) <= s.MAX_BINS["integration"]
        and sorted(x for leg in wide_bins for x in leg)
        == sorted(wide.integration_units()),
        f"legs are capped and lose nothing: {wide_bins}",
    )
    # The API contract rides in an Integration leg whenever its filter matches.
    api = pr("tools/openapi/generate.py")
    expect(
        "api-contract" in api.integration_units(),
        f"the API filter runs the contract leg: {api.integration_bins()}",
    )
    # E-019: the authorization negative contract runs before the merge for
    # every change that reaches what it guards.
    for path in (
        "tools/policy/contract.py",
        "tools/sessions/test.sh",
        "src/leonaid/domain/sessions.py",
        "src/leonaid/entrypoints/fastapi/security.py",
        "src/leonaid/modules/tasks/api.py",
        "migrations/versions/0052_x.py",
        "alembic.ini",
        "tests/fixtures/golden/v1/dataset.json",
        "tools/twenty/provision.py",
        "tools/seed/seed_core.py",
        "infra/compose/compose.yml",
        "infra/proxy/Caddyfile",
        "tools/typst/render_golden.sh",
    ):
        guarded = pr(path)
        expect(
            "policy" in guarded.integration_units(),
            f"{path}: Integration / policy must run before the merge: "
            f"{guarded.integration_bins()}",
        )
    for path in (
        "tools/storage/test.sh",
        "README.md",
        "packages/features/src/tasks/x.tsx",
    ):
        expect(
            "integration:policy" not in pr(path).suites,
            f"{path} does not reach the authorization contract",
        )
    # rv-177 N1: the privacy rules (recipient normalization, inbox erasure)
    # select the privacy contract before the merge.
    for path in (
        "src/leonaid/domain/privacy.py",
        "src/leonaid/modules/inbox/privacy.py",
        "src/leonaid/application/legal_configuration.py",
    ):
        expect(
            "privacy" in pr(path).integration_units(),
            f"{path}: Integration / privacy must run before the merge: "
            f"{pr(path).integration_bins()}",
        )
    combined = pr("tools/sessions/test.sh", "tools/delivery/foundation.py")
    expect(
        {"policy", "delivery"} <= set(combined.integration_units()),
        f"a required proof comes on top of the mapped shards: {combined.integration_bins()}",
    )
    openapi = pr("tools/openapi/generate.py")
    expect(
        openapi.integration_units() == ["api-contract", "contract"]
        and json.loads(openapi.outputs()["contract"]) is True,
        "Contract runs before the merge when its inputs changed",
    )
    expect(
        json.loads(pr("tools/ci/contract.sh").outputs()["contract"]) is True,
        "the Contract entry point runs Contract",
    )

    # E2E policy (2026-11-07): import graph, smoke leg, label, schedules.
    graph_cases = {
        "src/leonaid/application/invoices.py": {"invoices", "invoice-flows"},
        "src/leonaid/modules/tasks/api.py": {"tasks"},
        "src/leonaid/domain/sessions.py": {"membership"},
        "src/leonaid/application/public_orders.py": {"public-orders"},
    }
    for path, must in graph_cases.items():
        mapped = s.e2e_owners(path, ROOT)
        expect(mapped is not None and must <= mapped, f"{path}: owners {mapped}")
    expect(s.e2e_owners("apps/web/src/app.tsx", ROOT) is None, "non-Python path")
    errors = s.e2e_owners("src/leonaid/domain/errors.py", ROOT) or set()
    expect(len(errors) >= 10, f"a shared domain module fans out: {errors}")
    # Fail safe: a module without any owner runs every leaf, unless it is a
    # reviewed E2E_NEUTRAL entry.
    expect(
        s.e2e_owners("src/leonaid/domain/brand_new_thing.py", ROOT)
        == set(s.E2E_SHARDS),
        "an unmapped new module runs every E2E leaf",
    )
    for path, must in (
        ("src/leonaid/entrypoints/fastapi/routes/common.py", set(s.E2E_SHARDS)),
        ("src/leonaid/entrypoints/fastapi/schemas.py", set(s.E2E_SHARDS)),
        ("src/leonaid/bootstrap/api.py", set(s.E2E_SHARDS)),
        ("src/leonaid/configuration.py", set(s.E2E_SHARDS)),
        ("src/leonaid/adapters/mail/smtp.py", {"membership", "invoice-flows"}),
        ("src/leonaid/adapters/twenty/gateway.py", set(s.PWA)),
        ("src/leonaid/adapters/typst/invoice_renderer.py", {"invoices"}),
        ("src/leonaid/entrypoints/worker/outbox.py", {"membership", "pwa"}),
    ):
        mapped = s.e2e_owners(path, ROOT) or set()
        expect(
            must <= mapped, f"{path}: {sorted(mapped)} lacks {sorted(must - mapped)}"
        )
    # Every module under a specific ALL_E2E prefix selects every leaf, even
    # when owner modules import it (platform.http, base_paths, ...).
    for module_path in sorted((ROOT / "src/leonaid").rglob("*.py")):
        relative = module_path.relative_to(ROOT).as_posix()
        module = s.module_of(relative) or ""
        prefix = next(
            (p for p, _ in s.MODULE_OWNERS if s.matches_module(module, p)), None
        )
        mapped_all = prefix is not None and dict(s.MODULE_OWNERS)[prefix] == s.ALL_E2E
        neutral = any(s.matches_module(module, n) for n in s.E2E_NEUTRAL)
        # A route module has the leaves of its area (checked below).
        neutral = neutral or s.stem_of(module) in s.E2E_OWNERS
        if prefix and prefix not in s.CATCH_ALL_PREFIXES and mapped_all and not neutral:
            expect(
                s.e2e_owners(relative, ROOT) == set(s.E2E_SHARDS),
                f"{relative} ({prefix}) must select every E2E leaf",
            )
    expect(
        s.e2e_owners("src/leonaid/platform/http.py", ROOT) == set(s.E2E_SHARDS),
        "platform.http selects every leaf",
    )
    expect(
        all(len(reason) >= 20 for reason in s.E2E_NEUTRAL.values())
        and len(s.E2E_NEUTRAL) <= 10,
        "E2E_NEUTRAL stays short and every entry has a reason",
    )
    # Every src/leonaid module that shared rules leave to the graph has
    # owners or a reviewed neutral entry: nothing falls to smoke silently.
    for module_path in sorted((ROOT / "src/leonaid").rglob("*.py")):
        relative = module_path.relative_to(ROOT).as_posix()
        if s.classify(relative)[0] != s.everything():
            continue
        mapped = s.e2e_owners(relative, ROOT)
        module = s.module_of(relative) or ""
        neutral = any(s.matches_module(module, n) for n in s.E2E_NEUTRAL)
        neutral = neutral or s.E2E_OWNERS.get(s.stem_of(module) or "") == ()
        expect(
            bool(mapped) or neutral,
            f"{relative} maps to no E2E leaf and is not in E2E_NEUTRAL",
        )
    area_cases()
    hub_cases()
    cli_cases()
    # A graph hit adds exactly its leaves on the pull request; the smoke leg
    # runs alone.
    invoice_pr = s.select(
        "pull_request", ["src/leonaid/application/invoices.py"], "main", root=ROOT
    )
    legs = json.loads(invoice_pr.outputs()["e2e"])
    expect(legs[-1]["shards"] == s.SMOKE, f"smoke leg last and alone: {legs}")
    expect(
        all(s.SMOKE not in leg["shards"].split() for leg in legs[:-1]),
        f"the smoke leg is never packed with leaves: {legs}",
    )
    expect(
        {"e2e:invoices", s.SMOKE} <= invoice_pr.suites,
        f"a pull request runs its E2E leaves and smoke: {sorted(invoice_pr.suites)}",
    )
    # The full-ci label runs the complete suite before the
    # merge: every leaf, no smoke leg, every heavy suite.
    labelled = s.select("pull_request", ["apps/web/src/app.tsx"], "main", full_ci=True)
    labelled_legs = json.loads(labelled.outputs()["e2e"])
    expect(
        full(labelled)
        and labelled.tier == "full"
        and sorted(x for leg in labelled_legs for x in leg["shards"].split())
        == sorted(s.E2E_SHARDS),
        f"full-ci label: complete suite, no smoke: {labelled_legs}",
    )
    expect(
        full(s.select("pull_request", ["README.md"], "main", full_ci=True)),
        "full-ci runs the complete suite even for a docs-only change",
    )
    for labels, want_tier in (
        ("full-ci", "full"),
        ("x,full-ci", "full"),
        ("full-e2e", "pr"),
        ("x", "pr"),
    ):
        expect(
            label_tier(labels) == want_tier,
            f"--labels {labels!r} must give the {want_tier} tier",
        )
    # The nightly run (and dispatch) runs every leaf; it is the only schedule.
    for event, cron in (("schedule", s.NIGHTLY_SCHEDULE), ("workflow_dispatch", "")):
        nightly = s.select(event, [], schedule=cron)
        expect(full(nightly), f"{event} {cron!r} must run every E2E leaf")
        expect(
            all(
                s.SMOKE not in leg["shards"]
                for leg in json.loads(nightly.outputs()["e2e"])
            ),
            "a complete run needs no smoke leg",
        )
    # Docs-only changes still start no stack suite, not even smoke.
    for selection in (pr("README.md"), post_merge()):
        expect(
            json.loads(selection.outputs()["e2e"]) == [],
            "docs-only change runs no smoke leg",
        )
    # The smoke leg is defined in the CI entry point.
    expect(s.SMOKE in case_labels(ROOT / "tools/ci/e2e.sh"), "tools/ci/e2e.sh smoke")

    # Precise selection: each path starts exactly its own suites.
    for path, expected in PRECISE:
        got = stack_suites(outputs(path))
        want: dict[str, Any] = {key: [] for key in BINNED} | expected
        got = {k: sorted(v) if isinstance(v, list) else v for k, v in got.items()}
        expect(got == want, f"{path}: expected {want}, got {got}")
    # Fewer, fatter jobs: the complete run packs every shard exactly once
    # into at most MAX_BINS legs per kind; durations exist for every shard.
    expect(
        set(s.INTEGRATION_SECONDS) == {*s.INTEGRATION_SHARDS, "contract"},
        "INTEGRATION_SECONDS must list every Integration shard and contract",
    )
    expect(
        set(s.E2E_SECONDS) == {*s.E2E_SHARDS, s.SMOKE},
        "E2E_SECONDS must list every leaf and the smoke leg",
    )
    expect(
        sorted(g for b in s.EMDASH_BINS for g in b) == sorted(s.EMDASH_GROUPS),
        "EMDASH_BINS must hold every EmDash group exactly once",
    )
    complete = s.select("push", []).outputs()
    for key, names, seconds in (
        ("integration", [*s.INTEGRATION_SHARDS, "contract"], s.INTEGRATION_SECONDS),
        ("e2e", list(s.E2E_SHARDS), s.E2E_SECONDS),
    ):
        legs = json.loads(complete[key])
        packed = [shard for leg in legs for shard in leg["shards"].split()]
        expect(sorted(packed) == sorted(names), f"{key}: bins lose or repeat shards")
        expect(len(legs) == s.MAX_BINS[key], f"{key}: {len(legs)} legs")
        loads = [sum(seconds[x] for x in leg["shards"].split()) for leg in legs]
        expect(loads == sorted(loads, reverse=True), f"{key}: longest bin first")
        expect(
            max(loads) - min(loads) <= max(seconds.values()),
            f"{key}: unbalanced bins {loads}",
        )
        expect(
            [leg["id"] for leg in legs] == [str(i) for i in range(1, len(legs) + 1)],
            f"{key}: leg ids must be 1..n",
        )
    for leg in json.loads(complete["integration"]):
        leg_shards = set(leg["shards"].split())
        profile = "browser" if leg_shards & s.BROWSER_INTEGRATION else "seed"
        expect(
            leg["bootstrap"]
            == ("toolchains" if leg_shards <= s.TWENTY_FREE else profile),
            f"integration bootstrap: {leg}",
        )
    # Every profile a leg names exists in the script that loads it.
    prefetch = (HERE / "bootstrap-prefetch.sh").read_text(encoding="utf-8")
    for key in ("integration", "e2e", "emdash", "survey_legs"):
        for leg in json.loads(complete[key]):
            expect(
                f"#   {leg['bootstrap']} " in prefetch,
                f"{key}: unknown bootstrap profile {leg['bootstrap']}",
            )
    workflow = (HERE.parents[1] / ".github/workflows/ci.yml").read_text(
        encoding="utf-8"
    )
    for profile in (
        "pilot",
        *(f"release-{part}" for part in s.RECOVERY_PARTS["test-pilot-release"]),
    ):
        expect(
            f"\n  {profile}) " in prefetch, f"bootstrap profile {profile} is missing"
        )
        expect(f"'{profile}'" in workflow, f"no recovery proof loads {profile}")
    # Every part the selector names is one the proof script accepts.
    for command, directory in (
        ("test-pilot-deployment", "pilot_deployment"),
        ("test-pilot-install", "pilot_install"),
        ("test-pilot-release", "upgrade"),
    ):
        source = (HERE.parent / directory / "test.sh").read_text(encoding="utf-8")
        expect(
            f"all | {' | '.join(s.RECOVERY_PARTS[command])})" in source,
            f"{command}: RECOVERY_PARTS does not match its script",
        )
    # Exactly the shards whose scripts run Playwright load its image.
    for shard in ("storage", "documents", "typst", "twenty", "policy", "privacy"):
        script = HERE.parent / shard / "test.sh"
        expect(
            ("$PLAYWRIGHT_IMAGE" in script.read_text(encoding="utf-8"))
            == (shard in s.BROWSER_INTEGRATION),
            f"{shard}: BROWSER_INTEGRATION does not match its script",
        )
    full_selection = s.select("push", [])
    expect(s.load_warnings(full_selection) == [], "complete run warns about leg load")
    for kind, bins, seconds in (
        ("integration", full_selection.integration_bins(), s.INTEGRATION_SECONDS),
        ("e2e", full_selection.e2e_bins(), s.E2E_SECONDS),
        ("emdash", full_selection.emdash_bins(), s.EMDASH_SECONDS),
    ):
        longest = max(s.leg_estimate(kind, b, seconds) for b in bins)
        expect(
            longest < 0.6 * s.JOB_TIMEOUT_MINUTES[kind] * 60,
            f"{kind}: longest leg {longest} s is too close to its timeout",
        )
    expect(set(s.EMDASH_SECONDS) == set(s.EMDASH_GROUPS), "EMDASH_SECONDS")
    expect(
        s.leg_estimate("integration", ["seed-reset", "policy"], s.INTEGRATION_SECONDS)
        == s.LEG_SETUP_SECONDS
        + 2 * s.SHARD_SETUP_SECONDS["integration"]
        + s.INTEGRATION_SECONDS["seed-reset"]
        + s.INTEGRATION_SECONDS["policy"],
        "Integration estimates count a stack boot per shard",
    )
    original = dict(s.E2E_SECONDS)
    try:
        s.E2E_SECONDS["operations"] = 4000
        expect(
            any("e2e leg" in w for w in s.load_warnings(full_selection)),
            "a leg near its timeout must warn",
        )
    finally:
        s.E2E_SECONDS.clear()
        s.E2E_SECONDS.update(original)
    total = sum(len(json.loads(complete[key])) for key in BINNED)
    # 6 Integration + 8 E2E (E-043) + 3 EmDash (krapfentaxi-orders in two
    # halves, E-024): with Golden's 2 and the 6 stack-free jobs 25 runners;
    # run 42569824316 ran 27 jobs at once without queueing.
    expect(total <= 17, f"a complete run must stay at 17 stack legs or fewer: {total}")
    # A small PR packs into one leg; packing is deterministic.
    small = pr("tools/inbox/test.sh", "tools/tasks/test.sh")
    legs = json.loads(small.outputs()["e2e"])
    expect(
        len(legs) == 1 and set(legs[0]["shards"].split()) == {"inbox", "tasks"},
        f"two small leaves must share one leg: {legs}",
    )
    expect(
        small.outputs() == pr("tools/tasks/test.sh", "tools/inbox/test.sh").outputs(),
        "packing must not depend on path order",
    )
    expect(s.pack([], s.E2E_SECONDS, 4) == [], "nothing selected packs to no leg")
    # Rules must point at the suites that exist in the CI entry points.
    expect(
        set(s.INTEGRATION_SHARDS) <= case_labels(ROOT / "tools/ci/integration.sh"),
        "INTEGRATION_SHARDS contains a shard tools/ci/integration.sh does not run",
    )
    expect(
        set(s.E2E_SHARDS) <= case_labels(ROOT / "tools/ci/e2e.sh"),
        "E2E_SHARDS contains a shard tools/ci/e2e.sh does not run",
    )
    expect(
        set(s.EMDASH_GROUPS) <= case_labels(ROOT / "tools/ci/emdash.sh"),
        "EMDASH_GROUPS contains a group tools/ci/emdash.sh does not run",
    )
    known = s.everything() | {s.SMOKE}
    for name, suites in (*s.AREA_SUITES.items(), *s.PREFIX_SUITES):
        expect(not suites - known, f"area {name} names unknown suites {suites - known}")
    for name, owned in s.E2E_OWNERS.items():
        expect(set(owned) <= set(s.E2E_SHARDS), f"area {name} names an unknown leaf")
    for rule in s.RULES:
        if rule.suites != s.ALL:
            unknown = set(rule.suites) - known
            expect(not unknown, f"rule {rule.reason!r} names unknown suites {unknown}")
        # A renamed directory must not silently stop selecting its suite.
        for pattern in rule.patterns:
            prefix = pattern.split("*", 1)[0].rstrip("/")
            if prefix and "/" in pattern and not pattern.startswith("**"):
                base = prefix if pattern.endswith("/**") else str(Path(prefix).parent)
                expect(
                    (ROOT / base).exists(),
                    f"rule {rule.reason!r}: {pattern} matches nothing",
                )
    # Glob semantics.
    expect(
        s.matches("a/b/c.md", ["**/*.md"]) and s.matches("c.md", ["**/*.md"]),
        "** spans depth",
    )
    expect(
        not s.matches("tools/ci2/x", ["tools/ci/**"]), "** must not leak into siblings"
    )
    expect(
        not s.matches("tests/e2e/sub/x.spec.mjs", ["tests/e2e/*.spec.mjs"]),
        "* is one segment",
    )

    # Survey legs: every shard exactly once, the survey-stack shards packed,
    # the nightly recovery shards alone and only on schedule and dispatch.
    for event, with_nightly in (
        ("push", False),
        ("schedule", True),
        ("workflow_dispatch", True),
    ):
        survey_legs = json.loads(s.select(event, []).outputs()["survey_legs"])
        packed_shards = [x for leg in survey_legs for x in leg["shards"].split()]
        want_shards = [*s.SURVEY_SHARDS, *(s.SURVEY_NIGHTLY if with_nightly else ())]
        expect(
            sorted(packed_shards) == sorted(want_shards),
            f"{event}: survey legs {survey_legs}",
        )
        extra = len(s.SURVEY_NIGHTLY) if with_nightly else 0
        expect(
            len(survey_legs) == s.MAX_BINS["surveys"] + extra,
            f"{event}: {len(survey_legs)} survey legs",
        )
        for leg in survey_legs:
            leg_names = set(leg["shards"].split())
            profile = "journey" if "journey" in leg["shards"].split() else "survey"
            expect(leg["bootstrap"] == profile, f"survey leg bootstrap: {leg}")
            expect(
                not (leg_names & set(s.SURVEY_NIGHTLY)) or len(leg_names) == 1,
                f"a nightly survey shard runs alone: {leg}",
            )
    expect(
        set(s.SURVEY_SECONDS) == set(s.SURVEY_SHARDS),
        "SURVEY_SECONDS must list every survey-stack shard",
    )
    survey_full = s.select("pull_request", ["x.py"], full_ci=True)
    expect(
        len(json.loads(survey_full.outputs()["survey_legs"])) == s.MAX_BINS["surveys"],
        "full-ci runs the survey legs without the nightly shards",
    )
    expect(
        len(json.loads(pr("src/leonaid/modules/surveys/x.py").outputs()["survey_legs"]))
        == s.MAX_BINS["surveys"],
        "a survey change runs the survey legs before the merge",
    )
    cli = (ROOT / "leonaid").read_text(encoding="utf-8")
    body = cli.split("test_surveys() {\n")[1].split("\n}\n")[0]
    shard_body = cli.split("test_survey_shard() {\n")[1].split("\n}\n")[0]
    for shard in (*s.SURVEY_SHARDS, *s.SURVEY_NIGHTLY):
        in_case = re.search(rf"(?m)^\s+{re.escape(shard)}\)", body + shard_body)
        listed = re.search(rf"\| {re.escape(shard)}\b|\b{re.escape(shard)} \|", body)
        expect(
            in_case is not None or listed is not None,
            f"./leonaid test-surveys does not know the shard {shard}",
        )

    # Recovery proofs: nightly every command; on a pull request and with
    # full-ci the commands whose operator inputs changed (E-072).
    def commands(selection: s.Selection) -> list[str]:
        """The selected commands; each must come with all of its parts."""
        jobs: list[str] = json.loads(selection.outputs()["recovery"])
        result = list(dict.fromkeys(job.split()[0] for job in jobs))
        expect(
            jobs
            == [
                f"{command} {part}".strip()
                for command in result
                for part in s.RECOVERY_PARTS.get(command, ("",))
            ],
            f"every part of a selected proof runs once: {jobs}",
        )
        return result

    def golden_parts(selection: s.Selection) -> list[str]:
        result: list[str] = json.loads(selection.outputs()["golden_parts"])
        return result

    both = ["primary", "repeat"]
    for path, parts in (
        ("packages/features/src/invoices/list.tsx", ["primary"]),
        ("src/leonaid/platform/http.py", ["primary"]),
        ("migrations/versions/0052_x.py", both),
        ("tools/seed/golden.py", both),
        ("infra/compose/compose.yml", both),
        ("tests/fixtures/golden/v1/dataset.json", both),
    ):
        expect(golden_parts(pr(path)) == parts, f"{path}: golden parts != {parts}")
    for every in (
        s.select("schedule", []),
        s.select("pull_request", ["src/leonaid/platform/http.py"], full_ci=True),
    ):
        expect(golden_parts(every) == both, "a complete run proves both")

    for event in ("schedule", "workflow_dispatch"):
        expect(
            commands(s.select(event, [])) == list(s.RECOVERY_COMMANDS),
            f"{event} runs every recovery command",
        )
    expect(commands(s.select("push", [])) == [], "a complete push leaves them nightly")
    narrow = pr("tools/pilot_import/importer.py")
    expect(
        commands(narrow) == ["test-pilot-import"]
        and stack_suites(flat(narrow)) == {key: [] for key in BINNED},
        f"an operator tool runs only its own proof: {sorted(narrow.suites)}",
    )
    broad_tool = pr("tools/pilot_deployment/doctor.py")
    expect(
        commands(broad_tool) == ["test-pilot-deployment", "test-pilot-install"]
        and stack_suites(flat(broad_tool)) == {key: [] for key in BINNED},
        "a shared pilot tool runs the proofs that use it and no stack suite",
    )
    expect(
        commands(pr("tools/backup/test.sh"))
        == [
            "test-backup",
            "test-pilot-release",
            "test-pilot-backup",
            "test-pilot-deployment",
            "test-pilot-install",
        ],
        "every proof that reads tools/backup runs",
    )
    expect(
        commands(pr("tools/upgrade/upgrade.sh")) == ["test-pilot-release"],
        "a pull request runs the recovery proofs of its paths before the merge",
    )
    expect(
        commands(s.select("pull_request", ["tools/upgrade/upgrade.sh"], full_ci=True))
        == ["test-pilot-release"],
        "full-ci runs the recovery proofs of the changed paths",
    )
    # The operator path set, derived from what each proof script runs.
    for path, proofs in (
        ("infra/compose/compose.yml", ["test-pilot-deployment", "test-pilot-install"]),
        ("infra/pilot/compose.yml", ["test-pilot-deployment", "test-pilot-install"]),
        (
            "infra/twenty/start.sh",
            ["test-pilot-release", "test-pilot-deployment", "test-pilot-install"],
        ),
        (
            "infra/upgrade/maintenance.sh",
            ["test-pilot-release", "test-pilot-deployment", "test-pilot-install"],
        ),
        ("infra/locks/images.env", ["test-pilot-release"]),
        ("infra/locks/external-systems.lock", ["test-pilot-release"]),
        (
            "infra/backup/cms-operators.yml",
            ["test-backup", "test-pilot-deployment", "test-pilot-install"],
        ),
        (
            "specs/leonaid-pilot/DECISIONS.md",
            ["test-pilot-deployment", "test-pilot-install"],
        ),
        ("infra/observability/pilot/rules.yml", ["test-pilot-install"]),
        ("tools/proxy/caddyfiles.py", ["test-pilot-install"]),
        ("tools/mail_relay/contract.py", ["test-mail-relay"]),
    ):
        expect(
            commands(pr(path)) == proofs, f"{path}: {commands(pr(path))} != {proofs}"
        )
    # What the stack suites of the same pull request prove (every proof
    # builds the images from HEAD), and the dev Compose files, start none.
    for path in (
        "migrations/versions/0052_x.py",
        "src/leonaid/platform/http.py",
        "apps/web/src/app.tsx",
        "infra/compose/Dockerfile.core",
        "infra/compose/start-api.sh",
        "infra/locks/browser-artifacts.lock",
        "infra/restic/image/Dockerfile",
        "infra/pilot/LEGAL-CONFIGURATION-RUNBOOK.md",
        "infra/backup/README.md",
        "infra/upgrade/README.md",
        "tools/testing/shared_stack.py",
        ".github/workflows/ci.yml",
        "package.json",
    ):
        expect(commands(pr(path)) == [], f"{path} must not start a recovery proof")
    expect(
        set(s.RECOVERY_OWNERS) == set(s.RECOVERY_COMMANDS),
        "RECOVERY_OWNERS must name every recovery command",
    )
    for command, patterns in s.RECOVERY_OWNERS.items():
        expect(
            f"\n  {command})" in cli,
            f"./leonaid has no command {command}",
        )
        for pattern in patterns:
            expect(
                (ROOT / pattern.removesuffix("/**")).exists(),
                f"RECOVERY_OWNERS[{command!r}]: {pattern} matches nothing",
            )
    for command in s.CLI_PROOFS:
        expect(command in s.RECOVERY_COMMANDS, f"CLI_PROOFS: unknown {command}")

    # The leonaid CLI: only a change in an operator function or command arm
    # starts the proofs that drive those commands.
    old = "\n".join(
        (
            "#!/bin/sh",  # 1
            "compose() {",  # 2
            "  docker compose",  # 3
            "}",  # 4
            "pilot_deploy() {",  # 5
            "  compose up",  # 6
            "}",  # 7
            'case "$1" in',  # 8
            "  check)",  # 9
            "    check_all",  # 10
            "    ;;",  # 11
            "  pilot-install|pilot-x)",  # 12
            "    pilot_install",  # 13
            "    ;;",  # 14
            "esac",  # 15
            "pilot_release_migrate() (",  # 16
            "  set -eu",  # 17
            ")",  # 18
            "usage() {",  # 19
            "  echo usage",  # 20
            "}",  # 21
        )
    )
    units = s.shell_units(old)
    expect(
        units[3] == "compose"
        and units[6] == "pilot_deploy"
        and units[8] == ""
        and units[10] == "check"
        and units[13] == "pilot-install|pilot-x"
        and units[17] == "pilot_release_migrate"
        and units[18] == "pilot_release_migrate"
        and units[20] == "usage",
        f"shell units by line: {units}",
    )
    for diff, touched in (
        ("@@ -3 +3 @@\n-  docker compose\n+  docker compose -p x\n", {"compose"}),
        ("@@ -6,0 +7 @@\n+  echo deploy\n", {"pilot_deploy"}),
        ("@@ -10 +9,0 @@\n-    check_all\n", {"check"}),
        ("@@ -13 +13 @@\n", {"pilot-install|pilot-x"}),
        ("@@ -17 +17 @@\n", {"pilot_release_migrate"}),
    ):
        new = (
            old
            if "+7 " not in diff
            else old.replace("  compose up\n", "  compose up\n  echo deploy\n")
        )
        units_got = set(s.changed_units(old, new, diff))
        expect(
            units_got == touched, f"changed units of {diff!r}: {units_got} != {touched}"
        )
    # The real CLI: every line inside a top-level function definition (brace
    # or subshell body) belongs to that function.
    cli_lines = cli.splitlines()
    cli_units_by_line = s.shell_units(cli)
    opener = re.compile(r"^([A-Za-z_]\w*)\(\)\s*([({])")
    functions = 0
    for number, line in enumerate(cli_lines, start=1):
        found = opener.match(line)
        if not found:
            continue
        functions += 1
        closer = "}" if found.group(2) == "{" else ")"
        end = next(
            i for i in range(number, len(cli_lines) + 1) if cli_lines[i - 1] == closer
        )
        function_units = set(cli_units_by_line[number : end + 1])
        expect(
            function_units == {found.group(1)},
            f"leonaid {found.group(1)}() lines {number}-{end}: units {function_units}",
        )
    expect(functions >= 100, f"leonaid: only {functions} functions found")
    expect(
        cli_units_by_line[cli_lines.index("pilot_release_migrate() (") + 2]
        == "pilot_release_migrate",
        "a subshell-bodied operator function is its own unit",
    )
    for unit, ops in (
        ("pilot_deploy", True),
        ("pilot-install|pilot-x", True),
        ("upgrade_release", True),
        ("upgrade", True),
        ("crm-admin", True),
        ("backup", True),
        ("restore", True),
        ("compose", False),
        ("check", False),
        ("test-pilot-install", False),
        ("test-backup", False),
        ("repair_crm_match_keys", False),
        ("", False),
    ):
        expect(s.ops_unit(unit) == ops, f"ops_unit({unit!r}) must be {ops}")
    dev_cli = s.select("pull_request", ["leonaid"], cli_units=frozenset({"seed"}))
    expect(
        commands(dev_cli) == [] and broad(dev_cli),
        f"a CLI command of the stack suites is shared, without operator proofs: "
        f"{commands(dev_cli)}",
    )
    ops_cli = s.select(
        "pull_request", ["leonaid"], cli_units=frozenset({"check", "pilot_deploy"})
    )
    expect(
        commands(ops_cli) == list(s.CLI_PROOFS),
        f"an operator CLI change runs the pilot proofs: {commands(ops_cli)}",
    )
    expect(
        commands(pr("leonaid")) == list(s.CLI_PROOFS),
        "an unknown CLI diff (paths only) runs the pilot proofs",
    )

    if FAILURES:
        for failure in FAILURES:
            print(f"select-suites-test: ERROR: {failure}", file=sys.stderr)
        return 1
    print(
        "select-suites-test: OK: tiers, shared infra, docs-only, module-local and unknown paths"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
