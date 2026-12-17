#!/usr/bin/env python3
"""Promote the images CI built for a commit to a release version, by digest.

The CI Build job pushes every image of tools/release/docker-bake.hcl as
<repository>:tree-<git tree of the commit> (tools/release/build_images.py);
the pull request run that tested this tree used exactly these digests. This
resolves all of them first, refuses a tag that already names another
digest, points <repository>:<tag> at the same digest (docker buildx
imagetools create), reads every tag back and writes release-images.env with
<repository>:<tag>@<digest>.

  docker buildx bake --file tools/release/docker-bake.hcl --print > bake.json
  promote.py --bake bake.json --source tree-<tree> --commit SHA --version V
             [--tag T] --output images.env [--move | --dry-run]

A release uses its CalVer as version and tag. The edge channel uses version
edge-<short sha> and the moving tag main (--move). --dry-run resolves and
checks everything but tags nothing. A rerun after a partial promotion resumes:
a tag that already names the same digest is kept. Stdlib only; tools/release/release-files.sh
runs it on the runner's Python beside the Docker CLI.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Protocol

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.release.release_assets import (  # noqa: E402
    CALVER,
    COMMIT,
    DIGEST,
    ReleaseAssetError,
)

# The edge channel's version: edge-<first seven hex digits of the commit>.
EDGE = re.compile(r"^edge-[0-9a-f]{7}$")


class Registry(Protocol):
    def digest(self, reference: str) -> str | None:
        """Manifest digest of REFERENCE, None if the tag does not exist."""

    def tag(self, source: str, target: str) -> None:
        """Point tag TARGET at the manifest SOURCE (same registry)."""


Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def run(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(arguments, capture_output=True, text=True, check=False)


class DockerRegistry:
    """The registry as `docker buildx imagetools` sees it."""

    def __init__(self, runner: Runner = run) -> None:
        self.runner = runner

    def digest(self, reference: str) -> str | None:
        result = self.runner(
            [
                "docker",
                "buildx",
                "imagetools",
                "inspect",
                reference,
                "--format",
                "{{json .Manifest}}",
            ]
        )
        if result.returncode != 0:
            if "not found" in result.stderr.lower():
                return None
            raise ReleaseAssetError(
                f"cannot inspect {reference}: {result.stderr.strip()}"
            )
        digest = str(json.loads(result.stdout).get("digest", ""))
        if not DIGEST.fullmatch(digest):
            raise ReleaseAssetError(f"{reference}: invalid digest {digest!r}")
        return digest

    def tag(self, source: str, target: str) -> None:
        result = self.runner(
            ["docker", "buildx", "imagetools", "create", "--tag", target, source]
        )
        if result.returncode != 0:
            raise ReleaseAssetError(f"cannot tag {target}: {result.stderr.strip()}")


def release_images(bake: dict[str, Any]) -> dict[str, str]:
    """{image name: repository} in the order of the bake file's default group."""
    groups = bake.get("group", {})
    targets = bake.get("target", {})

    def expand(name: str) -> list[str]:
        if name in groups:
            return [t for member in groups[name]["targets"] for t in expand(member)]
        return [name]

    images: dict[str, str] = {}
    for name in expand("default"):
        tags = targets.get(name, {}).get("tags") or []
        if not tags:
            raise ReleaseAssetError(f"bake target {name} has no tag")
        images[name] = tags[0].rsplit(":", 1)[0]
    if not images:
        raise ReleaseAssetError("the bake file lists no images")
    return images


def variable(name: str) -> str:
    """Production env key of an image: campaign-site -> LEONAID_CAMPAIGN_SITE_IMAGE."""
    return f"LEONAID_{name.upper().replace('-', '_')}_IMAGE"


def promote(
    images: dict[str, str],
    registry: Registry,
    *,
    source: str,
    commit: str,
    version: str,
    tag: str | None = None,
    move: bool = False,
    dry_run: bool = False,
    log: Callable[[str], None] = print,
) -> dict[str, str]:
    """Tag every <repository>:<source> as <repository>:<tag>.

    TAG defaults to VERSION. Returns the release env (LEONAID_SERVICE_VERSION,
    LEONAID_RELEASE_COMMIT and <repository>:<tag>@<digest> per image).
    Nothing is tagged unless every source exists and, without MOVE (the edge
    channel's moving tag), no TAG names another digest.
    """
    tag = tag or version
    if not (CALVER.fullmatch(version) or EDGE.fullmatch(version)):
        raise ReleaseAssetError(
            f"version {version!r} is neither CalVer YYYY.M.N[.P] nor edge-<sha>"
        )
    if not COMMIT.fullmatch(commit):
        raise ReleaseAssetError("commit must be a full 40-character SHA")
    if EDGE.fullmatch(version) and not commit.startswith(version.removeprefix("edge-")):
        raise ReleaseAssetError(f"{version} is not a version of commit {commit}")
    sources = {
        name: registry.digest(f"{repository}:{source}")
        for name, repository in images.items()
    }
    missing = [name for name, digest in sources.items() if digest is None]
    if missing:
        raise ReleaseAssetError(
            f"main's Build job has not pushed images for {commit} "
            f"(missing {source}: {', '.join(missing)}); "
            "wait for or rerun its CI run"
        )
    pending = []
    for name, repository in images.items():
        existing = registry.digest(f"{repository}:{tag}")
        if existing == sources[name]:
            log(f"promote: {repository}:{tag} is promoted already")
        elif existing is None or move:
            pending.append(name)
        else:
            raise ReleaseAssetError(
                f"{repository}:{tag} exists already with another digest; "
                "release tags and images are never replaced"
            )
    for name in pending:
        repository = images[name]
        log(
            f"promote: {'would tag' if dry_run else 'tagging'} "
            f"{repository}:{tag} = {repository}@{sources[name]}"
        )
        if not dry_run:
            registry.tag(f"{repository}@{sources[name]}", f"{repository}:{tag}")
    if not dry_run:
        for name, repository in images.items():
            promoted = registry.digest(f"{repository}:{tag}")
            if promoted != sources[name]:
                raise ReleaseAssetError(
                    f"{repository}:{tag} reads back as {promoted}, "
                    f"expected {sources[name]}"
                )
    environment = {"LEONAID_SERVICE_VERSION": version, "LEONAID_RELEASE_COMMIT": commit}
    for name, repository in images.items():
        environment[variable(name)] = f"{repository}:{tag}@{sources[name]}"
    return environment


def main(argv: list[str] | None = None, registry: Registry | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--bake", type=Path, required=True, help="bake --print JSON")
    parser.add_argument("--source", required=True, help="tree-<git tree>")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", help="image tag to set (default: the version)")
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--move", action="store_true", help="let an existing tag move")
    mode.add_argument("--dry-run", action="store_true")
    arguments = parser.parse_args(argv)
    try:
        environment = promote(
            release_images(json.loads(arguments.bake.read_text(encoding="utf-8"))),
            registry or DockerRegistry(),
            source=arguments.source,
            commit=arguments.commit,
            version=arguments.version,
            tag=arguments.tag,
            move=arguments.move,
            dry_run=arguments.dry_run,
        )
        arguments.output.write_text(
            "".join(f"{key}={value}\n" for key, value in environment.items()),
            encoding="utf-8",
        )
    except (OSError, json.JSONDecodeError, KeyError, ReleaseAssetError) as error:
        print(f"promote: ERROR: {error}", file=sys.stderr)
        return 1
    print(f"promote: OK: wrote {arguments.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
