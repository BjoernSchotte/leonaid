#!/usr/bin/env python3
"""Prove the watchdog's run choice."""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from tools.ci import post_merge  # noqa: E402

FAILURES: list[str] = []


def expect(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def run(
    number: int,
    event: str,
    conclusion: str,
    sha: str,
    branch: str = "main",
    title: str = "LeonAid CI post-merge",
) -> dict[str, Any]:
    return {
        "id": number,
        "event": event,
        "status": "completed",
        "conclusion": conclusion,
        "head_sha": sha,
        "head_branch": branch,
        "display_title": title,
        "created_at": f"2026-11-08T10:{number:02d}:00Z",
        "html_url": f"https://github.com/o/r/actions/runs/{number}",
    }


def latest(runs: list[dict[str, Any]], *args: str) -> str:
    printed = io.StringIO()
    stdin = sys.stdin
    sys.stdin = io.StringIO(json.dumps({"workflow_runs": runs}))
    try:
        with contextlib.redirect_stdout(printed):
            post_merge.main(["latest", *args])
    finally:
        sys.stdin = stdin
    return printed.getvalue().split("\t")[1] if printed.getvalue() else ""


def test_watchdog() -> None:
    red, green = run(1, "push", "failure", "a"), run(2, "push", "success", "b")
    cancelled = run(3, "push", "cancelled", "c")
    for runs, want, what in (
        ([red, cancelled], "failure", "cancelled after red keeps the issue open"),
        ([red, green, cancelled], "success", "green after red closes it"),
        ([red], "failure", "a red post-merge run opens the issue"),
        ([cancelled], "", "only cancelled runs: nothing to judge"),
        (
            [red, run(4, "schedule", "success", "d")],
            "failure",
            "push entries see pushes",
        ),
    ):
        got = latest(runs, "--event", "push")
        expect(got == want, f"watchdog push: {what}: {got!r} != {want!r}")
    nightly = run(
        5, "schedule", "failure", "e", title="LeonAid CI nightly (every E2E leaf)"
    )
    other = run(6, "schedule", "success", "f", title="LeonAid CI main every 3 hours")
    expect(
        latest([nightly, other], "--event", "schedule", "--word", "nightly")
        == "failure",
        "a schedule entry with a word matches only its runs",
    )
    expect(
        latest([run(7, "schedule", "cancelled", "g")], "--event", "schedule")
        == "cancelled",
        "a cancelled scheduled run still counts (scheduled runs are never cancelled)",
    )


def main() -> int:
    test_watchdog()
    if FAILURES:
        for failure in FAILURES:
            print(f"post-merge-test: ERROR: {failure}", file=sys.stderr)
        return 1
    print("post-merge-test: OK: watchdog run choice")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
