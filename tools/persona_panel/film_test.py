#!/usr/bin/env python3
"""Persona panel film: compose input from trace, command log and report."""

import json
from pathlib import Path
import sys
import tempfile
from typing import Any
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.persona_panel.film import (  # noqa: E402
    FilmError,
    attach_captions,
    compose,
    max_mb,
    reduce_trace,
    short,
    trace_events,
)
from tools.persona_panel.sheets import parse  # noqa: E402

WALL0 = 1_798_732_279_195
SHEET = """## ABC: Tester

Ada Beispiel, 30, tests things.

**Account:** none

**Device:** phone

**Host:** public

**Scenario:** Ada wants to order. Then she leaves.

**Worries:** None.
"""
TRACE: list[dict[str, Any]] = [
    {"type": "context-options", "wallTime": WALL0, "monotonicTime": 690.0},
    {"type": "before", "callId": "c1", "method": "goto", "startTime": 707.0,
     "params": {"url": "https://app.invalid/"}},
    {"type": "after", "callId": "c1", "endTime": 730.0},
    {"type": "before", "callId": "c2", "method": "fill", "startTime": 964.0,
     "params": {"selector": "aria-ref=e3", "value": "Ada Beispiel"}},
    {"type": "input", "callId": "c2", "inputSnapshot": "input@c2"},
    {"type": "after", "callId": "c2", "endTime": 976.0},
    {"type": "before", "callId": "c3", "method": "click", "startTime": 2050.0,
     "params": {"selector": "aria-ref=e4"}},
    {"type": "input", "callId": "c3", "point": {"x": 238.42, "y": 76.93}},
    {"type": "after", "callId": "c3", "endTime": 2078.0},
    {"type": "before", "callId": "c4", "method": "keyboardPress", "startTime": 3157.0,
     "params": {"key": "Enter"}},
    {"type": "after", "callId": "c4", "endTime": 3159.0},
    {"type": "before", "callId": "c5", "method": "ariaSnapshot", "startTime": 3200.0,
     "params": {}},
    {"type": "before", "callId": "c6", "method": "click", "startTime": 3300.0,
     "params": {}},
]  # fmt: skip
ACTIONS: list[dict[str, Any]] = [
    {"wallMs": WALL0 + 250, "verb": "fill", "description": "Ich trage ein. (2 of 40)"},
    {"wallMs": WALL0 + 1300, "verb": "snapshot", "description": "Ich schaue."},
    {"wallMs": WALL0 + 1340, "verb": "click", "description": "Ich klicke."},
    {"wallMs": WALL0 + 2450, "verb": "press", "description": ""},
]


class FilmTests(unittest.TestCase):
    def test_trace_becomes_events_without_typed_text(self) -> None:
        wall0, _, events = trace_events(TRACE)
        self.assertEqual(wall0, WALL0)
        self.assertEqual(
            [(e["kind"], e["atMs"]) for e in events],
            [("navigate", 17), ("type", 274), ("click", 1360), ("key", 2467)],
        )
        self.assertEqual(events[1]["chars"], 12)
        self.assertNotIn("Ada Beispiel", json.dumps(events))
        self.assertEqual((events[2]["x"], events[2]["y"]), (238.4, 76.9))
        self.assertEqual(events[3]["key"], "Enter")

    def test_a_shortcut_becomes_one_stroke(self) -> None:
        shortcut = [TRACE[0], {**TRACE[-4], "params": {"key": "Control+k"}}]
        self.assertEqual(shortcut[1]["method"], "keyboardPress")
        _, _, events = trace_events(shortcut)
        self.assertEqual([(e["kind"], e.get("chars")) for e in events], [("type", 1)])

    def test_captions_follow_their_commands(self) -> None:
        wall0, _, events = trace_events(TRACE)
        attach_captions(events, ACTIONS, wall0)
        self.assertEqual(
            [e.get("caption") for e in events],
            [None, "Ich trage ein.", "Ich klicke.", None],
        )

    def test_a_failed_command_captions_nothing(self) -> None:
        wall0, _, events = trace_events(TRACE)
        failed = [{"wallMs": WALL0 - 5000, "verb": "goto", "description": "Kaputt."}]
        attach_captions(events, failed, wall0)
        self.assertEqual([e.get("caption") for e in events], [None] * 4)

    def test_long_subtitles_are_cut_at_a_word(self) -> None:
        text = "Ich " + "suche die Liste der offenen Bestellungen " * 4
        cut = short(text)
        self.assertLessEqual(len(cut), 90)
        self.assertTrue(cut.endswith("…"))
        self.assertEqual(short("  Kurz  und   gut. "), "Kurz und gut.")

    def test_cards_fit_the_screencast_limits(self) -> None:
        (sheet,) = parse(SHEET)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "ABC.webm").write_bytes(b"")
            (folder / "ABC-trace.jsonl").write_text(
                "\n".join(json.dumps(e) for e in TRACE), encoding="utf-8"
            )
            long = "Ich prüfe <b>alle</b> Rechnungen. " * 12
            (folder / "ABC.json").write_text(
                json.dumps({"goal": long, "verdict": long}), encoding="utf-8"
            )
            result = compose(folder, sheet)
        for field in ("question", "result"):
            self.assertLessEqual(len(result[field]), 140)
            self.assertTrue(result[field].endswith("…"))
            self.assertNotRegex(result[field], "[<>]")

    def test_film_size_budget(self) -> None:
        self.assertEqual(max_mb("100"), "100")
        self.assertEqual(max_mb("none"), "none")
        self.assertEqual(max_mb("0"), "none")
        for bad in ("-5", "abc", "5000"):
            with self.assertRaises(FilmError):
                max_mb(bad)

    def test_compose_input_for_a_session(self) -> None:
        (sheet,) = parse(SHEET)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            with self.assertRaises(FilmError):
                compose(folder, sheet)
            (folder / "ABC.webm").write_bytes(b"")
            (folder / "ABC-trace.jsonl").write_text(
                "\n".join(json.dumps(e) for e in TRACE), encoding="utf-8"
            )
            (folder / "ABC-actions.jsonl").write_text(
                "\n".join(json.dumps(a) for a in ACTIONS), encoding="utf-8"
            )
            (folder / "ABC.json").write_text(
                json.dumps({"goal": "Ich will bestellen.", "verdict": "Gern wieder."}),
                encoding="utf-8",
            )
            result = compose(folder, sheet)
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["title"], "Ada Beispiel, Tester")
        self.assertEqual(result["question"], "Ich will bestellen.")
        self.assertEqual(result["result"], "Gern wieder.")
        self.assertEqual(result["video"], "ABC.webm")
        self.assertEqual(result["viewport"], {"width": 375, "height": 812})
        self.assertEqual(len(result["events"]), 4)

    def test_reduced_trace_keeps_no_secret(self) -> None:
        raw = [
            *TRACE,
            {"type": "before", "callId": "c9", "method": "addCookies", "startTime": 700.0,
             "params": {"cookies": [{"name": "__Host-leonaid_session", "value": "SECRET"}]}},
            {"type": "frame-snapshot", "snapshot": {"html": "Ada Beispiel"}},
        ]  # fmt: skip
        reduced = reduce_trace(raw)
        text = json.dumps(reduced)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("Ada Beispiel", text)
        self.assertNotIn("aria-ref", text)
        self.assertEqual(trace_events(reduced)[2], trace_events(TRACE)[2])


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
