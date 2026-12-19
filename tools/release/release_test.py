#!/usr/bin/env python3
"""Prove the CalVer release helpers and release.sh guards with real Git repos."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from tools.release import build_images, image_inputs, promote, provenance  # noqa: E402
from tools.release.release_assets import (  # noqa: E402
    ReleaseAssetError,
    image_pins,
    render_environment,
)

LIB = HERE / "release-lib.sh"
SCRIPT = HERE / "release.sh"
COMMIT = "a" * 40
# The CI tag of an image's inputs (tools/release/image_inputs.py).
SOURCE = "inputs-" + "d" * 40
REPOSITORY = "ghcr.io/bjoernschotte/leonaid"
SOURCE_DIGEST = "sha256:" + "b" * 64
OTHER_DIGEST = "sha256:" + "c" * 64


def git(repository: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class Repository:
    """A throwaway repository with a bare origin, like a real checkout."""

    def __init__(self, root: Path) -> None:
        self.origin = root / "origin.git"
        self.path = root / "work"
        subprocess.run(
            ["git", "init", "-q", "--bare", "-b", "main", str(self.origin)],
            check=True,
        )
        subprocess.run(
            ["git", "clone", "-q", str(self.origin), str(self.path)],
            check=True,
            capture_output=True,
        )
        git(self.path, "config", "user.email", "release-test@leonaid.invalid")
        git(self.path, "config", "user.name", "Release Test")
        git(self.path, "config", "tag.gpgSign", "false")
        git(self.path, "config", "commit.gpgSign", "false")
        git(self.path, "symbolic-ref", "HEAD", "refs/heads/main")

    def commit(self, message: str) -> str:
        git(self.path, "commit", "-q", "--allow-empty", "-m", message)
        return git(self.path, "rev-parse", "HEAD")

    def tag(self, name: str, ref: str = "HEAD") -> None:
        git(self.path, "tag", "-a", name, "-m", name, ref)

    def push(self) -> None:
        git(self.path, "push", "-q", "origin", "HEAD", "--tags")

    def lib(self, expression: str, month: str = "2026.11") -> str:
        result = subprocess.run(
            ["sh", "-c", f'. "{LIB}"; {expression}'],
            cwd=self.path,
            check=True,
            capture_output=True,
            text=True,
            env={**os.environ, "RELEASE_MONTH": month},
        )
        return result.stdout.strip()

    def release(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", str(SCRIPT), *arguments],
            cwd=self.path,
            capture_output=True,
            text=True,
            env={**os.environ, "RELEASE_MONTH": "2026.11"},
        )


class ReleaseLibraryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.repository = Repository(Path(self.directory.name))
        self.repository.commit("chore: start")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_first_release_of_a_month_is_one(self) -> None:
        self.assertEqual(self.repository.lib("next_version"), "2026.11.1")

    def test_next_release_counts_numerically_and_ignores_other_months(self) -> None:
        for tag in ("v2026.10.7", "v2026.11.1", "v2026.11.9", "v2026.11.10"):
            self.repository.tag(tag)
        self.assertEqual(self.repository.lib("next_version"), "2026.11.11")
        self.assertEqual(self.repository.lib("next_version 2026.10"), "2026.10.8")

    def test_gaps_are_not_refilled(self) -> None:
        self.repository.tag("v2026.11.3")
        self.assertEqual(self.repository.lib("next_version"), "2026.11.4")

    def test_month_has_no_leading_zero(self) -> None:
        month = subprocess.run(
            ["sh", "-c", f'. "{LIB}"; RELEASE_MONTH= release_month'],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        year, number = month.split(".")
        self.assertEqual(len(year), 4)
        self.assertFalse(number.startswith("0"))

    def test_fix_releases_count_on_top_of_their_release(self) -> None:
        self.repository.tag("v2026.11.1")
        self.assertEqual(self.repository.lib("next_fix 2026.11.1"), "2026.11.1.1")
        self.repository.tag("v2026.11.1.1")
        self.repository.tag("v2026.11.1.2")
        self.repository.tag("v2026.11.10.5")
        self.assertEqual(self.repository.lib("next_fix 2026.11.1"), "2026.11.1.3")

    def test_last_tag_sorts_by_version_and_only_merged_tags(self) -> None:
        first = self.repository.commit("feat: one")
        self.repository.tag("v2026.11.2", first)
        self.repository.tag("v2026.11.10", first)
        self.repository.tag("not-a-release", first)
        git(self.repository.path, "checkout", "-q", "-b", "side")
        self.repository.commit("feat: side")
        self.repository.tag("v2026.12.1")
        git(self.repository.path, "checkout", "-q", "main")
        self.assertEqual(self.repository.lib("last_tag HEAD"), "v2026.11.10")

    def test_notes_group_conventional_commits(self) -> None:
        start = git(self.repository.path, "rev-parse", "HEAD")
        self.repository.commit("feat(worker): loop health")
        self.repository.commit("fix: static fallback")
        self.repository.commit("security: drop authlib")
        self.repository.commit("feat!: new env format")
        self.repository.commit("docs: runbook")
        self.repository.commit("chore(release): ignored")
        self.repository.commit("plain message")
        notes = self.repository.lib(f"release_notes {start} HEAD")
        sections = [line for line in notes.splitlines() if line.startswith("### ")]
        self.assertEqual(
            sections,
            [
                "### Breaking changes",
                "### Features",
                "### Fixes",
                "### Security",
                "### Other",
            ],
        )
        self.assertIn("- **worker:** loop health (", notes)
        self.assertIn("- docs: runbook (", notes)
        self.assertIn("- plain message (", notes)
        self.assertNotIn("ignored", notes)


class ReleaseScriptTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.repository = Repository(Path(self.directory.name))
        self.repository.commit("feat: first feature")
        self.repository.push()

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_dry_run_on_main_shows_next_version_and_notes(self) -> None:
        self.repository.tag("v2026.11.1")
        self.repository.commit("fix: second")
        self.repository.push()
        result = self.repository.release("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("LeonAid 2026.11.2 (since v2026.11.1)", result.stdout)
        self.assertIn("### Fixes", result.stdout)
        self.assertNotIn("first feature", result.stdout)

    def test_refuses_dirty_tree(self) -> None:
        (self.repository.path / "untracked.txt").write_text("x", encoding="utf-8")
        result = self.repository.release("--dry-run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uncommitted changes", result.stderr)

    def test_refuses_unpushed_head(self) -> None:
        self.repository.commit("feat: local only")
        result = self.repository.release("--dry-run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HEAD is not origin/main", result.stderr)

    def test_refuses_other_branches(self) -> None:
        git(self.repository.path, "checkout", "-q", "-b", "feature/x")
        git(self.repository.path, "push", "-q", "-u", "origin", "feature/x")
        result = self.repository.release("--dry-run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("releases come from main or release/YYYY.M.N", result.stderr)

    def test_fix_release_branch_numbers_on_top_of_its_base(self) -> None:
        self.repository.tag("v2026.11.1")
        git(self.repository.path, "checkout", "-q", "-b", "release/2026.11.1")
        self.repository.commit("fix: backported")
        git(
            self.repository.path,
            "push",
            "-q",
            "-u",
            "origin",
            "release/2026.11.1",
            "--tags",
        )
        result = self.repository.release("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("LeonAid 2026.11.1.1 (since v2026.11.1)", result.stdout)

    def test_fresh_release_branch_has_nothing_to_release(self) -> None:
        self.repository.tag("v2026.11.1")
        git(self.repository.path, "checkout", "-q", "-b", "release/2026.11.1")
        git(
            self.repository.path,
            "push",
            "-q",
            "-u",
            "origin",
            "release/2026.11.1",
            "--tags",
        )
        result = self.repository.release("--dry-run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("nothing to release", result.stderr)

    def test_tagged_head_resumes_instead_of_tagging_again(self) -> None:
        self.repository.tag("v2026.11.1")
        self.repository.push()
        result = self.repository.release("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2026.11.1 is tagged already: resuming", result.stdout)

    def test_resume_pushes_a_missing_tag_and_starts_no_second_workflow(self) -> None:
        self.repository.tag("v2026.11.1")
        marker = Path(self.directory.name) / "workflow-started"
        result = subprocess.run(
            ["sh", str(SCRIPT)],
            cwd=self.repository.path,
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "RELEASE_MONTH": "2026.11",
                "RELEASE_WORKFLOW_COMMAND": f"touch {marker}",
            },
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("pushed v2026.11.1", result.stdout)
        self.assertIn(
            "refs/tags/v2026.11.1",
            git(self.repository.path, "ls-remote", "--tags", "origin"),
        )
        self.assertFalse(marker.exists(), "the tag push already starts the workflow")

    def release_with_checks(self, *runs: str) -> subprocess.CompletedProcess[str]:
        """A real release run with these check runs and a logged-in gh that
        finds no security-remediation issue."""
        root = Path(self.directory.name)
        checks = root / "check-runs.tsv"
        checks.write_text("".join(f"{run}\n" for run in runs), encoding="utf-8")
        bin_directory = root / "bin"
        bin_directory.mkdir(exist_ok=True)
        fake_gh = bin_directory / "gh"
        fake_gh.write_text(
            "#!/bin/sh\n"
            'case "$1 $2" in\n'
            '  "auth status"|"issue list") exit 0 ;;\n'
            "esac\n"
            'echo "unexpected gh $*" >&2\n'
            "exit 1\n",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)
        return subprocess.run(
            ["sh", str(SCRIPT)],
            cwd=self.repository.path,
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "PATH": f"{bin_directory}:{os.environ['PATH']}",
                "RELEASE_MONTH": "2026.11",
                "RELEASE_CHECK_RUNS": str(checks),
            },
        )

    def test_releases_only_with_a_successful_ci_gate(self) -> None:
        result = self.release_with_checks(
            "Lint and types\tcompleted\tsuccess",
            "CI gate\tcompleted\tsuccess",
            "Upgrade rehearsal\tcompleted\tsuccess",
            "E2E 1/2\tcompleted\tskipped",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("pushed v2026.11.1", result.stdout)

    def test_refuses_without_the_ci_gate(self) -> None:
        # The edge channel publishes before the checks finish: green other
        # checks without the gate (an edge-only commit) are not enough.
        cases = {
            "no successful CI gate": (
                "Edge channel\tcompleted\tsuccess",
                "Documentation\tcompleted\tsuccess",
            ),
            "CI failed": (
                "Edge channel\tcompleted\tsuccess",
                "CI gate\tcompleted\tfailure",
            ),
            "CI still runs": (
                "Edge channel\tcompleted\tsuccess",
                "CI gate\tin_progress\t",
            ),
            "no CI checks found": (),
            # The newest release must have upgraded to this build first.
            "no successful upgrade rehearsal": (
                "Edge channel\tcompleted\tsuccess",
                "CI gate\tcompleted\tsuccess",
            ),
        }
        for expected, runs in cases.items():
            with self.subTest(expected=expected):
                result = self.release_with_checks(*runs)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)
                self.assertEqual(
                    git(self.repository.path, "tag", "-l", "v*"), "", "no tag"
                )


class FakeRegistry:
    """Tags as a dict; tag() copies the digest a reference points at."""

    def __init__(self, tags: dict[str, str]) -> None:
        self.tags = dict(tags)
        self.created: list[str] = []

    def digest(self, reference: str) -> str | None:
        if "@" in reference:
            return reference.split("@", 1)[1]
        return self.tags.get(reference)

    def tag(self, source: str, target: str) -> None:
        self.created.append(target)
        self.tags[target] = source.split("@", 1)[1]


class Attested:
    """What main's Build job attested: (repository, digest, key) triples."""

    def __init__(self, subjects: object = ()) -> None:
        self.subjects: set[tuple[str, str, str]] = set(subjects)  # type: ignore[call-overload]
        self.checked: list[tuple[str, str, str]] = []

    def verify(self, repository: str, digest: str, key: str) -> str | None:
        self.checked.append((repository, digest, key))
        if (repository, digest, key) in self.subjects:
            return None
        return "no attestation by main's Build job"

    @classmethod
    def tags(cls, registry: FakeRegistry) -> "Attested":
        """Every inputs-<hash> tag of REGISTRY as if main had built it."""
        return cls(
            (reference.rsplit(":", 1)[0], digest, reference.rsplit(":", 1)[1])
            for reference, digest in registry.tags.items()
            if ":inputs-" in reference
        )

    def sign(self, predicate_file: Path) -> None:
        """The attest job: sign what build_images.py --attest wrote."""
        text = predicate_file.read_text(encoding="utf-8")
        for image in json.loads(text)["images"] if text else []:
            self.subjects.add((image["repository"], image["digest"], image["key"]))


def bake_print(names: tuple[str, ...]) -> dict[str, object]:
    """The shape of `docker buildx bake --print` for the release file."""
    return {
        "group": {"default": {"targets": ["image"]}, "image": {"targets": list(names)}},
        "target": {
            name: {
                "context": ".",
                "dockerfile": f"Dockerfile.{name}",
                "tags": [f"{REPOSITORY}/{name}:dev"],
            }
            for name in sorted(names)
        },
    }


def sources(names: tuple[str, ...]) -> dict[str, str]:
    return {name: SOURCE for name in names}


class ImageRepository:
    """A git repository with one Dockerfile per image, as bake_print names them."""

    def __init__(self, root: Path, names: tuple[str, ...]) -> None:
        self.path = root / "images"
        self.path.mkdir()
        git(self.path, "init", "-q", "-b", "main")
        git(self.path, "config", "user.email", "release-test@leonaid.invalid")
        git(self.path, "config", "user.name", "Release Test")
        git(self.path, "config", "commit.gpgSign", "false")
        for path in image_inputs.PROCEDURE:
            self.write(path, f"// {path}\n")
        self.write(image_inputs.CI_WORKFLOW, "jobs:\n  build:\n    name: Build\n")
        for name in names:
            self.write(
                f"Dockerfile.{name}",
                f"FROM docker.io/library/busybox@sha256:{'0' * 64}\n"
                f"COPY {name} ./{name}\n",
            )
            self.write(f"{name}/main.txt", name)
        self.commit()

    def write(self, path: str, text: str) -> None:
        target = self.path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self) -> str:
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "--allow-empty", "-m", "images")
        return git(self.path, "rev-parse", "HEAD")


class PromoteTest(unittest.TestCase):
    names = ("core", "survey-validator")

    def images(self) -> dict[str, str]:
        return promote.release_images(bake_print(self.names))

    def pushed(self, **extra: str) -> FakeRegistry:
        tags = {f"{REPOSITORY}/{name}:{SOURCE}": SOURCE_DIGEST for name in self.names}
        return FakeRegistry({**tags, **extra})

    def provenance(self) -> Attested:
        return Attested(
            (f"{REPOSITORY}/{name}", SOURCE_DIGEST, SOURCE) for name in self.names
        )

    def run_promote(self, registry: FakeRegistry, **options: object) -> dict[str, str]:
        return promote.promote(
            self.images(),
            registry,
            sources=sources(self.names),
            provenance=self.provenance(),
            commit=COMMIT,
            version="2026.11.1",
            log=lambda _: None,
            **options,  # type: ignore[arg-type]
        )

    def test_bake_file_is_the_image_list_and_the_template_has_every_key(self) -> None:
        bake = (HERE / "docker-bake.hcl").read_text(encoding="utf-8")
        match = re.search(r"name = \[([^\]]*)\]", bake)
        assert match is not None
        names = re.findall(r'"([a-z-]+)"', match.group(1))
        self.assertIn("campaign-site", names)
        template = (HERE.parents[1] / "infra/pilot/production.env.example").read_text(
            encoding="utf-8"
        )
        for name in names:
            with self.subTest(name=name):
                self.assertRegex(template, rf"(?m)^{promote.variable(name)}=")
        self.assertEqual(list(promote.release_images(bake_print(tuple(names)))), names)

    def test_promotes_every_image_by_digest_and_pins_it(self) -> None:
        registry = self.pushed()
        environment = self.run_promote(registry)
        self.assertEqual(
            registry.created,
            [f"{REPOSITORY}/{name}:2026.11.1" for name in self.names],
        )
        self.assertEqual(environment["LEONAID_SERVICE_VERSION"], "2026.11.1")
        self.assertEqual(environment["LEONAID_RELEASE_COMMIT"], COMMIT)
        self.assertEqual(
            environment["LEONAID_SURVEY_VALIDATOR_IMAGE"],
            f"{REPOSITORY}/survey-validator:2026.11.1@{SOURCE_DIGEST}",
        )

    def test_dry_run_checks_everything_and_tags_nothing(self) -> None:
        registry = self.pushed()
        environment = self.run_promote(registry, dry_run=True)
        self.assertEqual(registry.created, [])
        self.assertIn("LEONAID_CORE_IMAGE", environment)

    def test_missing_ci_images_fail_before_any_tag(self) -> None:
        registry = self.pushed()
        del registry.tags[f"{REPOSITORY}/survey-validator:{SOURCE}"]
        with self.assertRaisesRegex(
            ReleaseAssetError,
            f"main's Build job has not pushed images "
            f"\\(missing survey-validator:{SOURCE}\\)",
        ):
            self.run_promote(registry)
        self.assertEqual(registry.created, [])

    def test_refuses_to_overwrite_and_resumes_the_same_digest(self) -> None:
        registry = self.pushed(**{f"{REPOSITORY}/core:2026.11.1": OTHER_DIGEST})
        with self.assertRaisesRegex(ReleaseAssetError, "never replaced"):
            self.run_promote(registry)
        self.assertEqual(registry.created, [])
        # A rerun after a partial promotion only tags what is still missing.
        registry = self.pushed(**{f"{REPOSITORY}/core:2026.11.1": SOURCE_DIGEST})
        self.run_promote(registry)
        self.assertEqual(registry.created, [f"{REPOSITORY}/survey-validator:2026.11.1"])

    def test_edge_moves_the_main_tag_and_pins_it(self) -> None:
        registry = self.pushed(**{f"{REPOSITORY}/core:main": OTHER_DIGEST})
        environment = promote.promote(
            self.images(),
            registry,
            sources=sources(self.names),
            provenance=self.provenance(),
            commit=COMMIT,
            version="edge-aaaaaaa",
            tag="main",
            move=True,
            log=lambda _: None,
        )
        self.assertEqual(
            registry.created, [f"{REPOSITORY}/{name}:main" for name in self.names]
        )
        self.assertEqual(environment["LEONAID_SERVICE_VERSION"], "edge-aaaaaaa")
        self.assertEqual(
            environment["LEONAID_CORE_IMAGE"], f"{REPOSITORY}/core:main@{SOURCE_DIGEST}"
        )
        # Without --move the moving tag is refused like a release tag.
        with self.assertRaisesRegex(ReleaseAssetError, "never replaced"):
            promote.promote(
                self.images(),
                self.pushed(**{f"{REPOSITORY}/core:main": OTHER_DIGEST}),
                sources=sources(self.names),
                provenance=self.provenance(),
                commit=COMMIT,
                version="edge-aaaaaaa",
                tag="main",
                log=lambda _: None,
            )
        with self.assertRaisesRegex(ReleaseAssetError, "not a version of commit"):
            promote.promote(
                self.images(),
                self.pushed(),
                sources=sources(self.names),
                provenance=self.provenance(),
                commit=COMMIT,
                version="edge-bbbbbbb",
            )

    def test_a_tag_that_reads_back_differently_fails(self) -> None:
        class Drifting(FakeRegistry):
            def tag(self, source: str, target: str) -> None:
                super().tag(source, target)
                self.tags[target] = OTHER_DIGEST

        registry = Drifting(self.pushed().tags)
        with self.assertRaisesRegex(ReleaseAssetError, "reads back"):
            self.run_promote(registry)

    def test_refuses_unattested_digests_before_any_tag(self) -> None:
        registry = self.pushed()
        attested = self.provenance()
        attested.subjects.discard((f"{REPOSITORY}/core", SOURCE_DIGEST, SOURCE))
        for options in ({}, {"move": True, "tag": "main", "version": "edge-aaaaaaa"}):
            with self.subTest(options=options):
                with self.assertRaisesRegex(
                    ReleaseAssetError,
                    f"did not attest .*{REPOSITORY}/core@{SOURCE_DIGEST} \\({SOURCE}\\)",
                ):
                    promote.promote(
                        self.images(),
                        registry,
                        sources=sources(self.names),
                        provenance=attested,
                        commit=COMMIT,
                        version=str(options.get("version", "2026.11.1")),
                        tag=options.get("tag"),  # type: ignore[arg-type]
                        move=bool(options.get("move")),
                        log=lambda _: None,
                    )
                self.assertEqual(registry.created, [])
        # Attested under another key (an older main image retagged) fails too.
        other = Attested(
            (f"{REPOSITORY}/{name}", SOURCE_DIGEST, "inputs-" + "0" * 40)
            for name in self.names
        )
        with self.assertRaisesRegex(ReleaseAssetError, "did not attest"):
            promote.resolve(self.images(), registry, sources(self.names), other)

    def test_resolve_verifies_every_image(self) -> None:
        attested = self.provenance()
        promote.resolve(self.images(), self.pushed(), sources(self.names), attested)
        self.assertEqual(
            sorted(attested.checked),
            sorted(
                (f"{REPOSITORY}/{name}", SOURCE_DIGEST, SOURCE) for name in self.names
            ),
        )

    def test_rejects_malformed_version_or_commit(self) -> None:
        for version, commit, message in (
            ("v2026.11.1", COMMIT, "neither CalVer"),
            ("2026.13.1", COMMIT, "neither CalVer"),
            ("2026.11.1", "abc", "40-character"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ReleaseAssetError, message):
                    promote.promote(
                        self.images(),
                        self.pushed(),
                        sources=sources(self.names),
                        provenance=self.provenance(),
                        commit=commit,
                        version=version,
                    )

    def test_docker_registry_tells_missing_from_broken(self) -> None:
        def runner(stdout: str, stderr: str, code: int) -> promote.Runner:
            return lambda arguments: subprocess.CompletedProcess(
                arguments, code, stdout, stderr
            )

        found = promote.DockerRegistry(
            runner(json.dumps({"digest": SOURCE_DIGEST}), "", 0)
        )
        self.assertEqual(found.digest("x:1"), SOURCE_DIGEST)
        missing = promote.DockerRegistry(runner("", "ERROR: x:1: not found", 1))
        self.assertIsNone(missing.digest("x:1"))
        broken = promote.DockerRegistry(runner("", "denied: unauthorized", 1))
        with self.assertRaisesRegex(ReleaseAssetError, "cannot inspect"):
            broken.digest("x:1")

    def keyed(self, repository: ImageRepository, commit: str) -> FakeRegistry:
        """The registry after CI pushed every image of COMMIT by its input key."""
        bake = bake_print(self.names)
        tags = image_inputs.keys(repository.path, commit, bake)
        return FakeRegistry(
            {f"{REPOSITORY}/{name}:{tags[name]}": SOURCE_DIGEST for name in self.names}
        )

    def test_cli_writes_the_release_env(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = ImageRepository(Path(directory), self.names)
            commit = git(repository.path, "rev-parse", "HEAD")
            bake = Path(directory) / "bake.json"
            bake.write_text(json.dumps(bake_print(self.names)), encoding="utf-8")
            output = Path(directory) / "release-images.env"
            arguments = [
                "--bake",
                str(bake),
                "--root",
                str(repository.path),
                "--commit",
                commit,
                "--version",
                "2026.11.1",
                "--output",
                str(output),
            ]
            registry = self.keyed(repository, commit)
            self.assertEqual(
                promote.main(arguments, registry, Attested.tags(registry)), 0
            )
            self.assertIn(
                f"LEONAID_CORE_IMAGE={REPOSITORY}/core:2026.11.1@{SOURCE_DIGEST}\n",
                output.read_text(encoding="utf-8"),
            )
            empty = FakeRegistry({})
            self.assertEqual(promote.main(arguments, empty, Attested()), 1)
            # Pushed under the key but not attested (a pull request build).
            self.assertEqual(promote.main(arguments, registry, Attested()), 1)

    def test_promotes_only_the_digests_the_vulnerability_gate_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = ImageRepository(Path(directory), self.names)
            commit = git(repository.path, "rev-parse", "HEAD")
            bake = Path(directory) / "bake.json"
            bake.write_text(json.dumps(bake_print(self.names)), encoding="utf-8")
            scanned = Path(directory) / "scanned.txt"
            common = [
                "--bake",
                str(bake),
                "--root",
                str(repository.path),
                "--commit",
                commit,
                "--version",
                "2026.11.1",
            ]
            registry = self.keyed(repository, commit)
            self.assertEqual(
                promote.main(
                    [*common, "--resolve", "--output", str(scanned)],
                    registry,
                    Attested.tags(registry),
                ),
                0,
            )
            self.assertEqual(registry.created, [])
            self.assertEqual(
                scanned.read_text(encoding="utf-8"),
                f"core={REPOSITORY}/core@{SOURCE_DIGEST}\n"
                f"survey-validator={REPOSITORY}/survey-validator@{SOURCE_DIGEST}\n",
            )
            output = Path(directory) / "release-images.env"
            release = [*common, "--output", str(output), "--expect", str(scanned)]
            moved = FakeRegistry(
                {
                    reference: "sha256:" + "e" * 64 if "/core:" in reference else digest
                    for reference, digest in registry.tags.items()
                }
            )
            self.assertEqual(promote.main(release, moved, Attested.tags(moved)), 1)
            self.assertEqual(moved.created, [])
            self.assertEqual(
                promote.main(release, registry, Attested.tags(registry)), 0
            )
            self.assertEqual(len(registry.created), 2)


class BuildImagesTest(unittest.TestCase):
    names = ("core", "web", "proxy")

    def images(self) -> dict[str, str]:
        return promote.release_images(bake_print(self.names))

    def builder(self, digest: str) -> tuple[list[list[str]], build_images.Builder]:
        calls: list[list[str]] = []

        def build(names: list[str]) -> dict[str, str]:
            calls.append(names)
            return {name: digest for name in names}

        return calls, build

    def ensure(
        self,
        registry: FakeRegistry,
        build: build_images.Builder,
        attested: Attested,
        untrusted: bool = False,
        log: list[str] | None = None,
    ) -> tuple[dict[str, str], list[str]]:
        lines = log if log is not None else []
        return build_images.ensure(
            self.images(),
            registry,
            sources(self.names),
            build,
            attested,
            log=lines.append,
            untrusted=untrusted,
        )

    def test_reuses_attested_input_tags_and_builds_only_the_missing(self) -> None:
        registry = FakeRegistry({f"{REPOSITORY}/core:{SOURCE}": OTHER_DIGEST})
        attested = Attested({(f"{REPOSITORY}/core", OTHER_DIGEST, SOURCE)})
        calls, build = self.builder(SOURCE_DIGEST)
        digests, built = self.ensure(registry, build, attested)
        self.assertEqual(calls, [["web", "proxy"]])
        self.assertEqual(built, ["web", "proxy"])
        self.assertEqual(
            digests,
            {"core": OTHER_DIGEST, "web": SOURCE_DIGEST, "proxy": SOURCE_DIGEST},
        )
        self.assertEqual(registry.tags[f"{REPOSITORY}/core:{SOURCE}"], OTHER_DIGEST)
        # Once the attest job signed them, the same inputs build nothing.
        for name in built:
            attested.subjects.add((f"{REPOSITORY}/{name}", SOURCE_DIGEST, SOURCE))
        calls, build = self.builder(SOURCE_DIGEST)
        self.assertEqual(self.ensure(registry, build, attested), (digests, []))
        self.assertEqual(calls, [])

    def test_main_rebuilds_and_replaces_an_unattested_input_tag(self) -> None:
        # A pull request build pushed web under main's key.
        registry = FakeRegistry({f"{REPOSITORY}/web:{SOURCE}": OTHER_DIGEST})
        attested = Attested(
            (f"{REPOSITORY}/{name}", OTHER_DIGEST, SOURCE) for name in ("core", "proxy")
        )
        registry.tags[f"{REPOSITORY}/core:{SOURCE}"] = OTHER_DIGEST
        registry.tags[f"{REPOSITORY}/proxy:{SOURCE}"] = OTHER_DIGEST
        calls, build = self.builder(SOURCE_DIGEST)
        log: list[str] = []
        digests, built = self.ensure(registry, build, attested, log=log)
        self.assertEqual((calls, built), ([["web"]], ["web"]))
        self.assertEqual(digests["web"], SOURCE_DIGEST)
        self.assertEqual(registry.tags[f"{REPOSITORY}/web:{SOURCE}"], SOURCE_DIGEST)
        warnings = [line for line in log if line.startswith("::warning")]
        self.assertTrue(warnings)
        self.assertIn(f"{REPOSITORY}/web:{SOURCE} = {OTHER_DIGEST}", warnings[0])

    def test_main_keeps_an_attested_tag_a_concurrent_main_run_set(self) -> None:
        registry = FakeRegistry({})
        attested = Attested({(f"{REPOSITORY}/web", OTHER_DIGEST, SOURCE)})

        def build(names: list[str]) -> dict[str, str]:
            # A concurrent main run tags web while this one builds.
            registry.tags[f"{REPOSITORY}/web:{SOURCE}"] = OTHER_DIGEST
            return {name: SOURCE_DIGEST for name in names}

        digests, built = self.ensure(registry, build, attested)
        self.assertEqual(digests["web"], OTHER_DIGEST)
        self.assertEqual(digests["core"], SOURCE_DIGEST)
        self.assertNotIn("web", built)
        self.assertNotIn(f"{REPOSITORY}/web:{SOURCE}", registry.created)

    def test_main_replaces_an_unattested_tag_pushed_while_it_builds(self) -> None:
        registry = FakeRegistry({})

        def build(names: list[str]) -> dict[str, str]:
            registry.tags[f"{REPOSITORY}/web:{SOURCE}"] = OTHER_DIGEST
            return {name: SOURCE_DIGEST for name in names}

        digests, built = self.ensure(registry, build, Attested())
        self.assertEqual(digests["web"], SOURCE_DIGEST)
        self.assertIn("web", built)
        self.assertEqual(registry.tags[f"{REPOSITORY}/web:{SOURCE}"], SOURCE_DIGEST)

    def test_untrusted_build_ignores_unattested_main_tags_and_never_writes_them(
        self,
    ) -> None:
        registry = FakeRegistry(
            {
                f"{REPOSITORY}/core:{SOURCE}": OTHER_DIGEST,
                f"{REPOSITORY}/web:{SOURCE}": OTHER_DIGEST,
            }
        )
        attested = Attested({(f"{REPOSITORY}/core", OTHER_DIGEST, SOURCE)})
        calls, build = self.builder(SOURCE_DIGEST)
        digests, built = self.ensure(registry, build, attested, untrusted=True)
        self.assertEqual(calls, [["web", "proxy"]])
        self.assertEqual(built, [])
        self.assertEqual(digests["core"], OTHER_DIGEST)
        self.assertEqual(digests["web"], SOURCE_DIGEST)
        self.assertEqual(
            sorted(registry.created),
            sorted(f"{REPOSITORY}/{name}:branch-{SOURCE}" for name in ("web", "proxy")),
        )
        self.assertEqual(registry.tags[f"{REPOSITORY}/web:{SOURCE}"], OTHER_DIGEST)
        # The branch's own image of the key is reused on its next run.
        calls, build = self.builder(SOURCE_DIGEST)
        self.ensure(registry, build, attested, untrusted=True)
        self.assertEqual(calls, [])

    def test_cli_builds_only_images_whose_inputs_changed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = ImageRepository(Path(directory), self.names)
            bake = Path(directory) / "bake.json"
            bake.write_text(json.dumps(bake_print(self.names)), encoding="utf-8")
            predicate = Path(directory) / "attest.json"
            arguments = [
                "--file",
                "unused.hcl",
                "--bake",
                str(bake),
                "--root",
                str(repository.path),
                "--metadata",
                str(Path(directory) / "metadata.json"),
            ]
            trusted = [*arguments, "--attest", str(predicate)]
            attested = Attested()
            # A pull request's build pushes tags main and the release never
            # resolve; it does not satisfy the trusted build below.
            untrusted = FakeRegistry({})
            calls, build = self.builder(OTHER_DIGEST)
            with contextlib.redirect_stdout(io.StringIO()):
                code = build_images.main(
                    [*arguments, "--untrusted"], untrusted, build, attested
                )
            self.assertEqual(code, 0)
            self.assertTrue(
                all(":branch-inputs-" in reference for reference in untrusted.created)
            )
            registry = FakeRegistry(dict(untrusted.tags))
            calls, build = self.builder(SOURCE_DIGEST)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = build_images.main(trusted, registry, build, attested)
            self.assertEqual(code, 0)
            self.assertEqual(calls, [list(self.names)])
            statement = json.loads(predicate.read_text(encoding="utf-8"))
            self.assertEqual(
                statement["commit"], git(repository.path, "rev-parse", "HEAD")
            )
            self.assertEqual(
                [(image["name"], image["digest"]) for image in statement["images"]],
                [(name, SOURCE_DIGEST) for name in self.names],
            )
            self.assertTrue(
                all(image["key"].startswith("inputs-") for image in statement["images"])
            )
            # Unsigned, the next main build would rebuild everything.
            attested.sign(predicate)
            self.assertEqual(
                output.getvalue().split(),
                [f"{name}={REPOSITORY}/{name}@{SOURCE_DIGEST}" for name in self.names],
            )
            self.assertTrue(
                all(
                    ":inputs-" in reference
                    for reference in registry.created
                    if reference not in untrusted.created
                )
            )
            # A docs change builds nothing; a change to web's sources builds web.
            repository.write("docs/readme.md", "docs")
            repository.commit()
            calls, build = self.builder(OTHER_DIGEST)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    build_images.main(trusted, registry, build, attested), 0
                )
            self.assertEqual(calls, [])
            self.assertEqual(predicate.read_text(encoding="utf-8"), "")
            repository.write("web/main.txt", "changed")
            repository.commit()
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(
                    build_images.main(trusted, registry, build, attested), 0
                )
            self.assertEqual(calls, [["web"]])
            attested.sign(predicate)
            self.assertIn(f"web={REPOSITORY}/web@{OTHER_DIGEST}", output.getvalue())
            self.assertIn(f"core={REPOSITORY}/core@{SOURCE_DIGEST}", output.getvalue())
            # A pull request of the same content reads main's images and
            # writes no tag at all.
            created = list(registry.created)
            calls, build = self.builder(OTHER_DIGEST)
            with contextlib.redirect_stdout(io.StringIO()):
                code = build_images.main(
                    [*arguments, "--untrusted"], registry, build, attested
                )
            self.assertEqual(code, 0)
            self.assertEqual(calls, [])
            self.assertEqual(registry.created, created)

            def broken(names: list[str]) -> dict[str, str]:
                return {}

            repository.write("core/main.txt", "changed")
            repository.commit()
            self.assertEqual(build_images.main(trusted, registry, broken, attested), 1)


class GitHubAttestationsTest(unittest.TestCase):
    """provenance.GitHubAttestations against a gh that answers like gh 2.85."""

    image = f"{REPOSITORY}/core"

    def gh(
        self,
        images: list[dict[str, str]],
        code: int = 0,
        stderr: str = "",
        predicate_type: str = provenance.PREDICATE_TYPE,
    ) -> tuple[list[list[str]], provenance.Runner]:
        calls: list[list[str]] = []
        output = [
            {
                "attestation": {},
                "verificationResult": {
                    "statement": {
                        "_type": "https://in-toto.io/Statement/v1",
                        "subject": [
                            {
                                "name": image["repository"],
                                "digest": {"sha256": "b" * 64},
                            }
                            for image in images
                        ],
                        "predicateType": predicate_type,
                        "predicate": provenance.predicate(
                            COMMIT,
                            [
                                (i["name"], i["repository"], i["digest"], i["key"])
                                for i in images
                            ],
                        ),
                    }
                },
            }
        ]

        def run(arguments: list[str]) -> subprocess.CompletedProcess[str]:
            calls.append(arguments)
            stdout = json.dumps(output) if code == 0 else ""
            return subprocess.CompletedProcess(arguments, code, stdout, stderr)

        return calls, run

    def entry(self, key: str = SOURCE, digest: str = SOURCE_DIGEST) -> dict[str, str]:
        return {"name": "core", "repository": self.image, "digest": digest, "key": key}

    def test_verifies_main_signer_and_the_key(self) -> None:
        calls, run = self.gh([self.entry()])
        checker = provenance.GitHubAttestations("BjoernSchotte/leonaid", run)
        self.assertIsNone(checker.verify(self.image, SOURCE_DIGEST, SOURCE))
        command = calls[0]
        self.assertEqual(
            command[:4],
            ["gh", "attestation", "verify", f"oci://{self.image}@{SOURCE_DIGEST}"],
        )
        for flag, value in (
            ("--repo", "BjoernSchotte/leonaid"),
            ("--signer-workflow", "BjoernSchotte/leonaid/.github/workflows/ci.yml"),
            ("--source-ref", "refs/heads/main"),
            ("--predicate-type", provenance.PREDICATE_TYPE),
            ("--format", "json"),
        ):
            self.assertEqual(command[command.index(flag) + 1], value)
        self.assertIn("--deny-self-hosted-runners", command)

    def test_refuses_another_key_digest_or_predicate(self) -> None:
        for images, predicate_type in (
            ([self.entry(key="inputs-" + "0" * 40)], provenance.PREDICATE_TYPE),
            ([self.entry(digest=OTHER_DIGEST)], provenance.PREDICATE_TYPE),
            ([self.entry()], "https://slsa.dev/provenance/v1"),
        ):
            with self.subTest(images=images, predicate_type=predicate_type):
                _, run = self.gh(images, predicate_type=predicate_type)
                checker = provenance.GitHubAttestations("o/r", run)
                problem = checker.verify(self.image, SOURCE_DIGEST, SOURCE)
                self.assertIsNotNone(problem)

    def test_a_failed_gh_verification_is_reported(self) -> None:
        _, run = self.gh([], 1, "Error: no attestations found\n")
        problem = provenance.GitHubAttestations("o/r", run).verify(
            self.image, SOURCE_DIGEST, SOURCE
        )
        self.assertEqual(
            problem, "no attestation by main's Build job (Error: no attestations found)"
        )

    def test_a_failed_trust_root_initialization_is_retried(self) -> None:
        _, good = self.gh([self.entry()])
        calls: list[list[str]] = []
        sleeps: list[float] = []

        def flaky(arguments: list[str]) -> subprocess.CompletedProcess[str]:
            calls.append(arguments)
            if len(calls) == 1:
                return subprocess.CompletedProcess(
                    arguments,
                    1,
                    "",
                    "Error: failed to choose verifier based on provided bundle issuer: "
                    "public good verifier is not available (initialization may have failed)\n",
                )
            return good(arguments)

        problem = provenance.GitHubAttestations("o/r", flaky, sleeps.append).verify(
            self.image, SOURCE_DIGEST, SOURCE
        )
        self.assertIsNone(problem)
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [2.0])

    def test_a_definite_refusal_is_not_retried(self) -> None:
        calls: list[list[str]] = []
        _, refuse = self.gh([], 1, "Error: no attestations found\n")

        def counted(arguments: list[str]) -> subprocess.CompletedProcess[str]:
            calls.append(arguments)
            return refuse(arguments)

        sleeps: list[float] = []
        problem = provenance.GitHubAttestations("o/r", counted, sleeps.append).verify(
            self.image, SOURCE_DIGEST, SOURCE
        )
        self.assertIsNotNone(problem)
        self.assertEqual((len(calls), sleeps), (1, []))

    def test_needs_the_repository(self) -> None:
        environment = dict(os.environ)
        os.environ.pop("GITHUB_REPOSITORY", None)
        try:
            with self.assertRaisesRegex(ValueError, "GITHUB_REPOSITORY"):
                provenance.GitHubAttestations()
        finally:
            os.environ.clear()
            os.environ.update(environment)


class ReleaseAssetsTest(unittest.TestCase):
    def test_render_replaces_each_key_once_and_requires_all(self) -> None:
        template = "# comment\nA=old\nB=keep\n"
        self.assertEqual(
            render_environment(template, {"A": "new"}),
            "# comment\nA=new\nB=keep\n",
        )
        with self.assertRaisesRegex(ReleaseAssetError, "lacks keys: C"):
            render_environment(template, {"C": "x"})
        with self.assertRaisesRegex(ReleaseAssetError, "appears twice"):
            render_environment("A=1\nA=2\n", {"A": "x"})

    def test_manifests_name_leonaid_images_by_digest_alone(self) -> None:
        # release-images.env keeps the tag; the manifests are created from
        # the env ./leonaid upgrade writes, which pins by digest alone.
        self.assertEqual(
            image_pins(
                {
                    "LEONAID_SERVICE_VERSION": "2026.11.1",
                    "LEONAID_CORE_IMAGE": f"{REPOSITORY}/core:2026.11.1@{SOURCE_DIGEST}",
                    "LEONAID_WEB_IMAGE": f"{REPOSITORY}/web@{SOURCE_DIGEST}",
                }
            ),
            {
                "LEONAID_SERVICE_VERSION": "2026.11.1",
                "LEONAID_CORE_IMAGE": f"{REPOSITORY}/core@{SOURCE_DIGEST}",
                "LEONAID_WEB_IMAGE": f"{REPOSITORY}/web@{SOURCE_DIGEST}",
            },
        )


if __name__ == "__main__":
    unittest.main(verbosity=1)
