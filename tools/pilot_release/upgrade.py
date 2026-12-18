#!/usr/bin/env python3
"""Pure helpers of `./leonaid upgrade VERSION` (stdlib only).

verify-assets  Check a downloaded GitHub release (a tag vYYYY.M.N[.P], the
               edge channel "edge", or one edge build "edge-<shortsha>"):
               SHA256SUMS covers exactly the three release files, every hash
               matches, release-images.env holds exactly the nine pin lines,
               and both manifests name the same version and commit. Prints
               "VERSION COMMIT".
merge-pins     Print the operator env file with the release pin lines
               replaced (missing ones appended). Every other line stays.
               Images are written by digest alone (<repository>@sha256:...):
               the tag of release-images.env (the version, or main on edge)
               changes with every release, and Compose recreates a container
               whose image reference changed even when the digest did not.
targets        Print "service image" for the services whose change decides a
               migration step or that run a LeonAid image, from the
               effective Compose configuration.
plan           Read "service installed-id target-id" lines and print one
               "component=changed|unchanged" line per migration component
               and one "image-<name>=changed|unchanged" line per LeonAid
               image the stack runs. Anything unknown counts as changed
               (fail safe: full path).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

RELEASE_FILES = (
    "release-images.env",
    "release-manifest.json",
    "release-manifest-cms.json",
)
TAG = re.compile(r"^v[0-9]{4}\.(1[0-2]|[1-9])\.[1-9][0-9]*(\.[1-9][0-9]*)?$")
# The edge pre-release follows main: version edge-<shortsha> of its commit.
EDGE_VERSION = re.compile(r"^edge-([0-9a-f]{7,40})$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
# Digest with an optional tag; no shell or dotenv metacharacters can pass.
# Releases write the tag (verifiers of older releases require it); the pins
# in the operator env file carry the digest alone (digest_only).
PINNED_IMAGE = re.compile(
    r"^[a-z0-9][a-z0-9._/:-]*/[a-z0-9._-]+(:[A-Za-z0-9._-]+)?@sha256:[0-9a-f]{64}$"
)
IMAGE_KEYS = (
    "LEONAID_CORE_IMAGE",
    "LEONAID_WEB_IMAGE",
    "LEONAID_PWA_IMAGE",
    "LEONAID_PUBLIC_IMAGE",
    "LEONAID_PROXY_IMAGE",
    "LEONAID_SURVEY_VALIDATOR_IMAGE",
    "LEONAID_CAMPAIGN_SITE_IMAGE",
)
PIN_KEYS = ("LEONAID_SERVICE_VERSION", "LEONAID_RELEASE_COMMIT", *IMAGE_KEYS)
# A component is unchanged only when every one of its services runs the
# target image already. Core always migrates (alembic upgrade is a no-op on
# its head); it is listed for the log.
COMPONENTS: dict[str, tuple[str, ...]] = {
    "core": ("api", "worker", "core-postgres"),
    "twenty": ("twenty-server", "twenty-worker", "twenty-postgres", "twenty-redis"),
    "rustfs": ("rustfs",),
    "cms": ("campaign-site",),
}
# The services that run each LeonAid release image (tools/release/
# docker-bake.hcl). The plan lists which of them the release changes; Compose
# recreates exactly those (and services whose configuration changed).
IMAGES: dict[str, tuple[str, ...]] = {
    "core": ("api", "worker"),
    "web": ("web",),
    "pwa": ("pwa",),
    "public": ("public",),
    "proxy": ("proxy",),
    "survey-validator": ("survey-validator",),
    "campaign-site": ("campaign-site",),
}
UNKNOWN = "-"


class UpgradeError(ValueError):
    """A release or an installation state that the upgrade must refuse."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise UpgradeError(message)


def parse_pins(text: str) -> dict[str, str]:
    """Parse release-images.env strictly: exactly the nine pin keys, once each."""

    values: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        key, separator, value = line.partition("=")
        _require(bool(separator), "release-images.env has a line without '='")
        _require(key in PIN_KEYS, f"release-images.env has an unknown key {key!r}")
        _require(key not in values, f"release-images.env repeats {key}")
        values[key] = value
    missing = [key for key in PIN_KEYS if key not in values]
    _require(not missing, f"release-images.env lacks {', '.join(missing)}")
    return values


def verify_assets(directory: Path, release: str) -> tuple[str, str]:
    """Verify a downloaded release; return its name (tag or edge build) and commit.

    release is a tag (vYYYY.M.N[.P]), "edge" (any edge build) or one edge
    build (edge-<shortsha>).
    """

    edge = release == "edge" or EDGE_VERSION.fullmatch(release) is not None
    _require(
        edge or TAG.fullmatch(release) is not None,
        f"{release!r} is not a release tag vYYYY.M.N[.P] or the edge channel",
    )
    sums: dict[str, str] = {}
    for line in (directory / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, separator, name = line.partition("  ")
        name = name.removeprefix("*")
        _require(
            bool(separator) and SHA256.fullmatch(digest) is not None,
            "SHA256SUMS has a malformed line",
        )
        _require(name in RELEASE_FILES, f"SHA256SUMS lists an unexpected file {name!r}")
        _require(name not in sums, f"SHA256SUMS repeats {name}")
        sums[name] = digest
    _require(
        set(sums) == set(RELEASE_FILES), "SHA256SUMS does not cover every release file"
    )
    for name, digest in sums.items():
        actual = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        _require(
            actual == digest, f"{name}: SHA-256 mismatch (download corrupt or replaced)"
        )

    pins = parse_pins((directory / "release-images.env").read_text(encoding="utf-8"))
    version = pins["LEONAID_SERVICE_VERSION"]
    commit = pins["LEONAID_RELEASE_COMMIT"]
    _require(
        COMMIT.fullmatch(commit) is not None, "LEONAID_RELEASE_COMMIT is not a full SHA"
    )
    if edge:
        match = EDGE_VERSION.fullmatch(version)
        _require(
            match is not None and commit.startswith(match.group(1)),
            f"release-images.env version {version!r} is not edge-<shortsha> of {commit}",
        )
        _require(
            release in ("edge", version),
            f"release-images.env is for {version!r}, not {release}",
        )
    else:
        _require(
            version == release[1:],
            f"release-images.env is for {version!r}, not {release[1:]}",
        )
    for key in IMAGE_KEYS:
        _require(
            PINNED_IMAGE.fullmatch(pins[key]) is not None,
            f"{key} is not an image pinned by digest",
        )
    for name in ("release-manifest.json", "release-manifest-cms.json"):
        try:
            manifest = json.loads((directory / name).read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise UpgradeError(f"{name}: invalid JSON") from error
        _require(isinstance(manifest, dict), f"{name}: not a JSON object")
        _require(manifest.get("version") == version, f"{name}: other version")
        _require(manifest.get("gitCommit") == commit, f"{name}: other commit")
    # The name of the release: its tag, or the edge build's version.
    return (version if edge else release), commit


def digest_only(image: str) -> str:
    """<repository>[:tag]@sha256:<digest> -> <repository>@sha256:<digest>."""

    name, separator, digest = image.partition("@")
    if not separator:
        return image
    slash = name.rfind("/")
    colon = name.rfind(":")
    if colon > slash:
        name = name[:colon]
    return f"{name}@{digest}"


def merge_pins(env_text: str, pins: dict[str, str]) -> str:
    """Replace every pin line of the operator env; append missing pins.

    Images are written by digest alone, so an image the release did not
    change keeps exactly the reference its running container was created
    with, and Compose leaves that container alone.
    """

    pins = {
        key: digest_only(value) if key in IMAGE_KEYS else value
        for key, value in pins.items()
    }
    lines = env_text.splitlines()
    seen: set[str] = set()
    for index, line in enumerate(lines):
        key, separator, _ = line.partition("=")
        if separator and key in pins:
            lines[index] = f"{key}={pins[key]}"
            seen.add(key)
    missing = [key for key in PIN_KEYS if key in pins and key not in seen]
    if missing:
        lines.append(
            "# Release pins written by ./leonaid upgrade (release-images.env)."
        )
        lines.extend(f"{key}={pins[key]}" for key in missing)
    return "\n".join(lines) + "\n"


def compose_targets(configuration: dict[str, object]) -> dict[str, str]:
    """Image of every decisive service the effective configuration runs."""

    services = configuration.get("services")
    _require(isinstance(services, dict), "Compose configuration has no services")
    assert isinstance(services, dict)
    targets: dict[str, str] = {}
    for names in (*COMPONENTS.values(), *IMAGES.values()):
        for name in names:
            service = services.get(name)
            if isinstance(service, dict) and isinstance(service.get("image"), str):
                targets[name] = service["image"]
    return targets


def plan(states: dict[str, tuple[str, str]]) -> dict[str, bool]:
    """Map component -> changed.

    A component none of whose services is in the stack (no CMS) has nothing
    to migrate. Otherwise every one of its services decides: a service
    without a state line, an unknown id or a different id counts as changed.
    """

    result: dict[str, bool] = {}
    for component, names in COMPONENTS.items():
        if not any(name in states for name in names):
            result[component] = False
            continue
        result[component] = any(
            name not in states
            or UNKNOWN in states[name]
            or states[name][0] != states[name][1]
            for name in names
        )
    return result


def image_plan(states: dict[str, tuple[str, str]]) -> dict[str, bool]:
    """Map LeonAid image -> changed, for the images the stack runs.

    An image is unchanged only when every service that runs it runs the
    release's image already (same image ID); unknown counts as changed.
    """

    result: dict[str, bool] = {}
    for image, names in IMAGES.items():
        if not any(name in states for name in names):
            continue
        result[image] = any(
            name not in states
            or UNKNOWN in states[name]
            or states[name][0] != states[name][1]
            for name in names
        )
    return result


def parse_states(text: str) -> dict[str, tuple[str, str]]:
    states: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = line.split()
        _require(len(fields) == 3, f"malformed state line {line!r}")
        states[fields[0]] = (fields[1], fields[2])
    return states


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify-assets")
    verify.add_argument("--directory", type=Path, required=True)
    verify.add_argument("--release", required=True)
    merge = commands.add_parser("merge-pins")
    merge.add_argument("--env-file", type=Path, required=True)
    merge.add_argument("--images", type=Path, required=True)
    targets = commands.add_parser("targets")
    targets.add_argument("--compose-config", type=Path, required=True)
    commands.add_parser("plan")
    return parser


def main() -> int:
    arguments = _parser().parse_args()
    try:
        if arguments.command == "verify-assets":
            print(*verify_assets(arguments.directory, arguments.release))
        elif arguments.command == "merge-pins":
            pins = parse_pins(arguments.images.read_text(encoding="utf-8"))
            sys.stdout.write(
                merge_pins(arguments.env_file.read_text(encoding="utf-8"), pins)
            )
        elif arguments.command == "targets":
            configuration = json.loads(
                arguments.compose_config.read_text(encoding="utf-8")
            )
            for service, image in sorted(compose_targets(configuration).items()):
                print(service, image)
        else:
            states = parse_states(sys.stdin.read())
            for component, changed in plan(states).items():
                print(f"{component}={'changed' if changed else 'unchanged'}")
            for image, changed in image_plan(states).items():
                print(f"image-{image}={'changed' if changed else 'unchanged'}")
    except (OSError, UpgradeError, json.JSONDecodeError) as error:
        print(f"upgrade: BLOCKED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
