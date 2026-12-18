#!/usr/bin/env python3
"""Promote the images CI built for a commit to a release version, by digest.

The CI Build job pushes every image of tools/release/docker-bake.hcl as
<repository>:inputs-<hash of its inputs at the commit>
(tools/release/build_images.py, tools/release/image_inputs.py); the pull
request run that tested this commit used exactly these digests. An image
whose inputs did not change keeps its key and so its digest from release to
release. This resolves all of them first, refuses any digest that main's
Build job did not attest (tools/release/provenance.py: a pull request build
could have pushed the tag), refuses a tag that already names another digest, points <repository>:<tag> at the same digest (docker buildx
imagetools create), reads every tag back and writes release-images.env with
<repository>:<tag>@<digest>. The tag there is for people and for the
verifier of installed releases (tools/pilot_release/upgrade.py of older
releases requires one); ./leonaid upgrade writes the pins into the operator
env file by digest alone (upgrade.py merge-pins), so the image reference of
an unchanged image stays the same and Compose does not recreate its
container.

  docker buildx bake --file tools/release/docker-bake.hcl --print > bake.json
  promote.py --bake bake.json --commit SHA --version V
             [--tag T] --output images.env [--move | --dry-run]
             [--expect scanned.txt]
  promote.py ... --resolve --output scanned.txt

--resolve only writes "<name>=<repository>@<digest>" per image (the words of
LEONAID_PREBUILT_IMAGES), after the same attestation check: release.yml runs the full vulnerability gate on
exactly these digests and hands the file back with --expect, so a release
promotes nothing but the scanned digests.

A release uses its CalVer as version and tag. The edge channel uses version
edge-<short sha> and the moving tag main (--move). --dry-run resolves and
checks everything but tags nothing. A rerun after a partial promotion resumes:
a tag that already names the same digest is kept. Stdlib only; tools/release/release-files.sh
runs it on the runner's Python beside the Docker CLI and gh (GH_TOKEN,
GITHUB_REPOSITORY).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.release.image_inputs import keys  # noqa: E402
from tools.release.provenance import GitHubAttestations, Provenance  # noqa: E402
from tools.testing.image_tags import Unsupported  # noqa: E402
from tools.release.release_assets import (  # noqa: E402
    CALVER,
    COMMIT,
    DIGEST,
    ReleaseAssetError,
)

# The edge channel's version: edge-<first seven hex digits of the commit>.
EDGE = re.compile(r"^edge-[0-9a-f]{7}$")
# Registry round trips per image run at once: each `imagetools` call takes 1
# to 8 seconds, so seven images one after the other cost about a minute
# (edge job of run 50294068635: 56 s for the promotion).
PARALLEL = 8

Item = TypeVar("Item")
Result = TypeVar("Result")


def parallel(function: Callable[[Item], Result], items: Iterable[Item]) -> list[Result]:
    """FUNCTION over ITEMS at once, results in order; the first error raises."""
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        return list(pool.map(function, items))


def verify_all(
    provenance: Provenance, subjects: list[tuple[str, str, str]]
) -> list[str | None]:
    """provenance.verify() of every (repository, digest, key), results in order.

    The first runs alone: it fills gh's Sigstore trust root cache, which
    parallel first runs would write at once."""
    if not subjects:
        return []
    first = provenance.verify(*subjects[0])
    return [first, *parallel(lambda subject: provenance.verify(*subject), subjects[1:])]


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


def resolve(
    images: dict[str, str],
    registry: Registry,
    sources: dict[str, str],
    provenance: Provenance,
) -> dict[str, str]:
    """{image name: digest} of every <repository>:<sources[name]>.

    All must exist, and main's Build job must have attested each digest
    under its key (tools/release/provenance.py)."""
    names = list(images)
    digests = dict(
        zip(
            names,
            parallel(
                lambda name: registry.digest(f"{images[name]}:{sources[name]}"), names
            ),
        )
    )
    missing = [name for name, digest in digests.items() if digest is None]
    if missing:
        raise ReleaseAssetError(
            "main's Build job has not pushed images (missing "
            + ", ".join(f"{name}:{sources[name]}" for name in missing)
            + "); wait for or rerun its CI run"
        )
    resolved = {name: str(digest) for name, digest in digests.items()}
    problems = verify_all(
        provenance,
        [(images[name], resolved[name], sources[name]) for name in names],
    )
    unverified = [
        f"{images[name]}@{resolved[name]} ({sources[name]}): {problem}"
        for name, problem in zip(names, problems)
        if problem is not None
    ]
    if unverified:
        raise ReleaseAssetError(
            "refusing images that main's Build job did not attest (a pull "
            "request build may have pushed the tag; the next Build run on main "
            "rebuilds and attests them): " + "; ".join(unverified)
        )
    return resolved


def references(images: dict[str, str], digests: dict[str, str]) -> str:
    """One "<name>=<repository>@<digest>" line per image."""
    return "".join(
        f"{name}={repository}@{digests[name]}\n" for name, repository in images.items()
    )


def promote(
    images: dict[str, str],
    registry: Registry,
    *,
    sources: dict[str, str],
    provenance: Provenance,
    commit: str,
    version: str,
    tag: str | None = None,
    move: bool = False,
    dry_run: bool = False,
    expect: str | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, str]:
    """Tag every <repository>:<sources[name]> as <repository>:<tag>.

    TAG defaults to VERSION. Returns the release env (LEONAID_SERVICE_VERSION,
    LEONAID_RELEASE_COMMIT and <repository>:<tag>@<digest> per image).
    Nothing is tagged unless every source exists and main's Build job
    attested it (PROVENANCE), and, without MOVE (the edge
    channel's moving tag), no TAG names another digest, and, with EXPECT
    (references() of the scanned images), every source is the scanned one.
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
    digests = resolve(images, registry, sources, provenance)
    if expect is not None and references(images, digests) != expect:
        raise ReleaseAssetError(
            "the commit's images are not the digests the vulnerability gate "
            "scanned; rerun the release"
        )
    pending = []
    names = list(images)
    current = parallel(lambda name: registry.digest(f"{images[name]}:{tag}"), names)
    for name, existing in zip(names, current):
        repository = images[name]
        if existing == digests[name]:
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
            f"{repository}:{tag} = {repository}@{digests[name]}"
        )
    if not dry_run:
        parallel(
            lambda name: registry.tag(
                f"{images[name]}@{digests[name]}", f"{images[name]}:{tag}"
            ),
            pending,
        )
        promoted_digests = parallel(
            lambda name: registry.digest(f"{images[name]}:{tag}"), names
        )
        for name, promoted in zip(names, promoted_digests):
            repository = images[name]
            if promoted != digests[name]:
                raise ReleaseAssetError(
                    f"{repository}:{tag} reads back as {promoted}, "
                    f"expected {digests[name]}"
                )
    environment = {"LEONAID_SERVICE_VERSION": version, "LEONAID_RELEASE_COMMIT": commit}
    for name, repository in images.items():
        environment[variable(name)] = f"{repository}:{tag}@{digests[name]}"
    return environment


def main(
    argv: list[str] | None = None,
    registry: Registry | None = None,
    provenance: Provenance | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--bake", type=Path, required=True, help="bake --print JSON")
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument("--commit", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", help="image tag to set (default: the version)")
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--move", action="store_true", help="let an existing tag move")
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument(
        "--resolve", action="store_true", help="only write the source digests"
    )
    parser.add_argument(
        "--expect", type=Path, help="--resolve output the sources must equal"
    )
    arguments = parser.parse_args(argv)
    try:
        bake = json.loads(arguments.bake.read_text(encoding="utf-8"))
        images = release_images(bake)
        sources = keys(arguments.root, arguments.commit, bake)
        provenance = provenance or GitHubAttestations()
        if arguments.resolve:
            arguments.output.write_text(
                references(
                    images,
                    resolve(images, registry or DockerRegistry(), sources, provenance),
                ),
                encoding="utf-8",
            )
            print(f"promote: OK: wrote {arguments.output}")
            return 0
        environment = promote(
            images,
            registry or DockerRegistry(),
            sources=sources,
            provenance=provenance,
            commit=arguments.commit,
            version=arguments.version,
            tag=arguments.tag,
            move=arguments.move,
            dry_run=arguments.dry_run,
            expect=(
                arguments.expect.read_text(encoding="utf-8")
                if arguments.expect
                else None
            ),
        )
        arguments.output.write_text(
            "".join(f"{key}={value}\n" for key, value in environment.items()),
            encoding="utf-8",
        )
    except (
        OSError,
        json.JSONDecodeError,
        KeyError,
        subprocess.CalledProcessError,
        ReleaseAssetError,
        Unsupported,
        ValueError,
    ) as error:
        print(f"promote: ERROR: {error}", file=sys.stderr)
        return 1
    print(f"promote: OK: wrote {arguments.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
