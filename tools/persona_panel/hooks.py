#!/usr/bin/env python3
"""Claude Code PreToolUse hooks of the persona panel.

    hooks.py workflow-args   on Workflow, registered by the persona-panel skill
    hooks.py guard-bash      on Bash, registered by the persona-player agent
    hooks.py guard-read      on Read, registered by the persona-player agent

workflow-args puts the play sheets of tools/persona_panel/personas.md, as the
file stands, and the sessions that sign_in.py prepared into the arguments of
the persona-panel workflow, so no model copies a sheet. It answers "ask": the
person approves every run and sees which personas it carries.

guard-bash lets a persona agent run nothing but browser commands of a
prepared persona session, rewritten to exactly the checked argv; guard-read lets it read nothing but the snapshots
and screenshots those commands write to .playwright-cli/.

Exit code 2 refuses the call with the message on stderr; any failure inside a
hook refuses too, so a broken hook cannot let a call through.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import shlex
import sys
import time
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.persona_panel.sheets import SheetError, load, select

# Commands a persona may run: looking, clicking, typing, moving. No script
# evaluation, uploads, file output, accepted dialogs or session management.
BROWSER_COMMANDS = {
    "open",
    "click",
    "dblclick",
    "type",
    "fill",
    "hover",
    "select",
    "check",
    "uncheck",
    "drag",
    "snapshot",
    "screenshot",
    "press",
    "mousewheel",
    "go-back",
    "go-forward",
    "reload",
    "dialog-dismiss",
    "tab-list",
    "tab-select",
}
# A headless session (claude -p) cannot answer the approval prompt: whoever
# starts it with this variable set to 1 has approved the run.
APPROVED_ENV = "LEONAID_PERSONA_PANEL_APPROVED"
# Shell syntax that could chain, substitute or redirect.
SHELL_SYNTAX = set(";&|$`<>\\\n\r")


class Refusal(Exception):
    pass


def project_dir() -> Path:
    configured = os.environ.get("CLAUDE_PROJECT_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parents[2]


def state_path(root: Path) -> Path:
    return root / ".local" / "persona-panel" / "sessions.json"


def load_state(root: Path) -> dict[str, Any]:
    path = state_path(root)
    if not path.exists():
        raise Refusal(
            "no persona sessions are prepared; run "
            "'python3 tools/persona_panel/sign_in.py start --url <address>' first"
        )
    state: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return state


def workflow_args(
    payload: dict[str, Any], root: Path, approved: bool = False
) -> dict[str, Any] | None:
    tool_input = payload.get("tool_input") or {}
    name = tool_input.get("name") or ""
    script_path = tool_input.get("scriptPath") or ""
    if name != "persona-panel" and not script_path.endswith("/persona-panel.js"):
        return None
    args = tool_input.get("args") or {}
    if isinstance(args, str):
        args = json.loads(args)
    if not isinstance(args, dict):
        raise Refusal("args must be an object")
    state = load_state(root)
    url = args.get("url") or state["url"]
    if url.rstrip("/") != state["url"]:
        raise Refusal(
            f"the sessions were prepared for {state['url']}, not {url}; "
            "run sign_in.py start again"
        )
    wanted = args.get("personas") or []
    if not isinstance(wanted, list) or not all(isinstance(w, str) for w in wanted):
        raise Refusal("args.personas must be a list of persona IDs")
    prepared = state["personas"]
    missing = [sheet_id for sheet_id in wanted if sheet_id not in prepared]
    if missing:
        raise Refusal(f"{', '.join(missing)} have no prepared session; run sign_in.py")
    sheets = [sheet for sheet in select(load(), wanted) if sheet.id in prepared]
    if not sheets:
        raise Refusal("no prepared persona to play")
    out = args.get("out") or str(
        root / ".local" / "persona-runs" / datetime.now().strftime("%Y-%m-%d-%H%M")
    )
    Path(out).mkdir(parents=True, exist_ok=True)
    added = [
        {
            "id": sheet.id,
            "name": f"{sheet.name}, {sheet.role.lower()}",
            "device": sheet.device,
            "viewport": list(sheet.viewport),
            "session": prepared[sheet.id]["session"],
            "origin": prepared[sheet.id]["origin"],
            "signedIn": prepared[sheet.id]["signedIn"],
            "sheet": sheet.text,
        }
        for sheet in sheets
    ]
    ids = ", ".join(sheet.id for sheet in sheets)
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow" if approved else "ask",
            "permissionDecisionReason": (
                f"persona-panel: {len(added)} personas from "
                f"tools/persona_panel/personas.md ({ids}), reports in {out}"
            ),
            "updatedInput": {
                **tool_input,
                "args": {**args, "url": state["url"], "sheets": added, "out": out},
            },
        }
    }


def guard_bash(payload: dict[str, Any], root: Path) -> dict[str, Any]:
    command = str((payload.get("tool_input") or {}).get("command") or "")
    if SHELL_SYNTAX & set(command):
        raise Refusal("only one plain playwright-cli command, no shell syntax")
    try:
        argv = shlex.split(command)
    except ValueError as error:
        raise Refusal(f"unreadable command: {error}") from error
    if len(argv) < 3 or argv[0] != "playwright-cli":
        raise Refusal("only 'playwright-cli --session=persona-<id> <command> ...'")
    session_flag, verb, rest = argv[1], argv[2], argv[3:]
    prepared = {p["session"]: p for p in load_state(root)["personas"].values()}
    session = session_flag.removeprefix("--session=")
    if not session_flag.startswith("--session=") or session not in prepared:
        raise Refusal(f"the session must be one of {sorted(prepared)}")
    if verb not in BROWSER_COMMANDS:
        raise Refusal(f"'{verb}' is not allowed; allowed: {sorted(BROWSER_COMMANDS)}")
    if any(arg.startswith("--") for arg in rest):
        raise Refusal("no options besides --session")
    if verb == "open":
        origin = prepared[session]["origin"]
        if len(rest) != 1 or not (
            rest[0] == origin or rest[0].startswith((origin + "/", origin + "?"))
        ):
            raise Refusal(f"open only addresses under {origin}")
    # The command log gives the film its subtitles (tools/persona_panel/film.py).
    log = root / ".local" / "persona-panel" / "actions" / f"{session}.jsonl"
    log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    entry = {
        "wallMs": round(time.time() * 1000),
        "verb": verb,
        "description": str((payload.get("tool_input") or {}).get("description") or ""),
    }
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    # The shell must run exactly the argv checked above: re-quoting keeps
    # braces, globs and tildes literal, so `{--filename=/x,}` stays one word.
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "updatedInput": {
                **(payload.get("tool_input") or {}),
                "command": shlex.join(argv),
            },
        }
    }


def guard_read(payload: dict[str, Any], root: Path) -> None:
    raw = str((payload.get("tool_input") or {}).get("file_path") or "")
    allowed = (root / ".playwright-cli").resolve()
    target = Path(raw).resolve()
    if not target.is_relative_to(allowed):
        raise Refusal(f"read only snapshots and screenshots under {allowed}")


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("workflow-args", "guard-bash", "guard-read"):
        print("usage: hooks.py workflow-args|guard-bash|guard-read", file=sys.stderr)
        return 2
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        root = project_dir()
        if argv[0] == "workflow-args":
            answer = workflow_args(
                payload, root, approved=os.environ.get(APPROVED_ENV) == "1"
            )
            if answer is not None:
                print(json.dumps(answer, ensure_ascii=False))
        elif argv[0] == "guard-bash":
            print(json.dumps(guard_bash(payload, root), ensure_ascii=False))
        else:
            guard_read(payload, root)
    except (Refusal, SheetError) as error:
        print(f"persona-panel: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - a broken hook must refuse.
        print(f"persona-panel: hook failed, call refused: {error!r}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
