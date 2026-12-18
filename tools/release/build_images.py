#!/usr/bin/env python3
"""Build every release image once per input key, as <name>:inputs-<hash>.

The CI Build job runs this through tools/ci/bake.sh. Each image has its own
key (tools/release/image_inputs.py): a hash of exactly the committed files
its build reads. A commit that does not touch an image's inputs (docs, CI,
another image) gets the same key, reuses the existing image and its digest,
and builds nothing; the release pins that digest again, so an upgrade
leaves the service running (tools/release/promote.py). An input tag is never
replaced. Only missing images are built, pushed by digest and then tagged.
If a concurrent run tagged one first, its digest wins. Prints
`<name>=<repository>@<digest>` words, the images of this run.

  docker buildx bake --file tools/release/docker-bake.hcl --print > bake.json
  build_images.py --file tools/release/docker-bake.hcl --bake bake.json
                  [--revision HEAD] --metadata metadata.json

Stdlib only; runs on the runner's Python beside the Docker CLI.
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
)
from tools.release.release_assets import DIGEST, ReleaseAssetError  # noqa: E402

# Builds and pushes the named images by digest; returns {name: digest}.
Builder = Callable[[list[str]], dict[str, str]]


def ensure(
    images: dict[str, str],
    registry: Registry,
    tags: dict[str, str],
    build: Builder,
    log: Callable[[str], None] = print,
) -> dict[str, str]:
    """{name: digest} of every <repository>:<tags[name]>, building only missing tags."""
    digests: dict[str, str] = {}
    missing = []
    names = list(images)
    # One registry round trip per image, all at once (about 1 s each).
    existing = parallel(
        lambda name: registry.digest(f"{images[name]}:{tags[name]}"), names
    )
    for name, digest in zip(names, existing):
        repository = images[name]
        if digest is None:
            missing.append(name)
        else:
            log(f"build-images: {name}: reusing {repository}:{tags[name]}")
            digests[name] = digest
    if not missing:
        return digests
    log(f"build-images: building {' '.join(missing)}")
    built = build(missing)
    for name in missing:
        repository = images[name]
        reference = f"{repository}:{tags[name]}"
        if name not in built:
            raise ReleaseAssetError(f"the build pushed no digest for {name}")
        # Another run may have tagged it meanwhile; its tag stays.
        if registry.digest(reference) is None:
            registry.tag(f"{repository}@{built[name]}", reference)
        current = registry.digest(reference)
        if current is None:
            raise ReleaseAssetError(f"{reference} is missing after tagging")
        if current != built[name]:
            log(f"build-images: {name}: {reference} was tagged by another run")
        digests[name] = current
    return digests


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
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--file", type=Path, required=True, help="the bake file")
    parser.add_argument("--bake", type=Path, required=True, help="bake --print JSON")
    parser.add_argument("--revision", default="HEAD", help="the built commit")
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument("--metadata", type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        bake = json.loads(arguments.bake.read_text(encoding="utf-8"))
        images = release_images(bake)
        tags = keys(arguments.root, arguments.revision, bake)
        digests = ensure(
            images,
            registry or DockerRegistry(),
            tags,
            build or bake_builder(arguments.file, images, arguments.metadata),
            log=lambda line: print(line, file=sys.stderr),
        )
    except (
        OSError,
        json.JSONDecodeError,
        subprocess.CalledProcessError,
        ReleaseAssetError,
        Unsupported,
    ) as error:
        print(f"build-images: ERROR: {error}", file=sys.stderr)
        return 1
    print(" ".join(f"{name}={images[name]}@{digests[name]}" for name in images))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
