"""CSV and XLSX bytes of an admin list export (German spreadsheet locale)."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from leonaid.adapters.tabular import (
    CellTextUnrepresentable,
    csv_value,
    deterministic_xlsx,
    excel_text,
    formula_like,
)
from leonaid.application.list_exports import Cell, ExportFormat, ExportTable
from leonaid.domain.errors import DomainInvariantError

MONEY_FORMAT = '#,##0.00 "€"'
DATE_FORMAT = "DD.MM.YYYY"
DATETIME_FORMAT = "DD.MM.YYYY HH:MM"
MIN_WIDTH = 10
MAX_WIDTH = 50


def german_amount(value: Decimal) -> str:
    """1234.5 -> "1.234,50": the number German Excel reads from a CSV."""

    text = f"{value:,.2f}"
    return text.replace(",", "\0").replace(".", ",").replace("\0", ".")


def csv_cell(value: Cell) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return german_amount(value)
    # datetime first: every datetime is also a date.
    if isinstance(value, datetime):
        return f"{value:%d.%m.%Y %H:%M}"
    if isinstance(value, date):
        return f"{value:%d.%m.%Y}"
    if isinstance(value, int):
        return str(value)
    return str(csv_value(value))


def render_csv(table: ExportTable) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow([csv_cell(header) for header in table.headers])
    for row in table.rows:
        writer.writerow([csv_cell(value) for value in row])
    # The BOM lets Excel read the file as UTF-8.
    return output.getvalue().encode("utf-8-sig")


def _shown_length(value: Cell) -> int:
    if value is None:
        return 0
    if isinstance(value, Decimal):
        return len(german_amount(value)) + 2
    if isinstance(value, datetime):
        return 16
    if isinstance(value, date):
        return 10
    return max((len(part) for part in str(value).split("\n")), default=0)


def render_xlsx(table: ExportTable, *, stamp: datetime) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = table.title
    workbook.properties.creator = "LeonAid"
    workbook.properties.title = table.title
    moment = stamp.astimezone(timezone.utc).replace(microsecond=0)
    workbook.properties.created = moment.replace(tzinfo=None)
    for column, header in enumerate(table.headers, 1):
        cell = sheet.cell(1, column, excel_text(header))
        cell.data_type = "s"
        cell.font = Font(bold=True)
    for index, row in enumerate(table.rows, 2):
        for column, value in enumerate(row, 1):
            if value is None:
                continue
            if isinstance(value, str):
                cell = sheet.cell(index, column, excel_text(value))
                # Literal text: never a formula or a hyperlink.
                cell.data_type = "s"
                cell.quotePrefix = formula_like(value)
                if "\n" in value:
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
                continue
            cell = sheet.cell(index, column, value)
            if isinstance(value, Decimal):
                cell.number_format = MONEY_FORMAT
            elif isinstance(value, datetime):
                cell.number_format = DATETIME_FORMAT
            elif isinstance(value, date):
                cell.number_format = DATE_FORMAT
            else:
                cell.number_format = "0"
    for column, header in enumerate(table.headers, 1):
        longest = max(
            [len(header) + 3, *(_shown_length(row[column - 1]) for row in table.rows)]
        )
        sheet.column_dimensions[get_column_letter(column)].width = min(
            MAX_WIDTH, max(MIN_WIDTH, longest + 2)
        )
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = (
        f"A1:{get_column_letter(len(table.headers))}{len(table.rows) + 1}"
    )
    return deterministic_xlsx(workbook, moment.strftime("%Y-%m-%dT%H:%M:%SZ"))


def render_table(
    table: ExportTable, export_format: ExportFormat, *, stamp: datetime
) -> bytes:
    if export_format is ExportFormat.CSV:
        return render_csv(table)
    try:
        return render_xlsx(table, stamp=stamp)
    except CellTextUnrepresentable as error:
        raise DomainInvariantError(
            "export_cell_unrepresentable",
            "Ein Text ist zu lang oder enthält Steuerzeichen, die Excel nicht "
            "speichern kann. Der Export als CSV ist möglich.",
        ) from error
