#!/usr/bin/env python3
"""Enforce that private pilot paths never enter Git or public CI uploads."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

PRIVATE_PREFIXES = (
    ".local/pilot/",
    ".local/test-logins.md",
)
ALLOWED_PUBLIC_UPLOADS = (
    ".artifacts/sbom/*.cdx.json",
    # Browser evidence contains only the public documentation site.
    ".artifacts/docs",
    # Allowlisted static documentation output; the docs build rejects other files.
    "apps/docs/dist",
    # Only bounded survey reports copied out of the private root-owned gate directory.
    "${{ runner.temp }}/surveys-ci-results/*.json",
)
ALLOWED_PUBLIC_UPLOAD_PREFIXES = (".artifacts/ci/",)
UPLOAD_ACTIONS = ("actions/upload-artifact@", "actions/upload-pages-artifact@")
CACHE_ACTIONS = ("actions/cache@", "actions/cache/save@", "actions/cache/restore@")
ALLOWED_CACHE_PATHS = (
    "${{ runner.temp }}/leonaid-synthetic-fixture",
    # A Twenty database without any row but its migration records; the builder
    # refuses everything else (tools/pilot_install/blank_twenty_database.sh).
    "${{ runner.temp }}/twenty-blank",
)


class BoundaryError(RuntimeError):
    """Raised when a private pilot path crosses a public boundary."""


def git_command(root: Path, *arguments: str) -> list[str]:
    # Linux bind mounts keep the host owner; Git in a root container would
    # otherwise refuse the checkout as "dubious ownership".
    safe = f"safe.directory={root.resolve()}"
    return ["git", "-c", safe, "-C", str(root), *arguments]


def git_lines(root: Path, *arguments: str) -> list[str]:
    result = subprocess.run(
        git_command(root, *arguments),
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise BoundaryError(f"git {arguments[0]} failed: {result.stderr.strip()}")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def private_paths(paths: list[str]) -> list[str]:
    return sorted(
        {
            path
            for path in paths
            if any(
                path == prefix.rstrip("/") or path.startswith(prefix)
                for prefix in PRIVATE_PREFIXES
            )
        }
    )


def check_ignored_paths(root: Path) -> None:
    probes = [
        ".local/pilot/intake/private.xlsx",
        ".local/pilot/evidence/private.pdf",
        ".local/pilot/backups/production.dump",
        ".local/pilot/manifests/evidence.json",
        ".local/test-logins.md",
    ]
    result = subprocess.run(
        git_command(root, "check-ignore", "--stdin"),
        input="\n".join(probes) + "\n",
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode not in {0, 1}:
        raise BoundaryError(f"git check-ignore failed: {result.stderr.strip()}")
    ignored = set(result.stdout.splitlines())
    missing = [probe for probe in probes if probe not in ignored]
    if missing:
        raise BoundaryError(f"private paths are not ignored: {', '.join(missing)}")


def check_git_index_and_history(root: Path) -> None:
    indexed = private_paths(git_lines(root, "ls-files", "--cached"))
    if indexed:
        raise BoundaryError(
            f"private pilot files in the Git index: {', '.join(indexed)}"
        )
    historical = private_paths(
        git_lines(root, "log", "--all", "--format=", "--name-only")
    )
    if historical:
        raise BoundaryError(
            f"private pilot files in Git history: {', '.join(historical)}"
        )


def upload_paths(workflow: Path, text: str) -> list[str]:
    lines = text.splitlines()
    paths: list[str] = []
    for index, line in enumerate(lines):
        stripped = line.strip().removeprefix("- ").strip()
        if not stripped.startswith("uses:"):
            continue
        action = stripped.removeprefix("uses:").strip()
        is_upload = action.startswith(UPLOAD_ACTIONS)
        if "upload" in action.casefold() and not is_upload:
            raise BoundaryError(
                f"{workflow}: unknown upload action is not allowed: {action}"
            )
        is_cache = action.startswith(CACHE_ACTIONS)
        if not is_upload and not is_cache:
            continue
        action_indent = len(line) - len(line.lstrip())
        path: str | None = None
        for candidate in lines[index + 1 :]:
            candidate_stripped = candidate.strip()
            candidate_indent = len(candidate) - len(candidate.lstrip())
            if (
                candidate_stripped.startswith("- ")
                and candidate_indent <= action_indent
            ):
                break
            if candidate_stripped.startswith("path:"):
                if path is not None:
                    raise BoundaryError(
                        f"{workflow}: upload step has multiple path values"
                    )
                path = candidate_stripped.removeprefix("path:").strip()
        if path is None:
            raise BoundaryError(f"{workflow}: upload step has no path value")
        path = path.strip("\"'")
        if (
            not path
            or path in {"|", ">"}
            or "\n" in path
            or path.startswith("/")
            or ".." in Path(path).parts
        ):
            raise BoundaryError(
                f"{workflow}: upload path is dynamic or unsafe: {path!r}"
            )
        if is_cache:
            if path not in ALLOWED_CACHE_PATHS:
                raise BoundaryError(f"{workflow}: cache path not allowed: {path}")
        else:
            paths.append(path)
    return paths


def check_workflows(root: Path) -> None:
    workflow_root = root / ".github" / "workflows"
    workflows = sorted(
        (
            *workflow_root.glob("*.yml"),
            *workflow_root.glob("*.yaml"),
            *(root / ".github" / "actions").rglob("action.yml"),
            *(root / ".github" / "actions").rglob("action.yaml"),
        )
    )
    if not workflows:
        raise BoundaryError("GitHub workflows are missing")
    upload_count = 0
    for workflow in workflows:
        text = workflow.read_text(encoding="utf-8")
        for path in upload_paths(workflow, text):
            upload_count += 1
            if path in ALLOWED_PUBLIC_UPLOADS:
                continue
            if any(
                path.startswith(prefix) for prefix in ALLOWED_PUBLIC_UPLOAD_PREFIXES
            ):
                continue
            raise BoundaryError(f"{workflow}: public upload path not allowed: {path}")
    if upload_count == 0:
        raise BoundaryError("GitHub workflows contain no checked upload")


def check(root: Path) -> None:
    check_ignored_paths(root)
    check_git_index_and_history(root)
    check_workflows(root)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", nargs="?", type=Path, default=Path.cwd())
    arguments = parser.parse_args()
    try:
        check(arguments.root.resolve())
    except (BoundaryError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"pilot-data-boundary: BLOCKED: {error}\n")
    print(
        "pilot-data-boundary: OK: private paths are ignored, "
        "absent from Git and separated from public CI uploads"
    )


if __name__ == "__main__":
    main()
