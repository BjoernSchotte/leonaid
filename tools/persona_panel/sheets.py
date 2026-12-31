"""Persona panel play sheets: parse tools/persona_panel/personas.md.

A sheet is a `## <ID>: <role>` section with an ID of three capital letters
and the labelled fields Account, Device, Host, Scenario and Worries. A
malformed sheet is refused, never skipped, so a typo cannot silently drop a
persona from a run.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

SHEETS_PATH = Path(__file__).with_name("personas.md")
DEVICES = {"desktop": (1440, 900), "phone": (375, 812)}
HOSTS = ("app", "public")
REQUIRED = ("Account", "Device", "Host", "Scenario", "Worries")

HEADING = re.compile(r"^## (.+)$", re.M)
SHEET_HEADING = re.compile(r"^([A-Z]{3}): (\S.*)$")
FIELD = re.compile(r"^\*\*([A-Za-z]+):\*\*\s*(.*)$", re.M)
EMAIL = re.compile(r"^[a-z0-9.-]+@[a-z0-9.-]+\.[a-z]+$")
# Headings of the file's own explanation, not sheets.
PREAMBLE = {"Sheet format"}


class SheetError(ValueError):
    pass


@dataclass(frozen=True)
class Sheet:
    id: str
    role: str
    name: str
    account: str | None
    device: str
    host: str
    text: str

    @property
    def session(self) -> str:
        """The playwright-cli session this persona plays in."""
        return f"persona-{self.id.lower()}"

    @property
    def viewport(self) -> tuple[int, int]:
        return DEVICES[self.device]


def parse(text: str) -> list[Sheet]:
    headings = list(HEADING.finditer(text))
    sheets: list[Sheet] = []
    for index, heading in enumerate(headings):
        title = heading.group(1).strip()
        if title in PREAMBLE:
            continue
        match = SHEET_HEADING.match(title)
        if match is None:
            raise SheetError(
                f"heading {title!r} is no sheet: use '## <ID>: <role>' with "
                "three capital letters"
            )
        sheet_id, role = match.group(1), match.group(2).strip()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[heading.end() : end].strip()
        fields: dict[str, str] = {}
        for field in FIELD.finditer(body):
            if field.group(1) in fields:
                raise SheetError(f"{sheet_id}: field {field.group(1)} twice")
            fields[field.group(1)] = field.group(2).strip()
        missing = [name for name in REQUIRED if not fields.get(name)]
        if missing:
            raise SheetError(f"{sheet_id}: missing {', '.join(missing)}")
        account = fields["Account"].strip("`")
        if account == "none":
            account_or_none = None
        elif EMAIL.match(account):
            account_or_none = account
        else:
            raise SheetError(f"{sheet_id}: Account must be an email or 'none'")
        device = fields["Device"]
        if device not in DEVICES:
            raise SheetError(f"{sheet_id}: Device must be one of {sorted(DEVICES)}")
        host = fields["Host"]
        if host not in HOSTS:
            raise SheetError(f"{sheet_id}: Host must be one of {list(HOSTS)}")
        if host == "public" and account_or_none is not None:
            raise SheetError(f"{sheet_id}: a public-host persona has no account")
        if host == "app" and account_or_none is None:
            raise SheetError(f"{sheet_id}: an app-host persona needs an account")
        first = body.split("\n\n", 1)[0]
        name = " ".join(first.split()[:2]).rstrip(",")
        sheets.append(
            Sheet(
                id=sheet_id,
                role=role,
                name=name,
                account=account_or_none,
                device=device,
                host=host,
                text=f"## {sheet_id}: {role}\n\n{body}",
            )
        )
    ids = [sheet.id for sheet in sheets]
    duplicates = sorted({sheet_id for sheet_id in ids if ids.count(sheet_id) > 1})
    if duplicates:
        raise SheetError(f"duplicate sheet IDs: {', '.join(duplicates)}")
    if not sheets:
        raise SheetError("no sheets found")
    return sheets


def load(path: Path = SHEETS_PATH) -> list[Sheet]:
    return parse(path.read_text(encoding="utf-8"))


def select(sheets: list[Sheet], wanted: list[str]) -> list[Sheet]:
    """The sheets named in `wanted`, in file order; all when it is empty."""
    known = {sheet.id for sheet in sheets}
    unknown = [sheet_id for sheet_id in wanted if sheet_id not in known]
    if unknown:
        raise SheetError(
            f"unknown persona IDs {unknown}; the sheets have {sorted(known)}"
        )
    return [sheet for sheet in sheets if not wanted or sheet.id in wanted]
