#!/usr/bin/env python3
"""Run choice of nightly-watchdog.yml.

``latest``: the run nightly-watchdog.yml judges for one entry, read as the
runs API JSON from stdin: for ``--event push`` the newest completed run that
was not cancelled (cancelled by hand: nothing to judge), for ``--event
schedule`` the newest completed run whose title contains ``--word``. Prints
``id<TAB>conclusion<TAB>created_at<TAB>url`` or nothing.

Since decision E-072 a push to main runs no test suite (its pull request ran
them); the base lookup and proof reuse of the former post-merge tier are gone.

Standard library only (runs on the plain runner Python).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from typing import Any


def newest_first(runs: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return sorted(
        (run for run in runs if isinstance(run, Mapping)),
        key=lambda run: (str(run.get("created_at", "")), int(run.get("id") or 0)),
        reverse=True,
    )


def pick_latest(
    runs: Sequence[Mapping[str, Any]], event: str, word: str = ""
) -> Mapping[str, Any] | None:
    for run in newest_first(runs):
        if run.get("status", "completed") != "completed" or run.get("event") != event:
            continue
        if event == "push" and run.get("conclusion") == "cancelled":
            continue
        if word and word not in str(run.get("display_title", "")):
            continue
        return run
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    latest = commands.add_parser(
        "latest", help="watchdog run choice (runs JSON on stdin)"
    )
    latest.add_argument("--event", required=True, choices=("push", "schedule"))
    latest.add_argument("--word", default="")
    args = parser.parse_args(argv)
    data = json.load(sys.stdin)
    listed = data.get("workflow_runs") if isinstance(data, dict) else None
    run = pick_latest(listed if isinstance(listed, list) else [], args.event, args.word)
    if run is not None:
        print(
            "\t".join(
                str(run.get(key, ""))
                for key in ("id", "conclusion", "created_at", "html_url")
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
