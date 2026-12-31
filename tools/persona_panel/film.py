#!/usr/bin/env python3
"""Films of persona sessions: compose input, rendering and an index page.

    film.py REPORT_DIR [--render [--max-mb N]] [ID ...]

Without IDs it takes every persona with a video (<ID>.webm) in REPORT_DIR.

Reads, from a persona panel report folder, the session video (<ID>.webm), the
Playwright trace (<ID>-trace.jsonl), the guard's command log
(<ID>-actions.jsonl) and the report (<ID>.json), and writes
<ID>.compose.json: the screencast compose input (version 1). Events come from
the trace (time, click point, key, typed length, navigation); subtitles are
the persona's own command descriptions; the opening card names the persona
and its scenario, the closing card carries its verdict. Typed text never
leaves the trace: an event carries only its length.

--render renders each film with the screencast image (env
LEONAID_SCREENCAST_IMAGE, default openfactory-screencast:1.3-compose) in a
locked-down container without network into REPORT_DIR/films/<ID>/, and writes
REPORT_DIR/films/index.html: each film with the persona's final screenshot
and links to its report and the run's synthesis. --max-mb N (or env
LEONAID_FILM_MAX_MB) sets the size budget of one film; 0 or none means no
budget. Without it the screencast's own default applies.
"""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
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
# A command that caused no action within this time (it failed, or only
# looked) gives its subtitle to nothing, never to a later action.
MAX_LAG_MS = 3000
COUNTER = re.compile(r"\s*\(\d+\s*(?:of|von)\s*\d+\)\s*", re.I)
# Subtitles have at most two lines on the film.
CAPTION_LIMIT = 80
IMAGE = os.environ.get("LEONAID_SCREENCAST_IMAGE", "openfactory-screencast:1.3-compose")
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
        caption = short(COUNTER.sub(" ", str(action.get("description") or "")))
        if not caption:
            continue
        at = float(action["wallMs"]) - wall0 - LOG_SLACK_MS
        for index, event in enumerate(events):
            if index not in taken and event["atMs"] >= at:
                if event["atMs"] - at <= MAX_LAG_MS:
                    event["caption"] = caption
                    taken.add(index)
                break


def short(text: str, limit: int = CAPTION_LIMIT) -> str:
    """One line of text, cut at a word boundary to fit the film."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "…"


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
    report: dict[str, Any] = {}
    if report_path.exists():
        report = json.loads(report_path.read_text("utf-8"))
    verdict = " ".join(str(report.get("verdict") or "").split())
    goal = " ".join(str(report.get("goal") or "").split())
    width, height = sheet.viewport
    return {
        "version": 1,
        "project": PROJECT,
        "title": f"{sheet.name}, {sheet.role}",
        "question": goal or scenario_of(sheet),
        "result": verdict or "Synthetischer Persona-Lauf, ohne Urteil der Persona.",
        "reference": f"{folder.name} · {sheet.id} · synthetisch",
        "video": video.name,
        "viewport": {"width": width, "height": height},
        "language": "de",
        "events": events,
    }


def max_mb(value: str) -> str:
    """A film size budget the screencast accepts: megabytes, or none."""
    if value.strip().lower() in {"0", "none"}:
        return "none"
    try:
        megabytes = float(value)
    except ValueError:
        raise FilmError(f"--max-mb wants megabytes or none, not {value!r}") from None
    if not 0 < megabytes <= 2000:
        raise FilmError(f"--max-mb must be between 0 and 2000, not {value}")
    return value.strip()


def render(folder: Path, sheet_id: str, budget: str | None = None) -> None:
    """Render one film; the screencast verifies it or publishes nothing."""
    films = folder / "films"
    films.mkdir(mode=0o700, exist_ok=True)
    shutil.rmtree(films / sheet_id, ignore_errors=True)
    command = [
        "docker", "run", "--rm", "--network", "none", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--pids-limit=256", "--cpus=4",
        "--memory=6g", "--shm-size=512m",
        "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
        "-v", f"{folder.resolve()}:/in:ro", "-v", f"{films.resolve()}:/out",
        IMAGE, "compose",
        *(["--max-mb", budget] if budget else []),
        f"/in/{sheet_id}.compose.json", f"/out/{sheet_id}",
    ]  # fmt: skip
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        tail = (done.stderr or done.stdout).strip().splitlines()[-3:]
        raise FilmError(f"{sheet_id}: rendering failed: {' / '.join(tail)}")
    print(f"{sheet_id}: films/{sheet_id}/review.mp4")


def index(folder: Path, sheets: dict[str, Sheet]) -> Path:
    """films/index.html: every rendered film with screenshot and report."""
    rows = []
    for sheet_id, sheet in sheets.items():
        film = folder / "films" / sheet_id / "review.mp4"
        if not film.exists():
            continue
        name = html.escape(f"{sheet.name}, {sheet.role}")
        links = [f'<a href="{sheet_id}/review.mp4">Film</a>']
        for label, linked in (
            ("Bericht", f"{sheet_id}.md"),
            ("Endstand", f"{sheet_id}-final.png"),
        ):
            if (folder / linked).exists():
                links.append(f'<a href="../{linked}">{label}</a>')
        still = (
            f'<img src="../{sheet_id}-final.png" alt="Endstand von {name}">'
            if (folder / f"{sheet_id}-final.png").exists()
            else ""
        )
        rows.append(
            f"<section><h2>{html.escape(sheet_id)}: {name}</h2>"
            f'<div class="pair"><video controls preload="metadata" '
            f'src="{sheet_id}/review.mp4"><track kind="captions" srclang="de" '
            f'src="{sheet_id}/review.vtt" default></video>{still}</div>'
            f"<p>{' · '.join(links)}</p></section>"
        )
    synthesis = (
        '<p><a href="../synthesis.md">Synthese des Laufs</a></p>'
        if (folder / "synthesis.md").exists()
        else ""
    )
    page = f"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Persona-Panel {html.escape(folder.name)}</title>
<style>
body {{ font: 16px/1.5 system-ui, sans-serif; margin: 2rem auto; max-width: 72rem;
  padding: 0 1rem; color: #14232b; }}
.pair {{ display: grid; grid-template-columns: 3fr 1fr; gap: 1rem; align-items: start; }}
video, img {{ width: 100%; border: 1px solid #c9d3d8; border-radius: 6px; }}
section {{ margin-block: 2.5rem; }}
</style></head><body>
<h1>Persona-Panel {html.escape(folder.name)}</h1>
<p>Synthetische Sitzungen: erfundene Personas, keine Nutzerforschung.</p>
{synthesis}
{"".join(rows) or "<p>Keine Filme.</p>"}
</body></html>
"""
    target = folder / "films" / "index.html"
    target.write_text(page, encoding="utf-8")
    return target


def main(argv: list[str]) -> int:
    rendering = "--render" in argv
    argv = [arg for arg in argv if arg != "--render"]
    budget_text = os.environ.get("LEONAID_FILM_MAX_MB")
    if "--max-mb" in argv:
        at = argv.index("--max-mb")
        if at + 1 >= len(argv):
            print(__doc__, file=sys.stderr)
            return 2
        budget_text = argv[at + 1]
        del argv[at : at + 2]
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        budget = max_mb(budget_text) if budget_text else None
    except FilmError as error:
        print(f"persona-panel film: {error}", file=sys.stderr)
        return 2
    folder = Path(argv[0])
    failed = []
    try:
        sheets = {sheet.id: sheet for sheet in load()}
        ids = argv[1:] or sorted(
            path.stem for path in folder.glob("*.webm") if path.stem in sheets
        )
        if not ids:
            raise FilmError(f"no persona video in {folder}")
        for sheet_id in ids:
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
            if rendering:
                try:
                    render(folder, sheet_id, budget)
                except FilmError as error:
                    print(f"persona-panel film: {error}", file=sys.stderr)
                    failed.append(sheet_id)
        if rendering:
            print(f"index: {index(folder, {i: sheets[i] for i in ids})}")
    except (FilmError, SheetError, OSError, KeyError, ValueError) as error:
        print(f"persona-panel film: {error}", file=sys.stderr)
        return 1
    if failed:
        print(f"persona-panel film: not rendered: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
