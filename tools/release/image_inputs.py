#!/usr/bin/env python3
"""Input keys of the release images: <name>:inputs-<hash> per image.

The key of an image covers exactly what its build reads, as committed at a
git revision:

- the build procedure (PROCEDURE: the bake file with platform,
  attestations and labels, the builder scripts, the build-cache action and
  the Build job of ci.yml; a change rebuilds every image, so no image built
  by another procedure is reused under the same key),
- the image's build context and Dockerfile path,
- the Dockerfile text (base images are pinned by digest in it, OS package
  minimums too),
- the context's .dockerignore,
- every file the Dockerfile copies from the context (COPY/ADD sources after
  .dockerignore; COPY --from a stage or a pinned image reads no context
  file), as path, git mode and git object id.

The sources come from the Dockerfile itself (the parser of
tools/testing/image_tags.py), so there is no second list that could go
stale. Anything the parser cannot account for completely (a FROM without
digest, ADD of a URL, a variable in a source, a bind mount, a source that is
not committed) is an error: the image would otherwise keep an old key while
its content changes.

A change to docs, other CI or another image's sources keeps the key, so
tools/release/build_images.py reuses the image and the release pins the same
digest; Compose then leaves the service running. Stdlib and git only.

  image_inputs.py [--revision REV] BAKE_JSON   prints "<name> inputs-<hash>"
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import posixpath
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.testing.image_tags import (  # noqa: E402
    Unsupported,
    ignored,
    parse_ignore,
    sources,
)

BAKE_FILE = "tools/release/docker-bake.hcl"
# Everything that decides how an image is built besides its own inputs. Each
# is part of every key. ci.yml is hashed as its Build job only (CI_BUILD_JOB),
# so other CI changes keep the keys.
PROCEDURE = (
    BAKE_FILE,
    ".github/actions/build-cache/action.yml",
    "tools/ci/bake.sh",
    "tools/ci/bootstrap-prefetch.sh",
    "tools/ci/free-runner-disk.sh",
    "tools/release/build_images.py",
    "tools/release/image_inputs.py",
    "tools/release/promote.py",
    "tools/release/provenance.py",
    "tools/release/release_assets.py",
    "tools/testing/image_tags.py",
)
CI_WORKFLOW = ".github/workflows/ci.yml"
CI_BUILD_JOB = "build"
PREFIX = "inputs-"
# Bump to rebuild every image once (a change of the key's definition).
VERSION = "image-inputs-v1"
GITLINK = "160000"
SYMLINK = "120000"


class Tree:
    """The files of one git revision: path -> (mode, object id)."""

    def __init__(self, root: Path, revision: str) -> None:
        self.root = root
        self.revision = revision
        listing = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "-z", "--full-tree", revision],
            check=True,
            capture_output=True,
        ).stdout.decode("utf-8")
        self.files: dict[str, tuple[str, str]] = {}
        for entry in listing.split("\0"):
            if not entry:
                continue
            meta, path = entry.split("\t", 1)
            mode, _, oid = meta.split(" ")
            self.files[path] = (mode, oid)

    def text(self, path: str) -> str | None:
        if path not in self.files:
            return None
        return subprocess.run(
            ["git", "-C", str(self.root), "cat-file", "blob", self.files[path][1]],
            check=True,
            capture_output=True,
        ).stdout.decode("utf-8")

    def below(self, context: str) -> dict[str, tuple[str, str]]:
        """Files inside CONTEXT, keyed by their path relative to it."""
        if context == ".":
            return dict(self.files)
        prefix = context.rstrip("/") + "/"
        return {
            path[len(prefix) :]: value
            for path, value in self.files.items()
            if path.startswith(prefix)
        }


def _normalize(path: str) -> str:
    normalized = posixpath.normpath(path).lstrip("/")
    if normalized.startswith(".."):
        raise Unsupported(f"{path} leaves the build context")
    return "." if normalized in {"", "."} else normalized


def copied_files(
    files: dict[str, tuple[str, str]], source: str
) -> dict[str, tuple[str, str]]:
    """The context files one COPY source reads (before .dockerignore)."""
    pattern = _normalize(source)
    if pattern == ".":
        return dict(files)
    if any(character in pattern for character in "*?["):
        # Docker matches wildcards per path segment, files and directories.
        segments = pattern.split("/")
        roots = set()
        for path in files:
            parts = path.split("/")
            if len(parts) >= len(segments) and all(
                fnmatch.fnmatchcase(part, segment)
                for part, segment in zip(parts, segments)
            ):
                roots.add("/".join(parts[: len(segments)]))
    else:
        roots = {pattern}
    result = {}
    for match in roots:
        if match in files:
            if files[match][0] == SYMLINK:
                # Docker follows a symlink given as the source itself.
                raise Unsupported(f"COPY source {source} is a symlink")
            result[match] = files[match]
        for path, value in files.items():
            if path.startswith(match + "/"):
                result[path] = value
    if not result:
        raise Unsupported(f"COPY source {source} is not committed")
    return result


def job_block(workflow: str, job: str) -> str:
    """The lines of one job of a workflow file: from `  <job>:` under `jobs:`
    to the next job (two-space key) or top-level key."""
    lines = workflow.splitlines()
    try:
        start = lines.index(f"  {job}:", lines.index("jobs:"))
    except ValueError:
        raise Unsupported(f"{CI_WORKFLOW} has no job {job}") from None
    block = [lines[start]]
    for line in lines[start + 1 :]:
        # The job's own lines are indented by four or more spaces.
        if line.strip() and not line.startswith("    "):
            break
        block.append(line)
    return "\n".join(block).rstrip("\n") + "\n"


def procedure(tree: Tree) -> str:
    """The build procedure as one text: every PROCEDURE file and the Build job."""
    parts = []
    for path in PROCEDURE:
        text = tree.text(path)
        if text is None:
            raise Unsupported(f"{path} is not committed")
        parts.append(f"{path}\0{text}")
    workflow = tree.text(CI_WORKFLOW)
    if workflow is None:
        raise Unsupported(f"{CI_WORKFLOW} is not committed")
    parts.append(f"{CI_WORKFLOW}#{CI_BUILD_JOB}\0{job_block(workflow, CI_BUILD_JOB)}")
    return "\0".join(parts)


def input_key(tree: Tree, target: dict[str, Any]) -> str:
    """inputs-<hash> of one bake target at the tree's revision."""
    context = _normalize(str(target.get("context", ".")))
    dockerfile = _normalize(str(target.get("dockerfile", "Dockerfile")))
    dockerfile_path = dockerfile if context == "." else f"{context}/{dockerfile}"
    text = tree.text(dockerfile_path)
    if text is None:
        raise Unsupported(f"{dockerfile_path} is not committed")
    if tree.text(f"{dockerfile_path}.dockerignore") is not None:
        raise Unsupported("per-Dockerfile .dockerignore")
    ignore_path = ".dockerignore" if context == "." else f"{context}/.dockerignore"
    ignore_text = tree.text(ignore_path) or ""
    build_procedure = procedure(tree)
    patterns = parse_ignore(ignore_text)
    files = tree.below(context)
    entries: dict[str, tuple[str, str]] = {}
    for source in sources(text):
        for path, value in copied_files(files, source).items():
            if ignored(path, patterns):
                continue
            if value[0] == GITLINK:
                raise Unsupported(f"{path} is a submodule")
            entries[path] = value
    digest = hashlib.sha256()
    for part in (VERSION, build_procedure, context, dockerfile, text, ignore_text):
        digest.update(part.encode() + b"\0")
    for path in sorted(entries):
        mode, oid = entries[path]
        digest.update(f"{path}\0{mode}\0{oid}\0".encode())
    return PREFIX + digest.hexdigest()[:40]


def targets(bake: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Bake targets of the default group, in order."""
    groups = bake.get("group", {})
    all_targets = bake.get("target", {})

    def expand(name: str) -> list[str]:
        if name in groups:
            return [t for member in groups[name]["targets"] for t in expand(member)]
        return [name]

    return {name: all_targets.get(name, {}) for name in expand("default")}


def keys(root: Path, revision: str, bake: dict[str, Any]) -> dict[str, str]:
    """{image name: inputs-<hash>} of every release image at REVISION."""
    tree = Tree(root, revision)
    return {name: input_key(tree, target) for name, target in targets(bake).items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bake", type=Path, help="docker buildx bake --print JSON")
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--root", type=Path, default=ROOT)
    arguments = parser.parse_args(argv)
    try:
        bake = json.loads(arguments.bake.read_text(encoding="utf-8"))
        for name, key in keys(arguments.root, arguments.revision, bake).items():
            print(name, key)
    except (OSError, json.JSONDecodeError, subprocess.CalledProcessError) as error:
        print(f"image-inputs: ERROR: {error}", file=sys.stderr)
        return 1
    except Unsupported as error:
        print(f"image-inputs: ERROR: inputs incomplete: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
