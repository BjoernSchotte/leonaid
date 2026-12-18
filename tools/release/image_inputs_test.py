#!/usr/bin/env python3
"""Prove the per-image input keys (tools/release/image_inputs.py).

The real Dockerfiles and bake file of this checkout are hashed at HEAD and at
trees derived from it (a scratch repository borrows this repository's objects
read-only), so the guard runs on exactly what CI builds.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from tools.release import image_inputs  # noqa: E402
from tools.testing.image_tags import BUILDS, RELEASE_IMAGES, Unsupported  # noqa: E402

DIGEST = "0" * 64
NAMES = ("core", "web", "pwa", "public", "proxy", "survey-validator", "campaign-site")


def git(directory: Path, *arguments: str, data: str | None = None, **env: str) -> str:
    return subprocess.run(
        ["git", "-C", str(directory), *arguments],
        check=True,
        capture_output=True,
        text=True,
        input=data,
        env={**os.environ, **env},
    ).stdout.strip()


def release_bake() -> dict[str, object]:
    """`docker buildx bake --print` of tools/release/docker-bake.hcl, as far
    as the keys read it: context and Dockerfile per image (the same values as
    the Compose builds in tools/testing/image_tags.py)."""
    builds = {
        RELEASE_IMAGES.get(service, service): build for service, build in BUILDS.items()
    }
    return {
        "group": {"default": {"targets": ["image"]}, "image": {"targets": list(NAMES)}},
        "target": {name: dict(builds[name]) for name in NAMES},
    }


class Scratch:
    """A bare repository that reads this checkout's objects and writes its own."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / "scratch.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.path)], check=True)
        objects = git(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir")
        (self.path / "objects/info/alternates").write_text(
            f"{objects}/objects\n", encoding="utf-8"
        )
        self.index = str(directory / "index")
        self.head = git(ROOT, "rev-parse", "HEAD^{tree}")

    def change(self, files: dict[str, str], base: str | None = None) -> str:
        """The tree BASE (default: HEAD's) with FILES written; returns its id."""
        env = {"GIT_INDEX_FILE": self.index}
        git(self.path, "read-tree", base or self.head, **env)
        for path, text in files.items():
            blob = git(self.path, "hash-object", "-w", "--stdin", data=text)
            git(
                self.path,
                "update-index",
                "--add",
                "--cacheinfo",
                f"100644,{blob},{path}",
                **env,
            )
        return git(self.path, "write-tree", **env)

    def keys(self, tree: str) -> dict[str, str]:
        return image_inputs.keys(self.path, tree, release_bake())


class RealImagesTest(unittest.TestCase):
    """The guard: every release image's inputs are complete and exact."""

    directory: tempfile.TemporaryDirectory[str]
    scratch: Scratch
    head: dict[str, str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.directory = tempfile.TemporaryDirectory()
        cls.scratch = Scratch(Path(cls.directory.name))
        cls.head = cls.scratch.keys(cls.scratch.head)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.directory.cleanup()

    def changed(self, files: dict[str, str]) -> set[str]:
        keys = self.scratch.keys(self.scratch.change(files))
        return {name for name in NAMES if keys[name] != self.head[name]}

    def test_every_release_image_has_a_complete_key(self) -> None:
        # Raises Unsupported for any source the key cannot account for: an
        # uncommitted COPY source, an unpinned base, a variable, a URL.
        self.assertEqual(list(self.head), list(NAMES))
        for name, key in self.head.items():
            with self.subTest(name=name):
                self.assertRegex(key, r"^inputs-[0-9a-f]{40}$")
        self.assertEqual(len(set(self.head.values())), len(NAMES))

    def test_the_bake_file_lists_the_same_images(self) -> None:
        bake = (ROOT / image_inputs.BAKE_FILE).read_text(encoding="utf-8")
        for name in NAMES:
            self.assertIn(f'"{name}"', bake)

    def test_docs_ci_and_tests_keep_every_key(self) -> None:
        self.assertEqual(
            self.changed(
                {
                    "README.md": "changed",
                    "apps/docs/src/content/docs/en/index.mdx": "changed",
                    ".github/workflows/docs.yml": "changed",
                    "tests/unit/test_new.py": "changed",
                    "tools/ci/README.md": "changed",
                    # Excluded by .dockerignore, though below a copied directory.
                    "apps/web/dist/index.html": "changed",
                }
            ),
            set(),
        )

    def test_a_change_rebuilds_exactly_the_images_that_read_it(self) -> None:
        cases = {
            "apps/web/src/new.ts": {"web"},
            "apps/pwa/src/new.ts": {"pwa"},
            "apps/public/src/new.ts": {"public", "campaign-site"},
            "apps/campaign-site/src/new.mjs": {"campaign-site"},
            "packages/ui/src/new.css": {"web", "pwa", "public", "campaign-site"},
            "packages/surveys/src/new.ts": {"web", "pwa", "public", "survey-validator"},
            "src/leonaid/new.py": {"core"},
            "migrations/versions/new.py": {"core"},
            "infra/compose/static-server.mjs": {"web", "pwa"},
            "infra/proxy/image/main.go": {"proxy"},
            # The workspace lockfile and manifests feed every Bun build.
            "bun.lock": {"web", "pwa", "public", "survey-validator", "campaign-site"},
            "uv.lock": {"core"},
            "infra/compose/Dockerfile.web": {"web"},
            # Not in the proxy's context (.dockerignore keeps four files).
            "infra/proxy/image/README.md": set(),
            ".dockerignore": set(NAMES) - {"proxy"},
            image_inputs.BAKE_FILE: set(NAMES),
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(self.changed({path: "changed\n"}), expected)

    def test_the_build_procedure_is_part_of_every_key(self) -> None:
        # A pull request that changes how images are built (and not what
        # they copy) must not get the keys of images built the old way.
        for path in image_inputs.PROCEDURE:
            with self.subTest(path=path):
                self.assertEqual(self.changed({path: "changed\n"}), set(NAMES))
        workflow = (ROOT / image_inputs.CI_WORKFLOW).read_text(encoding="utf-8")
        build = image_inputs.job_block(workflow, image_inputs.CI_BUILD_JOB)
        self.assertIn("name: Build", build)
        self.assertNotIn("name: Unit", build)
        changed_build = workflow.replace(
            build, build.replace("name: Build\n", "name: Build\n    env: {X: y}\n")
        )
        self.assertEqual(
            self.changed({image_inputs.CI_WORKFLOW: changed_build}), set(NAMES)
        )
        # Other jobs of ci.yml are not part of the keys.
        other = workflow.replace("name: Unit\n", "name: Unit\n    env: {X: y}\n", 1)
        self.assertNotEqual(other, workflow)
        self.assertEqual(self.changed({image_inputs.CI_WORKFLOW: other}), set())

    def test_core_does_not_read_the_frontends(self) -> None:
        self.assertNotIn("core", self.changed({"apps/web/package.json": "{}\n"}))


def write_procedure(write: object) -> None:
    """Minimal build procedure files, as every key needs them."""
    assert callable(write)
    for path in image_inputs.PROCEDURE:
        write(path, f"// {path}\n")
    write(image_inputs.CI_WORKFLOW, "jobs:\n  build:\n    name: Build\n")


class SyntheticTest(unittest.TestCase):
    """Edge cases of the Dockerfile and .dockerignore parsing."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "repository"
        self.path.mkdir()
        git(self.path, "init", "-q", "-b", "main")
        git(self.path, "config", "user.email", "inputs-test@leonaid.invalid")
        git(self.path, "config", "user.name", "Inputs Test")
        git(self.path, "config", "commit.gpgSign", "false")
        write_procedure(self.write)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def write(self, path: str, text: str) -> None:
        target = self.path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def key(self, dockerfile: str, context: str = ".") -> str:
        self.write(
            "Dockerfile" if context == "." else f"{context}/Dockerfile", dockerfile
        )
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "--allow-empty", "-m", "state")
        tree = image_inputs.Tree(self.path, "HEAD")
        return image_inputs.input_key(
            tree, {"context": context, "dockerfile": "Dockerfile"}
        )

    def test_wildcards_directories_and_ignore_rules(self) -> None:
        dockerfile = (
            f"FROM busybox@sha256:{DIGEST} AS build\n"
            "COPY lib/*.txt ./\n"
            "COPY data ./data\n"
            f"FROM busybox@sha256:{DIGEST}\n"
            "COPY --from=build /data /data\n"
        )
        self.write("lib/a.txt", "a")
        self.write("lib/b.md", "b")
        self.write("data/x", "x")
        self.write("data/skip/y", "y")
        self.write(".dockerignore", "data/skip\n")
        first = self.key(dockerfile)
        for path in ("lib/b.md", "data/skip/y", "other.txt"):
            with self.subTest(unread=path):
                self.write(path, "changed")
                self.assertEqual(self.key(dockerfile), first)
        for path in ("lib/a.txt", "data/x"):
            with self.subTest(read=path):
                self.write(path, "changed " + path)
                changed = self.key(dockerfile)
                self.assertNotEqual(changed, first)
                first = changed
        # The executable bit is part of the key.
        os.chmod(self.path / "data/x", 0o755)
        git(self.path, "update-index", "--chmod=+x", "data/x")
        self.assertNotEqual(self.key(dockerfile), first)

    def test_a_context_below_the_root_reads_only_its_own_files(self) -> None:
        dockerfile = f"FROM busybox@sha256:{DIGEST}\nCOPY . /src\n"
        self.write("image/main.go", "package main")
        self.write("image/.dockerignore", "*\n!Dockerfile\n!main.go\n")
        self.write("image/notes.md", "notes")
        first = self.key(dockerfile, "image")
        self.write("image/notes.md", "changed")
        self.write("outside.go", "changed")
        self.assertEqual(self.key(dockerfile, "image"), first)
        self.write("image/main.go", "package main // changed")
        self.assertNotEqual(self.key(dockerfile, "image"), first)

    def test_incomplete_inputs_are_errors(self) -> None:
        cases = {
            "not committed": f"FROM busybox@sha256:{DIGEST}\nCOPY missing ./\n",
            "not pinned": "FROM busybox:latest\nCOPY Dockerfile ./\n",
            "variable": f"FROM busybox@sha256:{DIGEST}\nARG X\nCOPY $X ./\n",
            "URL": f"FROM busybox@sha256:{DIGEST}\nADD https://example.org/x ./\n",
            "RUN --mount": f"FROM busybox@sha256:{DIGEST}\nRUN --mount=type=bind,target=/x true\n",
        }
        for label, dockerfile in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(Unsupported):
                    self.key(dockerfile)

    def test_cli_prints_one_key_per_image(self) -> None:
        self.key(f"FROM busybox@sha256:{DIGEST}\nCOPY Dockerfile ./\n")
        bake = Path(self.directory.name) / "bake.json"
        bake.write_text(
            '{"group": {"default": {"targets": ["one"]}},'
            ' "target": {"one": {"context": ".", "dockerfile": "Dockerfile"}}}',
            encoding="utf-8",
        )
        result = subprocess.run(
            [
                sys.executable,
                str(HERE / "image_inputs.py"),
                "--root",
                str(self.path),
                str(bake),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"^one inputs-[0-9a-f]{40}\n$")


if __name__ == "__main__":
    unittest.main(verbosity=1)
