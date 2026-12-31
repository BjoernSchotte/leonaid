#!/usr/bin/env python3
"""Compose input for the film of one persona session.

    film.py REPORT_DIR ID [ID ...]

Reads, from a persona panel report folder, the session video (<ID>.webm), the
Playwright trace (<ID>-trace.jsonl), the guard's command log
(<ID>-actions.jsonl) and the report (<ID>.json), and writes
<ID>.compose.json: the screencast compose input (version 1). Events come from
the trace (time, click point, key, typed length, navigation); subtitles are
the persona's own command descriptions; the opening card names the persona
and its scenario, the closing card carries its verdict. Typed text never
leaves the trace: an event carries only its length.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.persona_panel.sheets import Sheet, SheetError, load

PROJECT = "LeonAid · Persona-Panel"
CLICKS = {"click", "dblclick", "check", "uncheck", "selectOption", "tap"}
KEYS = {"keyboardPress", "press"}
TYPES = {"fill", "type", "keyboardType", "keyboardInsertText"}
NAVIGATIONS = {"goto", "goBack", "goForward", "reload"}
SCROLLS = {"mouseWheel"}
# Commands that only look: they leave no action in the trace.
LOOKING = {"snapshot", "screenshot", "tab-list"}
# A command is logged just before Playwright starts its action; the slack
# only absorbs clock rounding between the hook and the trace.
LOG_SLACK_MS = 50
COUNTER = re.compile(r"\s*\(\d+\s*(?:of|von)\s*\d+\)\s*", re.I)
SCENARIO = re.compile(r"^\*\*Scenario:\*\*\s*(.+?)(?:\n\n|\Z)", re.M | re.S)


class FilmError(ValueError):
    pass


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def reduce_trace(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only what a film needs; nothing else of the raw trace is kept.

    The raw trace holds every call's parameters, among them the session
    cookie of the sign-in handoff and every typed text. The reduced trace keeps
    the clocks, the filmed actions' times, click points, keys, navigation
    addresses and the length of typed text.
    """
    filmed = CLICKS | KEYS | TYPES | NAVIGATIONS | SCROLLS
    kept: set[str] = set()
    reduced: list[dict[str, Any]] = []
    for entry in trace:
        kind = entry.get("type")
        if kind == "context-options":
            reduced.append(
                {
                    "type": kind,
                    "wallTime": entry["wallTime"],
                    "monotonicTime": entry["monotonicTime"],
                }
            )
        elif kind == "before" and entry.get("method") in filmed:
            params = entry.get("params") or {}
            method = str(entry["method"])
            safe: dict[str, Any] = {}
            if method in KEYS and "key" in params:
                safe["key"] = str(params["key"])
            if method in TYPES:
                safe["chars"] = len(str(params.get("value", params.get("text", ""))))
            if method in NAVIGATIONS and "url" in params:
                safe["url"] = str(params["url"])
            kept.add(str(entry["callId"]))
            reduced.append(
                {
                    "type": kind,
                    "callId": entry["callId"],
                    "method": method,
                    "startTime": entry["startTime"],
                    "params": safe,
                }
            )
        elif kind == "input" and str(entry.get("callId")) in kept:
            if isinstance(entry.get("point"), dict):
                point = entry["point"]
                reduced.append(
                    {
                        "type": kind,
                        "callId": entry["callId"],
                        "point": {"x": point["x"], "y": point["y"]},
                    }
                )
        elif kind == "after" and str(entry.get("callId")) in kept:
            reduced.append(
                {"type": kind, "callId": entry["callId"], "endTime": entry["endTime"]}
            )
    return reduced


def trace_events(
    trace: list[dict[str, Any]],
) -> tuple[float, float, list[dict[str, Any]]]:
    """(wall clock, monotonic clock) at video start and the film events.

    The video starts with the browser context, so its first frame is the
    context's monotonic time; event times are offsets from it.
    """
    context = next((e for e in trace if e.get("type") == "context-options"), None)
    if context is None:
        raise FilmError("the trace has no context-options entry")
    wall0, mono0 = float(context["wallTime"]), float(context["monotonicTime"])
    points = {
        e["callId"]: e["point"]
        for e in trace
        if e.get("type") == "input" and isinstance(e.get("point"), dict)
    }
    ends = {e["callId"]: float(e["endTime"]) for e in trace if e.get("type") == "after"}
    events = []
    for entry in trace:
        if entry.get("type") != "before":
            continue
        method = str(entry.get("method"))
        call = entry.get("callId")
        start = float(entry["startTime"]) - mono0
        end = ends.get(call, float(entry["startTime"])) - mono0
        params = entry.get("params") or {}
        event: dict[str, Any] = {"atMs": round(start), "endMs": round(max(end, start))}
        point = points.get(call)
        if point is not None:
            event["x"], event["y"] = round(point["x"], 1), round(point["y"], 1)
        if method in CLICKS:
            if point is None:
                continue
            event["kind"] = "click"
        elif method in KEYS:
            event["kind"] = "key"
            event["key"] = str(params.get("key", ""))
        elif method in TYPES:
            event["kind"] = "type"
            event["chars"] = int(
                params.get("chars")
                or len(str(params.get("value", params.get("text", ""))))
            )
        elif method in NAVIGATIONS:
            event["kind"] = "navigate"
            if params.get("url"):
                event["url"] = str(params["url"])
        elif method in SCROLLS:
            event["kind"] = "scroll"
        else:
            continue
        if start < 0:
            continue
        events.append(event)
    events.sort(key=lambda event: event["atMs"])
    return wall0, mono0, events


def attach_captions(
    events: list[dict[str, Any]], actions: list[dict[str, Any]], wall0: float
) -> None:
    """Give each acting command's description to the first event it caused."""
    taken: set[int] = set()
    for action in sorted(actions, key=lambda a: a["wallMs"]):
        if action.get("verb") in LOOKING:
            continue
        caption = COUNTER.sub(" ", str(action.get("description") or "")).strip()
        if not caption:
            continue
        at = float(action["wallMs"]) - wall0 - LOG_SLACK_MS
        for index, event in enumerate(events):
            if index not in taken and event["atMs"] >= at:
                event["caption"] = caption
                taken.add(index)
                break


def scenario_of(sheet: Sheet) -> str:
    match = SCENARIO.search(sheet.text)
    text = " ".join(match.group(1).split()) if match else sheet.role
    first = re.split(r"(?<=[.?!])\s", text, maxsplit=1)[0]
    return first


def compose(folder: Path, sheet: Sheet) -> dict[str, Any]:
    video = folder / f"{sheet.id}.webm"
    trace_path = folder / f"{sheet.id}-trace.jsonl"
    for required in (video, trace_path):
        if not required.exists():
            raise FilmError(f"{sheet.id}: {required.name} is missing in {folder}")
    wall0, _, events = trace_events(read_jsonl(trace_path))
    actions_path = folder / f"{sheet.id}-actions.jsonl"
    if actions_path.exists():
        attach_captions(events, read_jsonl(actions_path), wall0)
    report_path = folder / f"{sheet.id}.json"
    verdict = ""
    if report_path.exists():
        verdict = str(json.loads(report_path.read_text("utf-8")).get("verdict") or "")
    width, height = sheet.viewport
    return {
        "version": 1,
        "project": PROJECT,
        "title": f"{sheet.name}, {sheet.role}",
        "question": scenario_of(sheet),
        "result": verdict or "Synthetischer Persona-Lauf, ohne Urteil der Persona.",
        "reference": f"{folder.name} · {sheet.id} · synthetisch",
        "video": video.name,
        "viewport": {"width": width, "height": height},
        "language": "de",
        "events": events,
    }


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    folder = Path(argv[0])
    try:
        sheets = {sheet.id: sheet for sheet in load()}
        for sheet_id in argv[1:]:
            if sheet_id not in sheets:
                raise FilmError(f"unknown persona {sheet_id}")
            result = compose(folder, sheets[sheet_id])
            target = folder / f"{sheet_id}.compose.json"
            target.write_text(
                json.dumps(result, ensure_ascii=False, indent=1) + "\n",
                encoding="utf-8",
            )
            captions = sum(1 for event in result["events"] if "caption" in event)
            print(
                f"{sheet_id}: {target.name} with {len(result['events'])} events, "
                f"{captions} subtitles"
            )
    except (FilmError, SheetError, OSError, KeyError, ValueError) as error:
        print(f"persona-panel film: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
