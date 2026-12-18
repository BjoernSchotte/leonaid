#!/usr/bin/env python3
"""Build every release image once per input key, as <name>:inputs-<hash>.

The CI Build job runs this through tools/ci/bake.sh. Each image has its own
key (tools/release/image_inputs.py): a hash of exactly the committed files
its build reads. A commit that does not touch an image's inputs (docs, CI,
another image) gets the same key, reuses the existing image and its digest,
and builds nothing; the release pins that digest again, so an upgrade
leaves the service running (tools/release/promote.py). Only missing images
are built, pushed by digest and then tagged. Prints
`<name>=<repository>@<digest>` words, the images of this run.

An existing inputs-<hash> image counts only if main's Build job attested
its digest under that key (tools/release/provenance.py): the tag alone
proves nothing, a pull request build holds packages: write as well. main
rebuilds an unattested image and replaces its tag (loud warning), so
"attested wins" over "first push wins"; a concurrent main run's attested
tag stays. With --attest FILE it writes the predicate (commit and
name/repository/digest/key of every image this run built and tagged) that
the attest job of ci.yml signs, empty if it built nothing.

Only trusted builds (main; tools/ci/bake.sh decides) push
inputs-<hash>, the tags main reuses and the release promotes. Every other
build (pull requests, other branches) passes --untrusted: it reuses main's
attested inputs-<hash> image of the same key if there is one (read only),
else pushes branch-inputs-<hash>, which only pull request test jobs use. A pull
request that changes the build procedure can never place an image under a
key that main or a release resolves.

  docker buildx bake --file tools/release/docker-bake.hcl --print > bake.json
  build_images.py --file tools/release/docker-bake.hcl --bake bake.json
                  [--revision HEAD] [--untrusted] --metadata metadata.json
                  [--attest predicate.json]

Stdlib only; runs on the runner's Python beside the Docker CLI and gh
(GH_TOKEN, GITHUB_REPOSITORY).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.release.image_inputs import keys  # noqa: E402
from tools.testing.image_tags import Unsupported  # noqa: E402
from tools.release.promote import (  # noqa: E402
    DockerRegistry,
    Registry,
    parallel,
    release_images,
    verify_all,
)
from tools.release.provenance import (  # noqa: E402
    GitHubAttestations,
    Provenance,
    predicate,
)
from tools.release.release_assets import DIGEST, ReleaseAssetError  # noqa: E402

# Tag prefix of builds that main and the release never resolve.
UNTRUSTED_PREFIX = "branch-"

# Builds and pushes the named images by digest; returns {name: digest}.
Builder = Callable[[list[str]], dict[str, str]]


def ensure(
    images: dict[str, str],
    registry: Registry,
    keys: dict[str, str],
    build: Builder,
    provenance: Provenance,
    log: Callable[[str], None] = print,
    untrusted: bool = False,
) -> tuple[dict[str, str], list[str]]:
    """({name: digest}, names this run built and tagged as main's images).

    keys: each image's inputs-<hash>. An existing <repository>:<key> counts
    only if main's Build job attested its digest under that key
    (tools/release/provenance.py). A trusted build (main) rebuilds every
    other image and points <key> at its own build, replacing an unattested
    tag; the attest job of ci.yml then attests the returned names. An
    untrusted build never writes <key>: it reads main's attested image or
    its own branch-inputs-<hash>, else pushes that."""
    names = list(images)
    tags = {
        name: (UNTRUSTED_PREFIX if untrusted else "") + keys[name] for name in names
    }
    digests: dict[str, str] = {}

    def warn(name: str, digest: str, problem: str, action: str) -> None:
        log(
            f"::warning title=Unattested image::{images[name]}:{keys[name]} = "
            f"{digest} was not built by main's Build job ({problem}); {action}"
        )

    # One registry round trip per image, all at once (about 1 s each).
    existing = dict(
        zip(
            names,
            parallel(
                lambda name: registry.digest(f"{images[name]}:{keys[name]}"), names
            ),
        )
    )
    found = [name for name in names if existing[name] is not None]
    problems = verify_all(
        provenance, [(images[name], str(existing[name]), keys[name]) for name in found]
    )
    for name, problem in zip(found, problems):
        if problem is None:
            log(f"build-images: {name}: reusing {images[name]}:{keys[name]} (attested)")
            digests[name] = str(existing[name])
        else:
            warn(
                name,
                str(existing[name]),
                problem,
                "not reused" if untrusted else "rebuilding and replacing the tag",
            )
    if untrusted:
        rest = [name for name in names if name not in digests]
        own = parallel(
            lambda name: registry.digest(f"{images[name]}:{tags[name]}"), rest
        )
        for name, digest in zip(rest, own):
            if digest is not None:
                log(f"build-images: {name}: reusing {images[name]}:{tags[name]}")
                digests[name] = digest
    missing = [name for name in names if name not in digests]
    if not missing:
        return digests, []
    log(f"build-images: building {' '.join(missing)}")
    built = build(missing)
    attest: list[str] = []
    for name in missing:
        repository = images[name]
        reference = f"{repository}:{tags[name]}"
        if name not in built:
            raise ReleaseAssetError(f"the build pushed no digest for {name}")
        current = registry.digest(reference)
        if current is not None and current != built[name]:
            if untrusted:
                # Another run of the branch tagged it meanwhile; its tag stays.
                log(f"build-images: {name}: {reference} was tagged by another run")
                digests[name] = current
                continue
            problem = provenance.verify(repository, current, keys[name])
            if problem is None:
                # A concurrent main run won with an attested image.
                log(f"build-images: {name}: keeping the attested {reference}")
                digests[name] = current
                continue
            warn(name, current, problem, "replacing the tag with this build")
        if current != built[name]:
            registry.tag(f"{repository}@{built[name]}", reference)
        after = registry.digest(reference)
        if after is None:
            raise ReleaseAssetError(f"{reference} is missing after tagging")
        if after != built[name]:
            # The output names this build, which this run attests; edge and
            # the release resolve the tag and verify whatever it names.
            log(f"build-images: {name}: {reference} moved to {after} meanwhile")
        digests[name] = built[name]
        if not untrusted:
            attest.append(name)
    return digests, attest


def bake_builder(bake_file: Path, images: dict[str, str], metadata: Path) -> Builder:
    """Push the named bake targets by digest, without any tag."""

    def build(names: list[str]) -> dict[str, str]:
        arguments = [
            "docker",
            "buildx",
            "bake",
            "--file",
            str(bake_file),
            "--set",
            "*.output=type=image,push-by-digest=true,name-canonical=true,push=true",
            "--metadata-file",
            str(metadata),
        ]
        for name in names:
            arguments += ["--set", f"{name}.tags={images[name]}"]
        subprocess.run([*arguments, *names], check=True, stdout=sys.stderr)
        result = json.loads(metadata.read_text(encoding="utf-8"))
        digests = {}
        for name in names:
            digest = str(result.get(name, {}).get("containerimage.digest", ""))
            if not DIGEST.fullmatch(digest):
                raise ReleaseAssetError(f"{name}: bake reported no pushed digest")
            digests[name] = digest
        return digests

    return build


def main(
    argv: list[str] | None = None,
    registry: Registry | None = None,
    build: Builder | None = None,
    provenance: Provenance | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--file", type=Path, required=True, help="the bake file")
    parser.add_argument("--bake", type=Path, required=True, help="bake --print JSON")
    parser.add_argument("--revision", default="HEAD", help="the built commit")
    parser.add_argument(
        "--untrusted",
        action="store_true",
        help="pull request or other branch: push branch-inputs-<hash>",
    )
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument(
        "--attest",
        type=Path,
        help="write the predicate the attest job signs for the images built here",
    )
    arguments = parser.parse_args(argv)
    try:
        bake = json.loads(arguments.bake.read_text(encoding="utf-8"))
        images = release_images(bake)
        main_tags = keys(arguments.root, arguments.revision, bake)
        digests, built = ensure(
            images,
            registry or DockerRegistry(),
            main_tags,
            build or bake_builder(arguments.file, images, arguments.metadata),
            provenance or GitHubAttestations(),
            log=lambda line: print(line, file=sys.stderr),
            untrusted=arguments.untrusted,
        )
        if arguments.attest:
            commit = subprocess.run(
                ["git", "-C", str(arguments.root), "rev-parse", arguments.revision],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            statement = predicate(
                commit,
                [
                    (name, images[name], digests[name], main_tags[name])
                    for name in built
                ],
            )
            arguments.attest.write_text(
                json.dumps(statement, separators=(",", ":")) if built else "",
                encoding="utf-8",
            )
    except (
        OSError,
        json.JSONDecodeError,
        subprocess.CalledProcessError,
        ReleaseAssetError,
        Unsupported,
        ValueError,
    ) as error:
        print(f"build-images: ERROR: {error}", file=sys.stderr)
        return 1
    print(" ".join(f"{name}={images[name]}@{digests[name]}" for name in images))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
