"""Exercise the actual backup cleanup function without Docker or credentials."""

from pathlib import Path
import subprocess
import tempfile

RESUME = "start c-api c-rustfs"
AWAIT = (
    "up --detach --no-deps --no-recreate --no-build --pull never "
    "--wait --wait-timeout 900 api rustfs"
)
THAW = "unpause twenty-server twenty-worker"


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    source = (root / "tools/backup/backup.sh").read_text()
    # resume_writers, await_writers and cleanup, exactly as backup.sh has them.
    functions = (
        "resume_writers() {"
        + source.split("resume_writers() {", 1)[1].split("\ntrap cleanup", 1)[0]
    )
    # Twenty restarts take ~9 minutes; the resume wait shares the pilot timeout.
    assert "wait_timeout=${LEONAID_PILOT_WAIT_TIMEOUT:-900}\n" in source
    assert '--wait-timeout "$wait_timeout"' in functions
    for stopped, services, frozen, wait, initial, resume in (
        ("true", "api rustfs", "", "true", 0, 0),
        ("true", "api rustfs", "", "true", 0, 17),
        ("true", "api rustfs", "", "true", 9, 0),
        ("true", "api rustfs", "", "true", 9, 17),
        ("false", "api rustfs", "", "true", 0, 17),
        ("true", "", "", "true", 0, 17),
        # ./leonaid upgrade: no wait; a frozen Twenty thaws first.
        ("true", "api rustfs", "", "false", 0, 0),
        ("true", "api rustfs", " twenty-server twenty-worker", "false", 0, 0),
        ("true", "api rustfs", " twenty-server twenty-worker", "false", 0, 17),
        ("true", "", " twenty-server twenty-worker", "true", 0, 0),
    ):
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary) / "stage"
            stage.mkdir()
            calls = Path(temporary) / "calls"
            result = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    """
set -eu
compose() {
  case "$*" in
    '"""
                    + AWAIT
                    + "'|'"
                    + THAW
                    + """') ;;
    *) return 99 ;;
  esac
  printf '%s\\n' "$*" >> "$calls"
  echo 'private-output-must-not-escape' >&2
  return "$resume"
}
docker() {
  [ "$*" = '"""
                    + RESUME
                    + """' ] || return 99
  printf 'docker %s\\n' "$*" >> "$calls"
  echo 'private-output-must-not-escape' >&2
  return "$resume"
}
"""
                    + functions
                    + """
trap cleanup EXIT
exit "$initial"
""",
                ],
                env={
                    "PATH": "/usr/bin:/bin",
                    "stage": str(stage),
                    "calls": str(calls),
                    "writers_stopped": stopped,
                    "restart_services": services,
                    "restart_containers": "c-api c-rustfs " if services else "",
                    "frozen_services": frozen,
                    "resume_wait": wait,
                    "initial": str(initial),
                    "resume": str(resume),
                    "project": "synthetic-test",
                    "manifest_output_tmp": "",
                    "wait_timeout": "900",
                },
                capture_output=True,
                timeout=5,
                check=False,
            )
            expected_calls: list[str] = []
            if stopped == "true":
                if frozen:
                    expected_calls.append(THAW)
                if services:
                    expected_calls.append("docker " + RESUME)
                    if wait == "true" and not resume:
                        expected_calls.append(AWAIT)
            made = calls.read_text().splitlines() if calls.exists() else []
            assert made == expected_calls, (made, expected_calls)
            failed = bool(expected_calls) and bool(resume)
            expected = initial or (1 if failed else 0)
            assert result.returncode == expected, (result.returncode, expected)
            assert not stage.exists()
            assert (b"backup: OK:" in result.stdout) == (expected == 0)
            assert (
                b"failed to resume" in result.stderr
                or b"failed to thaw" in result.stderr
            ) == failed
            assert b"private-output" not in result.stdout + result.stderr
    print(
        "backup-resume: checked thaw, restart, wait, failure propagation, original "
        "error preservation, cleanup and private-output suppression passed"
    )


if __name__ == "__main__":
    main()
