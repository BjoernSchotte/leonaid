#!/usr/bin/env python3
"""The record of one full vulnerability scan, so a release can reuse it.

On every push to main the Vulnerability gate scans exactly the images the
Build job pushed (LEONAID_REQUIRE_PREBUILT=1), the checkout, both lockfiles
and every pinned third-party image. tools/security/vulnerability-scan.sh
writes this record of it (LEONAID_SCAN_RECORD) with the verdict of the FULL
gate (every unwaived finding blocks, no per-change rule), and ci.yml's job
edge-scan attaches it to the edge pre-release as vulnerability-scan.json.

release.yml reuses the scan instead of scanning again when the record
passed, is younger than --max-age-hours, names the git tree of the tagged
commit (the tree fixes the checkout, the lockfiles, the third-party pins and
the waivers) and exactly the image digests the release promotes. Otherwise
it runs the full gate as before.

  scan_record.py write --output FILE --commit SHA --tree SHA --images WORDS
                       --advisories trivy-version.json --scanners REFS
                       --result pass|fail --scanned-at ISO [--run URL]
  scan_record.py check --record FILE --images FILE --tree SHA
                       [--max-age-hours 24] [--now ISO]

`check` exits 0 when the record can be reused, 1 when not (the reason is
printed), 2 on a usage error. Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA = 1
SHA = re.compile(r"^[0-9a-f]{40}$")
# One "<name>=<repository>@sha256:<digest>" word (LEONAID_PREBUILT_IMAGES,
# promote.py --resolve).
IMAGE = re.compile(r"^([a-z0-9-]+)=([a-z0-9./_-]+@sha256:[0-9a-f]{64})$")
# A record from a clock slightly ahead is fine; one from the future is not.
CLOCK_SKEW = timedelta(minutes=5)


class RecordError(Exception):
    pass


def parse_images(text: str) -> dict[str, str]:
    """{name: repository@digest} of whitespace-separated image words."""
    images: dict[str, str] = {}
    for word in text.split():
        match = IMAGE.fullmatch(word)
        if not match:
            raise RecordError(f"not an image reference: {word!r}")
        if match.group(1) in images:
            raise RecordError(f"image {match.group(1)} is listed twice")
        images[match.group(1)] = match.group(2)
    if not images:
        raise RecordError("no images")
    return images


def parse_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise RecordError(f"not a time: {value!r}")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise RecordError(f"not a time: {value!r}") from error
    if moment.tzinfo is None:
        raise RecordError(f"time without zone: {value!r}")
    return moment.astimezone(timezone.utc)


def build(
    *,
    commit: str,
    tree: str,
    images: str,
    advisories: Any,
    scanners: list[str],
    result: str,
    scanned_at: str,
    run: str = "",
) -> dict[str, Any]:
    for label, value in (("commit", commit), ("tree", tree)):
        if not SHA.fullmatch(value):
            raise RecordError(f"{label} must be a full 40-character SHA")
    if result not in {"pass", "fail"}:
        raise RecordError("result must be pass or fail")
    parse_time(scanned_at)
    return {
        "schema": SCHEMA,
        "commit": commit,
        "tree": tree,
        "images": dict(sorted(parse_images(images).items())),
        "result": result,
        "scannedAt": scanned_at,
        "advisoryDatabase": advisories,
        "scanners": scanners,
        "run": run,
    }


def reusable(
    record: Any,
    images: dict[str, str],
    tree: str,
    now: datetime,
    max_age: timedelta,
) -> str | None:
    """None when RECORD covers exactly TREE and IMAGES, passed and is fresh;
    otherwise why not."""
    if not isinstance(record, dict) or record.get("schema") != SCHEMA:
        return f"the record is not a schema {SCHEMA} scan record"
    if record.get("result") != "pass":
        return f"the recorded scan did not pass (result {record.get('result')!r})"
    if record.get("tree") != tree:
        return f"the record scanned tree {record.get('tree')}, not {tree}"
    recorded = record.get("images")
    if not isinstance(recorded, dict) or recorded != images:
        return "the record scanned other image digests than this release promotes"
    try:
        scanned = parse_time(record.get("scannedAt"))
    except RecordError as error:
        return f"the record has no valid scan time ({error})"
    age = now - scanned
    if age < -CLOCK_SKEW:
        return f"the record's scan time {scanned.isoformat()} lies in the future"
    if age > max_age:
        hours = age.total_seconds() / 3600
        return f"the recorded scan is {hours:.1f} h old (limit {max_age})"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    write = commands.add_parser("write")
    write.add_argument("--output", type=Path, required=True)
    write.add_argument("--commit", required=True)
    write.add_argument("--tree", required=True)
    write.add_argument("--images", required=True, help="image words")
    write.add_argument("--advisories", type=Path, required=True)
    write.add_argument("--scanners", required=True, help="scanner image references")
    write.add_argument("--result", required=True)
    write.add_argument("--scanned-at", required=True)
    write.add_argument("--run", default="")
    check = commands.add_parser("check")
    check.add_argument("--record", type=Path, required=True)
    check.add_argument("--images", type=Path, required=True, help="image words file")
    check.add_argument("--tree", required=True)
    check.add_argument("--max-age-hours", type=float, default=24.0)
    check.add_argument("--now", help="ISO time instead of the clock (tests)")
    arguments = parser.parse_args(argv)

    if arguments.command == "write":
        try:
            advisories = json.loads(arguments.advisories.read_text(encoding="utf-8"))
            record = build(
                commit=arguments.commit,
                tree=arguments.tree,
                images=arguments.images,
                advisories=advisories,
                scanners=arguments.scanners.split(),
                result=arguments.result,
                scanned_at=arguments.scanned_at,
                run=arguments.run,
            )
            arguments.output.write_text(
                json.dumps(record, indent=2) + "\n", encoding="utf-8"
            )
        except (OSError, json.JSONDecodeError, RecordError) as error:
            print(f"scan-record: ERROR: {error}", file=sys.stderr)
            return 2
        print(f"scan-record: OK: wrote {arguments.output} ({record['result']})")
        return 0

    try:
        images = parse_images(arguments.images.read_text(encoding="utf-8"))
        now = parse_time(arguments.now) if arguments.now else datetime.now(timezone.utc)
    except (OSError, RecordError) as error:
        print(f"scan-record: ERROR: {error}", file=sys.stderr)
        return 2
    try:
        record = json.loads(arguments.record.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"scan-record: no reusable scan: cannot read the record ({error})")
        return 1
    reason = reusable(
        record,
        images,
        arguments.tree,
        now,
        timedelta(hours=arguments.max_age_hours),
    )
    if reason:
        print(f"scan-record: no reusable scan: {reason}")
        return 1
    print(
        f"scan-record: OK: reusing the passed full scan of tree {arguments.tree} "
        f"from {record['scannedAt']} ({record.get('run') or 'no run link'})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
