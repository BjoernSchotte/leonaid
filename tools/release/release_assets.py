#!/usr/bin/env python3
"""Release file helpers (release-images.env itself: tools/release/promote.py).

render-env: production.env.example + images.env -> env file that resolves the
            pilot Compose topology, so the release manifest is created from
            exactly the configuration that pilot-deploy later verifies.
            Images go in by digest alone, as ./leonaid upgrade writes them
            (tools/pilot_release/upgrade.py merge-pins).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

CALVER = re.compile(r"^[0-9]{4}\.(1[0-2]|[1-9])\.[1-9][0-9]*(\.[1-9][0-9]*)?$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


class ReleaseAssetError(ValueError):
    """Raised when release inputs are incomplete or malformed."""


def render_environment(template: str, values: dict[str, str]) -> str:
    """Replace the given keys in a dotenv template; every key must exist once."""

    lines = template.splitlines()
    seen: set[str] = set()
    for index, line in enumerate(lines):
        key, separator, _ = line.partition("=")
        if separator and key in values:
            if key in seen:
                raise ReleaseAssetError(f"{key} appears twice in the template")
            lines[index] = f"{key}={values[key]}"
            seen.add(key)
    missing = sorted(set(values) - seen)
    if missing:
        raise ReleaseAssetError(f"template lacks keys: {', '.join(missing)}")
    return "\n".join(lines) + "\n"


def digest_only(image: str) -> str:
    """<repository>[:tag]@sha256:<digest> -> <repository>@sha256:<digest>."""

    name, separator, digest = image.partition("@")
    if not separator:
        return image
    if name.rfind(":") > name.rfind("/"):
        name = name[: name.rfind(":")]
    return f"{name}@{digest}"


def image_pins(values: dict[str, str]) -> dict[str, str]:
    """The release env with every LeonAid image pinned by digest alone."""

    return {
        key: digest_only(value)
        if key.startswith("LEONAID_") and key.endswith("_IMAGE")
        else value
        for key, value in values.items()
    }


def read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and not key.startswith("#"):
            values[key.strip()] = value
    return values


def parser() -> argparse.ArgumentParser:
    command_parser = argparse.ArgumentParser(description=__doc__)
    commands = command_parser.add_subparsers(dest="command", required=True)
    render = commands.add_parser("render-env")
    render.add_argument("--template", type=Path, required=True)
    render.add_argument("--images", type=Path, required=True)
    render.add_argument("--output", type=Path, required=True)
    return command_parser


def main() -> int:
    arguments = parser().parse_args()
    try:
        arguments.output.write_text(
            render_environment(
                arguments.template.read_text(encoding="utf-8"),
                image_pins(read_dotenv(arguments.images)),
            ),
            encoding="utf-8",
        )
    except (OSError, ReleaseAssetError) as error:
        print(f"release-assets: ERROR: {error}", file=sys.stderr)
        return 1
    print(f"release-assets: OK: wrote {arguments.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
