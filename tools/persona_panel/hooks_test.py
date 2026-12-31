#!/usr/bin/env python3
"""Persona panel: sheets, golden accounts and the hook guards."""

import json
import re
import shlex
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parents[2])
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.persona_panel.hooks import (  # noqa: E402
    Refusal,
    guard_bash,
    guard_read,
    workflow_args,
)
from tools.persona_panel.sheets import SheetError, load, parse, select  # noqa: E402

ROLE_OF_SHEET = {
    "KLA": "CHARITY_ADMIN",
    "ANN": "ACQUIRER",
    "CAR": "ACQUIRER",
    "FIN": "FINANCE",
    "SYS": "SYSTEM_ADMIN",
    "BER": "ACQUIRER",
    "FEL": "CHARITY_ADMIN",
    "KAI": "CHARITY_ADMIN",
    "FRI": "FINANCE_MANAGER",
    "MAR": "FINANCE_MANAGER",
    "DAN": "PRIVACY_OFFICER",
}
# Action roles a multi-role sheet must hold in the golden memberships.
MEMBERSHIPS_OF_SHEET = {
    "KAI": {"CHARITY_ADMIN", "ACQUIRER"},
    "MAR": {"CHARITY_ADMIN", "ACQUIRER"},
}
# Accounts that `./leonaid demo-tours` adds on top of the golden data.
DEMO_ACCOUNT = re.compile(r'Driver\("\w+", "([^"]+)"')
APP = "https://dev.example.invalid:28081"
PUBLIC = "https://localhost:28081"

SHEET = """## ABC: Tester

Ada Beispiel, 30, tests things.

**Account:** ada@leonaid.invalid

**Device:** phone

**Host:** app

**Scenario:** Try it.

**Worries:** None.
"""


def bash(command: str) -> dict[str, object]:
    return {"tool_input": {"command": command}}


class SheetTests(unittest.TestCase):
    def test_real_sheets_parse_and_use_active_golden_accounts(self) -> None:
        sheets = load(ROOT / "tools" / "persona_panel" / "personas.md")
        dataset = json.loads(
            (ROOT / "tests/fixtures/golden/v1/dataset.json").read_text("utf-8")
        )
        demo = set(
            DEMO_ACCOUNT.findall((ROOT / "tools/seed/demo_tours.py").read_text("utf-8"))
        )
        users = {user["email"]: user for user in dataset["users"]}
        memberships: dict[str, set[str]] = {}
        for membership in dataset["actionMemberships"]:
            memberships.setdefault(membership["userId"], set()).add(membership["role"])
        self.assertEqual(
            [sheet.id for sheet in sheets],
            [
                "KLA", "ANN", "CAR", "FIN", "SYS", "BER", "FEL",
                "KAI", "FRI", "MAR", "DAN", "DRV", "PUB",
            ],
        )  # fmt: skip
        for sheet in sheets:
            if sheet.account is None:
                self.assertEqual(sheet.host, "public")
                continue
            if sheet.account in demo:
                continue
            user = users[sheet.account]
            self.assertEqual(user["status"], "ACTIVE", sheet.id)
            self.assertEqual(user["role"], ROLE_OF_SHEET[sheet.id], sheet.id)
            self.assertLessEqual(
                MEMBERSHIPS_OF_SHEET.get(sheet.id, set()),
                memberships.get(user["id"], set()),
                sheet.id,
            )
        self.assertIn("dora.fahrer@leonaid.invalid", demo)

    def test_sheet_fields(self) -> None:
        (sheet,) = parse(SHEET)
        self.assertEqual(sheet.name, "Ada Beispiel")
        self.assertEqual(sheet.session, "persona-abc")
        self.assertEqual(sheet.viewport, (375, 812))
        self.assertTrue(sheet.text.startswith("## ABC: Tester\n"))

    def test_malformed_sheets_are_refused(self) -> None:
        for broken in (
            SHEET.replace("## ABC:", "## Abc:"),
            SHEET.replace("**Device:** phone", "**Device:** tablet"),
            SHEET.replace("**Worries:** None.", ""),
            SHEET.replace("**Host:** app", "**Host:** public"),
            SHEET.replace("ada@leonaid.invalid", "none"),
            SHEET + "\n" + SHEET,
        ):
            with self.subTest(broken=broken[:40]), self.assertRaises(SheetError):
                parse(broken)

    def test_select_refuses_unknown_ids(self) -> None:
        sheets = parse(SHEET)
        self.assertEqual(select(sheets, []), sheets)
        with self.assertRaises(SheetError):
            select(sheets, ["XYZ"])


class HookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        state = self.root / ".local" / "persona-panel" / "sessions.json"
        state.parent.mkdir(parents=True)
        state.write_text(
            json.dumps(
                {
                    "url": APP,
                    "personas": {
                        "KLA": {
                            "session": "persona-kla",
                            "origin": APP,
                            "device": "desktop",
                            "signedIn": True,
                        },
                        "PUB": {
                            "session": "persona-pub",
                            "origin": PUBLIC,
                            "device": "phone",
                            "signedIn": False,
                        },
                    },
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_browser_commands_of_prepared_sessions_pass(self) -> None:
        for command in (
            "playwright-cli --session=persona-kla snapshot",
            'playwright-cli --session=persona-kla fill e12 "Bäckerei (Mitte) 20 Stück"',
            f"playwright-cli --session=persona-kla open {APP}/admin/orders?status=open",
            f"playwright-cli --session=persona-pub open {PUBLIC}/krapfentaxi",
            "playwright-cli --session=persona-pub mousewheel 0 600",
        ):
            with self.subTest(command=command):
                answer = guard_bash(bash(command), self.root)
                rewritten = answer["hookSpecificOutput"]["updatedInput"]["command"]
                self.assertEqual(shlex.split(rewritten), shlex.split(command))

    def test_shell_expansion_stays_literal(self) -> None:
        for command, literal in (
            (
                "playwright-cli --session=persona-kla snapshot {--filename=/tmp/x,}",
                "'{--filename=/tmp/x,}'",
            ),
            ("playwright-cli --session=persona-kla type *", "'*'"),
            ("playwright-cli --session=persona-kla type ~", "'~'"),
        ):
            with self.subTest(command=command):
                answer = guard_bash(bash(command), self.root)
                rewritten = answer["hookSpecificOutput"]["updatedInput"]["command"]
                self.assertTrue(rewritten.endswith(" " + literal), rewritten)

    def test_everything_else_is_refused(self) -> None:
        for command in (
            "cat PERSONAS.md",
            "playwright-cli --session=persona-kla snapshot; cat .env.local",
            "playwright-cli --session=persona-kla snapshot && ls",
            "playwright-cli --session=persona-kla type $(cat .env.local)",
            "playwright-cli --session=persona-kla type `id`",
            "playwright-cli --session=persona-kla screenshot > /tmp/x",
            "playwright-cli --session=persona-kla snapshot\nls",
            "playwright-cli --session=persona-xyz snapshot",
            "playwright-cli --session=default snapshot",
            "playwright-cli snapshot",
            "playwright-cli --session=persona-kla run-code 'async p => 1'",
            "playwright-cli --session=persona-kla eval document.cookie",
            "playwright-cli --session=persona-kla dialog-accept",
            "playwright-cli --session=persona-kla upload /etc/passwd",
            "playwright-cli --session=persona-kla session-stop-all",
            "playwright-cli --session=persona-kla snapshot --filename=/tmp/x.md",
            "playwright-cli --session=persona-kla open https://example.com/",
            f"playwright-cli --session=persona-kla open {APP}.evil.test/",
            f"playwright-cli --session=persona-kla open {PUBLIC}/",
            "playwright-cli --session=persona-kla open file:///etc/passwd",
            "playwright-cli --session=persona-kla fill e1 'unclosed",
        ):
            with self.subTest(command=command), self.assertRaises(Refusal):
                guard_bash(bash(command), self.root)

    def test_reads_only_browser_output(self) -> None:
        output = self.root / ".playwright-cli"
        output.mkdir()
        guard_read({"tool_input": {"file_path": str(output / "page.yml")}}, self.root)
        for path in (
            self.root / ".local" / "persona-panel" / "sessions.json",
            output / ".." / ".env.local",
            Path("/etc/passwd"),
        ):
            with self.subTest(path=path), self.assertRaises(Refusal):
                guard_read({"tool_input": {"file_path": str(path)}}, self.root)

    def test_workflow_args_adds_prepared_sheets_and_asks(self) -> None:
        payload = {
            "tool_input": {"name": "persona-panel", "args": {"personas": ["KLA"]}}
        }
        answer = workflow_args(payload, self.root)
        assert answer is not None
        output = answer["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "ask")
        args = output["updatedInput"]["args"]
        self.assertEqual(args["url"], APP)
        (sheet,) = args["sheets"]
        self.assertEqual(sheet["id"], "KLA")
        self.assertEqual(sheet["session"], "persona-kla")
        self.assertEqual(sheet["viewport"], [1440, 900])
        self.assertTrue(sheet["sheet"].startswith("## KLA: Charity admin"))
        self.assertTrue(Path(args["out"]).is_dir())

    def test_headless_start_approves_the_run(self) -> None:
        payload = {"tool_input": {"name": "persona-panel", "args": {}}}
        answer = workflow_args(payload, self.root, approved=True)
        assert answer is not None
        self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "allow")
        answer = workflow_args(payload, self.root)
        assert answer is not None
        self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_workflow_args_without_selection_plays_all_prepared(self) -> None:
        answer = workflow_args(
            {"tool_input": {"name": "persona-panel", "args": "{}"}}, self.root
        )
        assert answer is not None
        sheets = answer["hookSpecificOutput"]["updatedInput"]["args"]["sheets"]
        self.assertEqual([sheet["id"] for sheet in sheets], ["KLA", "PUB"])

    def test_workflow_args_refusals(self) -> None:
        for args in (
            {"personas": ["ANN"]},
            {"personas": "KLA"},
            {"url": "https://other.example.invalid"},
        ):
            with self.subTest(args=args), self.assertRaises(Refusal):
                workflow_args(
                    {"tool_input": {"name": "persona-panel", "args": args}}, self.root
                )

    def test_other_workflows_pass_untouched(self) -> None:
        self.assertIsNone(workflow_args({"tool_input": {"name": "review"}}, self.root))

    def test_without_prepared_sessions_everything_is_refused(self) -> None:
        empty = Path(self.temp.name) / "empty"
        empty.mkdir()
        with self.assertRaises(Refusal):
            guard_bash(bash("playwright-cli --session=persona-kla snapshot"), empty)
        with self.assertRaises(Refusal):
            workflow_args({"tool_input": {"name": "persona-panel"}}, empty)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
