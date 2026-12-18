#!/usr/bin/env python3
"""A release reuses a scan record only for the same tree, digests and a pass."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.security import scan_record  # noqa: E402

TREE = "a" * 40
COMMIT = "b" * 40
REPOSITORY = "ghcr.io/bjoernschotte/leonaid"
CORE = f"{REPOSITORY}/core@sha256:{'1' * 64}"
WEB = f"{REPOSITORY}/web@sha256:{'2' * 64}"
WORDS = f"core={CORE} web={WEB}"
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def record(**changes: object) -> dict[str, object]:
    base = scan_record.build(
        commit=COMMIT,
        tree=TREE,
        images=WORDS,
        advisories={"VulnerabilityDB": {"UpdatedAt": "2026-12-18T06:00:00Z"}},
        scanners=["trivy@sha256:x"],
        result="pass",
        scanned_at="2026-12-18T10:00:00Z",
        run="https://github.com/x/y/actions/runs/1",
    )
    return {**base, **changes}


class ReusableTest(unittest.TestCase):
    def check(self, value: object, images: str = WORDS, tree: str = TREE) -> str | None:
        return scan_record.reusable(
            value, scan_record.parse_images(images), tree, NOW, timedelta(hours=24)
        )

    def test_a_fresh_passed_record_of_the_same_tree_and_digests_is_reused(self) -> None:
        self.assertIsNone(self.check(record()))
        # The order of the release's resolve output does not matter.
        self.assertIsNone(self.check(record(), images=f"web={WEB}\ncore={CORE}\n"))

    def test_a_failed_scan_is_never_reused(self) -> None:
        self.assertIn("did not pass", self.check(record(result="fail")) or "")

    def test_another_tree_is_not_reused(self) -> None:
        self.assertIn("scanned tree", self.check(record(), tree="c" * 40) or "")

    def test_other_digests_are_not_reused(self) -> None:
        other = f"core={CORE} web={REPOSITORY}/web@sha256:{'3' * 64}"
        self.assertIn("other image digests", self.check(record(), images=other) or "")
        self.assertIn(
            "other image digests", self.check(record(), images=f"core={CORE}") or ""
        )

    def test_an_old_record_is_not_reused(self) -> None:
        old = record(scannedAt="2026-12-17T11:59:00Z")
        self.assertIn("h old", self.check(old) or "")
        self.assertIsNone(self.check(record(scannedAt="2026-12-17T12:01:00+00:00")))

    def test_a_record_from_the_future_or_without_time_is_not_reused(self) -> None:
        self.assertIn(
            "future", self.check(record(scannedAt="2026-12-18T13:00:00Z")) or ""
        )
        self.assertIn(
            "scan time", self.check(record(scannedAt="2026-12-18T10:00")) or ""
        )
        self.assertIn("scan time", self.check(record(scannedAt=None)) or "")

    def test_an_unknown_schema_is_not_reused(self) -> None:
        self.assertIn("schema", self.check(record(schema=2)) or "")
        self.assertIn("schema", self.check([]) or "")


class BuildTest(unittest.TestCase):
    def test_rejects_invalid_input(self) -> None:
        for changes in (
            {"commit": "abc"},
            {"tree": "x" * 40},
            {"result": "ok"},
            {"images": "core=latest"},
            {"images": f"core={CORE} core={CORE}"},
            {"images": ""},
            {"scanned_at": "yesterday"},
        ):
            arguments = {
                "commit": COMMIT,
                "tree": TREE,
                "images": WORDS,
                "advisories": {},
                "scanners": [],
                "result": "pass",
                "scanned_at": "2026-12-18T10:00:00Z",
                **changes,
            }
            with (
                self.subTest(changes=changes),
                self.assertRaises(scan_record.RecordError),
            ):
                scan_record.build(**arguments)  # type: ignore[arg-type]


class CommandLineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name)
        (self.path / "trivy-version.json").write_text('{"Version": "0.72.0"}')
        (self.path / "scanned-images.txt").write_text(f"core={CORE}\nweb={WEB}\n")

    def tearDown(self) -> None:
        self.directory.cleanup()

    def run_main(self, *argv: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            status = scan_record.main(list(argv))
        return status, output.getvalue()

    def write(self, result: str = "pass") -> Path:
        target = self.path / "vulnerability-scan.json"
        status, _ = self.run_main(
            "write",
            "--output",
            str(target),
            "--commit",
            COMMIT,
            "--tree",
            TREE,
            "--images",
            WORDS,
            "--advisories",
            str(self.path / "trivy-version.json"),
            "--scanners",
            "trivy@sha256:x osv@sha256:y",
            "--result",
            result,
            "--scanned-at",
            "2026-12-18T10:00:00Z",
        )
        self.assertEqual(status, 0)
        return target

    def check(self, target: Path, tree: str = TREE) -> tuple[int, str]:
        return self.run_main(
            "check",
            "--record",
            str(target),
            "--images",
            str(self.path / "scanned-images.txt"),
            "--tree",
            tree,
            "--now",
            "2026-12-18T12:00:00Z",
        )

    def test_written_record_round_trips(self) -> None:
        target = self.write()
        written = json.loads(target.read_text())
        self.assertEqual(written["advisoryDatabase"], {"Version": "0.72.0"})
        self.assertEqual(written["scanners"], ["trivy@sha256:x", "osv@sha256:y"])
        status, output = self.check(target)
        self.assertEqual(status, 0, output)
        self.assertIn("reusing the passed full scan", output)

    def test_check_refuses_with_a_reason(self) -> None:
        status, output = self.check(self.write("fail"))
        self.assertEqual(status, 1)
        self.assertIn("no reusable scan: the recorded scan did not pass", output)
        status, output = self.check(self.path / "missing.json")
        self.assertEqual(status, 1)
        self.assertIn("cannot read the record", output)

    def test_unreadable_release_images_are_a_usage_error(self) -> None:
        (self.path / "scanned-images.txt").write_text("core=latest\n")
        status, _ = self.check(self.write())
        self.assertEqual(status, 2)


if __name__ == "__main__":
    unittest.main()
