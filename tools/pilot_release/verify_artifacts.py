#!/usr/bin/env python3
"""Verify the sanitized evidence emitted by the real pilot release test."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from tools.pilot_release.manifest import (
    _load_object,
    validate_manifest,
)


class InvalidEvidence(RuntimeError):
    """Raised when release evidence cannot prove the intended contract."""


def _documents(snapshot: dict[str, Any]) -> list[tuple[str, str, int]]:
    core = snapshot.get("core")
    if not isinstance(core, dict):
        raise InvalidEvidence("snapshot has no core section")
    manifest = core.get("documentManifest")
    if not isinstance(manifest, list) or not manifest:
        raise InvalidEvidence("document manifest is missing")
    return sorted(
        (
            str(item["objectKey"]),
            str(item["sha256"]),
            int(item["size"]),
        )
        for item in manifest
        if isinstance(item, dict)
    )


REQUIRED_RESULTS = {
    "upgrade": {
        "preContract",
        "preE2e",
        "preGoldenJourney",
        "maintenanceWriteBoundary",
        "postContract",
        "postE2e",
        "postGoldenJourney",
        "queueStoreMigration",
        "objectStoreUpgrade",
    },
    "failure": {"coreMigrationFailureDetected"},
    "rollback": {
        "failedUpgradeDetected",
        "backupRollback",
        "rollbackGoldenJourney",
        "rollbackJourneyEquivalent",
    },
}


def verify(root: Path, artifact_directory: Path, part: str) -> None:
    result = _load_object(artifact_directory / "result.json")
    # CI proves the parts on a runner each, a local run all of them at once.
    parts = set(REQUIRED_RESULTS) if part == "all" else {part}
    if result.get("part") != part:
        raise InvalidEvidence(f"release result is not for part {part}")
    required_results = set().union(*(REQUIRED_RESULTS[name] for name in parts))
    if result.get("result") != "passed" or any(
        result.get(key) != "passed" for key in required_results
    ):
        raise InvalidEvidence("release result is incomplete")

    release_v1 = _load_object(artifact_directory / "release-v1.json")
    release_v2 = _load_object(artifact_directory / "release-v2.json")
    validate_manifest(release_v1, root=root)
    validate_manifest(release_v2, root=root)
    if release_v1["gitCommit"] != release_v2["gitCommit"]:
        raise InvalidEvidence("release versions bind different checkouts")

    pre = _documents(_load_object(artifact_directory / "pre-upgrade.json"))
    for name, snapshot in (
        ("upgrade", "post-upgrade"),
        ("failure", "migration-failure-restored"),
        ("rollback", "rollback-restored"),
    ):
        if name in parts and pre != _documents(
            _load_object(artifact_directory / f"{snapshot}.json")
        ):
            raise InvalidEvidence(f"document SHAs drifted: {snapshot}")
    for name, before_name, after_name in (
        ("upgrade", "objects-before-upgrade", "objects-after-upgrade"),
        ("rollback", "objects-before-production", "objects-after-production"),
    ):
        if name not in parts:
            continue
        before = _load_object(artifact_directory / f"{before_name}.json")
        after = _load_object(artifact_directory / f"{after_name}.json")
        if not before or before != after:
            raise InvalidEvidence("RustFS upgrade changed object versions")

    def journey(phase: str) -> dict[str, Any]:
        return _load_object(artifact_directory / f"journey-{phase}.normalized.json")

    if "upgrade" in parts and journey("before").get("round") != "round-1":
        raise InvalidEvidence("golden journey before upgrade is not round 1")
    if parts != {"failure"} and journey("after").get("round") != "round-2":
        raise InvalidEvidence("golden journey after upgrade is not round 2")
    if "rollback" in parts and journey("rollback") != journey("after"):
        raise InvalidEvidence(
            "golden journey after rollback is not identical in business terms"
        )

    if "failure" in parts:
        failure_log = (artifact_directory / "core-migration-failure.log").read_text(
            encoding="utf-8"
        )
        if "pilot_missing_revision" not in failure_log:
            raise InvalidEvidence("real migration failure is not proven")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("artifact_directory", type=Path)
    parser.add_argument("part", choices=("all", *REQUIRED_RESULTS))
    arguments = parser.parse_args()
    try:
        verify(
            arguments.root.resolve(),
            arguments.artifact_directory.resolve(),
            arguments.part,
        )
    except (
        InvalidEvidence,
        OSError,
        ValueError,
        KeyError,
        json.JSONDecodeError,
    ) as error:
        print(f"pilot-release-evidence: ERROR: {error}", file=sys.stderr)
        return 1
    print(f"pilot-release-evidence: OK: part {arguments.part} proven")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
