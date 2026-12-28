"""Formula-safe cell values and deterministic XLSX bytes for every export.

Shared by the survey exports and the admin list exports. Spreadsheet
programs run text that starts like a formula; every text cell is either
quoted (CSV) or marked as literal text (XLSX). XLSX bytes are normalised so
the same content always yields the same file.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from typing import Any
from xml.etree import ElementTree

XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# XML 1.0 cannot carry these code points; openpyxl would fail or drop them.
INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")
# Excel's limit of characters in one cell.
MAX_CELL_TEXT = 32767

_CORE_NAMESPACES = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}


class CellTextUnrepresentable(ValueError):
    """Text that no XLSX cell can hold unchanged; carries no cell content."""

    def __init__(self) -> None:
        super().__init__("cell_text_unrepresentable")


def formula_like(value: str) -> bool:
    """Whether a spreadsheet could read the text as a formula."""

    rest = value
    while rest and (rest[0].isspace() or unicodedata.category(rest[0]).startswith("C")):
        rest = rest[1:]
    return bool(rest and rest[0] in "=+-@") or value.startswith(("\t", "\r", "\n"))


def csv_value(value: Any) -> Any:
    """A CSV field that opens as the literal text in a spreadsheet."""

    if isinstance(value, str) and (formula_like(value) or value.startswith("'")):
        return "'" + value
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def excel_text(value: str) -> str:
    """The text unchanged, or an error when no XLSX cell can hold it."""

    # openpyxl otherwise silently truncates long strings to Excel's limit.
    if len(value) > MAX_CELL_TEXT or INVALID_XML.search(value):
        raise CellTextUnrepresentable()
    return value


def deterministic_xlsx(workbook: Any, timestamp: str) -> bytes:
    """Save the workbook with fixed ZIP times and document properties.

    ``timestamp`` (ISO 8601) replaces openpyxl's save-time ``modified`` and
    the ``created`` property, so equal content yields equal bytes.
    """

    raw = io.BytesIO()
    workbook.save(raw)
    result = io.BytesIO()
    with (
        zipfile.ZipFile(raw) as source,
        zipfile.ZipFile(
            result, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
        ) as target,
    ):
        for name in sorted(source.namelist()):
            content = source.read(name)
            if name == "docProps/core.xml":
                for prefix, namespace in _CORE_NAMESPACES.items():
                    ElementTree.register_namespace(prefix, namespace)
                root = ElementTree.fromstring(content)
                for element in root:
                    if element.tag.endswith(("}created", "}modified")):
                        element.text = timestamp
                content = ElementTree.tostring(root, encoding="utf-8")
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(entry, content)
    return result.getvalue()
