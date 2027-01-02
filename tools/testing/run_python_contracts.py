#!/usr/bin/env python3
"""Run independent Python contract scripts, each in a process of its own.

Almost every script imports the whole application (about 2.5 s, 3.5 s on a CI
runner) before its first check. This runner imports it once and forks per
script: each child starts from the same untouched modules, so nothing a script
changes reaches the next one.
"""

import importlib
import os
from pathlib import Path
import runpy
import sys
import threading

PRELOAD = "leonaid.entrypoints.fastapi.platform"


def run(contract: str) -> int:
    """Exit status of the script, as if started with `python contract`."""
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if child == 0:
        # Like the interpreter: the script's directory comes first. An uncaught
        # exception or sys.exit() ends this process with the usual status.
        sys.argv = [contract]
        sys.path[0] = str(Path(contract).resolve().parent)
        runpy.run_path(contract, run_name="__main__")
        sys.exit(0)
    return os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])


def main(contracts: list[str], preload: str = PRELOAD) -> int:
    importlib.import_module(preload)
    if threading.active_count() != 1:
        # A thread does not survive a fork; its locks could stay held forever.
        names = ", ".join(thread.name for thread in threading.enumerate())
        print(
            f"contract-runner: ERROR: {preload} starts threads: {names}",
            file=sys.stderr,
        )
        return 1
    for contract in contracts:
        print(f"contract-runner: {contract}", flush=True)
        status = run(contract)
        if status != 0:
            print(
                f"contract-runner: ERROR: {contract} ended with status {status}",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
