"""Admin list exports: row mapping, list status and CSV/XLSX rendering."""

from __future__ import annotations

import csv
import io
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from openpyxl import load_workbook

from leonaid.adapters.list_exports import german_amount, render_table
from leonaid.application.commitments import CommitmentRecord, OrderDonationState
from leonaid.application.donations import DonationRecord
from leonaid.application.invoices import InvoiceRecord
from leonaid.application.list_exports import (
    DONATION_HEADERS,
    INVOICE_HEADERS,
    ORDER_HEADERS,
    ExportFormat,
    ExportList,
    ExportTable,
    InvoiceListStatus,
    donations_table,
    export_filename,
    invoice_list_status,
    invoices_table,
    orders_table,
    validate_ids,
)
from leonaid.domain.commitments import (
    CommitmentStatus,
    DeliveryRecipientSnapshot,
    Money,
)
from leonaid.domain.documents import (
    GeneratedDocument,
    GeneratedDocumentStatus,
    GeneratedDocumentType,
)
from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.invoice_settlements import InvoiceCancellation, PaymentRecord
from leonaid.domain.invoices import Invoice, InvoiceStatus
from leonaid.domain.order_cancellation import OrderInvoiceState
from tests.unit.invoice_builders import (
    ACTION_ID,
    ADMIN_ID,
    COMMITMENT_ID,
    INVOICE_ID,
    ISSUED_AT,
    commitment,
    profile,
)
from tests.unit.test_donations import PLEDGED_AT, USER_ID, paid, pledged

STAMP = datetime(2026, 11, 2, 9, 30, tzinfo=timezone.utc)
# The invoice of the builders: issued 12.10.2026, due 14 days later.
DUE_ON = date(2026, 10, 26)


def issued_invoice() -> Invoice:
    return Invoice.issue(
        id=INVOICE_ID,
        number="KT26-0004",
        commitment=commitment(),
        profile=profile(),
        approved_by_user_id=ADMIN_ID,
        issued_at=ISSUED_AT,
        service_on=date(2026, 10, 10),
    )


def payment(amount_minor: int) -> PaymentRecord:
    return PaymentRecord(
        id=UUID("91000000-0000-4000-8000-000000000001"),
        action_id=ACTION_ID,
        invoice_id=INVOICE_ID,
        amount=Money(amount_minor, "EUR"),
        received_on=date(2026, 10, 20),
        reference="KT26-0004",
        recorded_by_user_id=ADMIN_ID,
        recorded_at=ISSUED_AT + timedelta(days=8),
    )


def invoice_record(paid_minor: int = 0, *, cancelled: bool = False) -> InvoiceRecord:
    invoice = issued_invoice()
    payments = (payment(paid_minor),) if paid_minor else ()
    gross = invoice.gross.amount_minor
    return InvoiceRecord(
        invoice=invoice,
        buyer_display_name="Bäckerei Sonnenseite KG",
        open_amount=Money(0 if cancelled else max(gross - paid_minor, 0), "EUR"),
        payments=payments,
        cancellation=(
            InvoiceCancellation(
                id=UUID("92000000-0000-4000-8000-000000000001"),
                action_id=ACTION_ID,
                invoice_id=INVOICE_ID,
                original_status=InvoiceStatus.ISSUED,
                reason="Bestellung doppelt erfasst",
                requested_by_user_id=ADMIN_ID,
                requested_at=datetime(2026, 10, 30, 23, 15, tzinfo=timezone.utc),
            )
            if cancelled
            else None
        ),
    )


# ---------- invoice list status (invoice-model.ts invoiceListStatus) ----------


@pytest.mark.parametrize(
    ("paid_minor", "cancelled", "today", "expected"),
    [
        (0, False, DUE_ON, InvoiceListStatus.OPEN),
        (0, False, DUE_ON + timedelta(days=1), InvoiceListStatus.OVERDUE),
        (4_000, False, DUE_ON, InvoiceListStatus.PARTIAL),
        # An overdue partial payment shows as overdue.
        (4_000, False, DUE_ON + timedelta(days=1), InvoiceListStatus.OVERDUE),
        (10_800, False, DUE_ON + timedelta(days=30), InvoiceListStatus.PAID),
        (12_000, False, DUE_ON, InvoiceListStatus.OVERPAID),
        (0, True, DUE_ON + timedelta(days=30), InvoiceListStatus.CANCELLED),
    ],
)
def test_invoice_list_status_matches_the_list(
    paid_minor: int, cancelled: bool, today: date, expected: InvoiceListStatus
) -> None:
    record = invoice_record(paid_minor, cancelled=cancelled)
    assert invoice_list_status(record, today) is expected


def test_invoice_row_names_amounts_days_and_the_order() -> None:
    table = invoices_table(
        [invoice_record(4_000)],
        order_numbers={COMMITMENT_ID: "B-7K3M"},
        today=DUE_ON + timedelta(days=1),
    )
    assert table.headers == INVOICE_HEADERS
    row = dict(zip(table.headers, table.rows[0], strict=True))
    assert row["Rechnungsnummer"] == "KT26-0004"
    assert row["Status"] == "Überfällig"
    assert row["Rechnungsdatum"] == date(2026, 10, 12)
    assert row["Leistungsdatum"] == date(2026, 10, 10)
    assert row["Fällig am"] == DUE_ON
    assert row["Empfänger"] == "Bäckerei Sonnenseite KG"
    assert row["E-Mail"] == "rechnung@sonnenseite.invalid"
    assert row["Brutto"] == Decimal("108.00")
    assert row["Netto"] == Decimal("108.00") and row["USt"] == Decimal("0.00")
    assert row["Bezahlt"] == Decimal("40.00")
    assert row["Offen"] == Decimal("68.00")
    assert row["Versendet"] is None and row["Storniert am"] is None
    assert row["Bestellnummer"] == "B-7K3M"


def test_cancelled_invoice_shows_the_berlin_time_of_the_cancellation() -> None:
    (row,) = invoices_table(
        [invoice_record(cancelled=True)], order_numbers={}, today=DUE_ON
    ).rows
    values = dict(zip(INVOICE_HEADERS, row, strict=True))
    assert values["Status"] == "Storniert"
    # 23:15 UTC on 30 October is 00:15 on 31 October in Berlin (CET).
    assert values["Storniert am"] == datetime(2026, 10, 31, 0, 15)
    assert values["Bestellnummer"] is None


# ---------- orders ----------


def test_order_row_uses_ui_labels_lines_and_the_delivery_address() -> None:
    order = replace(
        commitment(status=CommitmentStatus.INVOICED),
        delivery_recipient=DeliveryRecipientSnapshot(
            recipient_name="Filiale Mitte",
            street_line_1="Marktgasse 4",
            postal_code="10243",
            city="Beispielstadt",
        ),
        delivery_window_id=UUID("71000000-0000-4000-8000-000000000001"),
        delivery_window_snapshot={
            "windowId": "71000000-0000-4000-8000-000000000001",
            "startsAt": "2027-02-13T09:00:00+01:00",
            "endsAt": "2027-02-13T11:00:00+01:00",
            "timezone": "Europe/Berlin",
        },
    )
    record = CommitmentRecord(
        commitment=order,
        created_at=datetime(2026, 10, 1, 8, 5, tzinfo=timezone.utc),
        captured_by_display_name="Anna Akquise",
        invoice=OrderInvoiceState(
            INVOICE_ID, "KT26-0004", InvoiceStatus.SENT, True, paid_minor=4_000
        ),
        donation=OrderDonationState(pledged_minor=1_500),
    )
    table = orders_table([record], delivers=False)
    assert table.headers == ORDER_HEADERS
    row = dict(zip(table.headers, table.rows[0], strict=True))
    assert row["Bestellnummer"] == order.public_reference
    assert row["Status"] == "Rechnung gestellt"
    assert row["Herkunft"] == "Akquise"
    assert row["Eingang"] == datetime(2026, 10, 1, 10, 5)
    assert row["Besteller"] == "Bäckerei Sonnenseite KG"
    assert row["E-Mail"] == "einkauf@sonnenseite.invalid"
    assert row["Rechnungsempfänger"] == "Bäckerei Sonnenseite KG"
    assert row["Lieferempfänger"] == "Filiale Mitte"
    assert (row["Straße"], row["PLZ"], row["Ort"]) == (
        "Marktgasse 4",
        "10243",
        "Beispielstadt",
    )
    assert row["Lieferfenster"] == "Samstag, 13.02.2027, 09:00–11:00 Uhr"
    assert row["Positionen"] == "3 × Krapfenbox"
    assert (row["Boxen"], row["Stück"]) == (3, 72)
    assert row["Betrag"] == Decimal("108.00")
    assert row["Spende"] == Decimal("15.00")
    assert row["Rechnungsnummer"] == "KT26-0004"
    assert row["Rechnungsstatus"] == "Teilweise bezahlt"
    assert row["Bezahlt"] == Decimal("40.00")
    assert row["Erfasst von"] == "Anna Akquise"
    assert row["Storniert am"] is None


def test_order_without_delivery_address_falls_back_to_the_billing_address() -> None:
    record = CommitmentRecord(commitment(), STAMP, None)
    row = dict(
        zip(ORDER_HEADERS, orders_table([record], delivers=False).rows[0], strict=True)
    )
    assert row["Status"] == "Prüfbereit"
    assert row["Lieferempfänger"] is None
    assert row["Straße"] == "Sonnenstraße 2"
    assert row["Lieferfenster"] is None
    assert row["Rechnungsnummer"] is None and row["Rechnungsstatus"] is None

    # With delivery planning on, the same order cannot be released yet.
    delivering = orders_table([record], delivers=True).rows[0]
    assert delivering[ORDER_HEADERS.index("Status")] == "Angaben fehlen"


# ---------- donations ----------


def pledge_document(donation_id: UUID) -> GeneratedDocument:
    return GeneratedDocument(
        id=UUID("d5000000-0000-4000-8000-000000000001"),
        action_id=ACTION_ID,
        commitment_id=None,
        invoice_id=None,
        twenty_company_id=None,
        twenty_person_id=None,
        document_type=GeneratedDocumentType.DONATION_PLEDGE_PDF,
        media_type="application/pdf",
        filename=None,
        storage_bucket=None,
        object_key=None,
        storage_version_id=None,
        size_bytes=None,
        sha256=None,
        render_version=None,
        version=1,
        status=GeneratedDocumentStatus.PENDING,
        created_at=PLEDGED_AT,
        donation_id=donation_id,
    )


def test_donation_rows_name_donor_amounts_and_the_order() -> None:
    received = replace(paid(4_000), commitment_id=COMMITMENT_ID)
    cancelled = pledged(
        id=UUID("d0000000-0000-4000-8000-000000000002"), number="SP26-0002"
    ).cancel(
        reason="Zusage zurückgezogen",
        cancelled_by_user_id=USER_ID,
        cancelled_at=PLEDGED_AT + timedelta(days=1),
    )
    table = donations_table(
        [
            DonationRecord(received, pledge_document(received.id)),
            DonationRecord(cancelled, pledge_document(cancelled.id)),
        ],
        order_numbers={COMMITMENT_ID: "B-7K3M"},
    )
    assert table.headers == DONATION_HEADERS
    first = dict(zip(table.headers, table.rows[0], strict=True))
    assert first["Spendennummer"] == "SP26-0001"
    assert first["Status"] == "Bezahlt"
    assert first["Herkunft"] == "Verwaltung"
    assert first["Zugesagt am"] == datetime(2026, 11, 10, 9, 0)
    assert first["Spender"] == "Bäckerei Sonnenschein GmbH"
    assert first["E-Mail"] == "kontakt@sonnenschein.example"
    assert first["Anschrift"] == "Hauptstraße 5, 12345 Musterstadt"
    assert first["Zugesagt"] == Decimal("50.00")
    assert first["Eingegangen"] == Decimal("40.00")
    assert first["Eingang am"] == date(2026, 11, 12)
    assert first["Zuwendungsbestätigung"] is None
    assert first["Bestellnummer"] == "B-7K3M"
    second = dict(zip(table.headers, table.rows[1], strict=True))
    assert second["Status"] == "Storniert"
    assert second["Storniert am"] == datetime(2026, 11, 11, 9, 0)
    assert second["Eingegangen"] is None and second["Bestellnummer"] is None


# ---------- ids and file names ----------


@pytest.mark.parametrize(
    ("ids", "code"),
    [
        ([], "export_rows_empty"),
        ([INVOICE_ID, INVOICE_ID], "export_rows_duplicate"),
        (
            [UUID(int=index) for index in range(5001)],
            "export_rows_too_many",
        ),
    ],
)
def test_ids_are_checked(ids: list[UUID], code: str) -> None:
    with pytest.raises(DomainInvariantError) as error:
        validate_ids(ids)
    assert error.value.code == code


def test_file_name_names_list_action_and_day() -> None:
    assert (
        export_filename(
            ExportList.INVOICES,
            ExportFormat.XLSX,
            action_label="krapfentaxi-2026",
            day=date(2026, 11, 2),
        )
        == "rechnungen-krapfentaxi-2026-2026-11-02.xlsx"
    )


def test_rows_must_match_the_headers() -> None:
    with pytest.raises(ValueError, match="export_row_width_mismatch"):
        ExportTable("Spenden", ("A", "B"), (("x",),))


# ---------- rendering ----------

SAMPLE = ExportTable(
    "Rechnungen",
    ("Nummer", "Empfänger", "Betrag", "Fällig am", "Versendet", "Boxen"),
    (
        (
            "KT26-0001",
            '=HYPERLINK("https://example.invalid")',
            Decimal("1234.50"),
            date(2026, 10, 26),
            datetime(2026, 10, 12, 14, 5),
            3,
        ),
        ("KT26-0002", "Müller; Söhne", Decimal("-0.50"), None, None, None),
        ("KT26-0003", "'quoted", Decimal("1000000.00"), None, None, 0),
    ),
)


def test_german_amounts() -> None:
    assert german_amount(Decimal("1234.50")) == "1.234,50"
    assert german_amount(Decimal("-0.50")) == "-0,50"
    assert german_amount(Decimal("1000000.00")) == "1.000.000,00"


def test_csv_is_semicolon_separated_utf8_with_bom_and_crlf() -> None:
    content = render_table(SAMPLE, ExportFormat.CSV, stamp=STAMP)
    assert content.startswith(b"\xef\xbb\xbf")
    text = content.decode("utf-8-sig")
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=";"))
    assert rows[0] == [
        "Nummer",
        "Empfänger",
        "Betrag",
        "Fällig am",
        "Versendet",
        "Boxen",
    ]
    assert rows[1] == [
        "KT26-0001",
        '\'=HYPERLINK("https://example.invalid")',
        "1.234,50",
        "26.10.2026",
        "12.10.2026 14:05",
        "3",
    ]
    # The separator inside a value is quoted; empty cells stay empty.
    assert rows[2] == ["KT26-0002", "Müller; Söhne", "-0,50", "", "", ""]
    assert rows[3][1] == "''quoted"
    assert '"Müller; Söhne"' in text


def test_xlsx_has_typed_cells_formats_and_a_frozen_filtered_header() -> None:
    content = render_table(SAMPLE, ExportFormat.XLSX, stamp=STAMP)
    sheet = load_workbook(io.BytesIO(content)).active
    assert sheet.title == "Rechnungen"
    assert [cell.value for cell in sheet[1]] == list(SAMPLE.headers)
    assert all(cell.font.bold for cell in sheet[1])
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:F4"
    formula = sheet["B2"]
    assert formula.data_type == "s" and formula.quotePrefix
    assert formula.value == '=HYPERLINK("https://example.invalid")'
    assert sheet["B3"].quotePrefix is False
    amount = sheet["C2"]
    assert amount.data_type == "n" and float(amount.value) == 1234.5
    assert amount.number_format == '#,##0.00 "€"'
    due = sheet["D2"]
    assert due.value == datetime(2026, 10, 26) and due.number_format == "DD.MM.YYYY"
    sent = sheet["E2"]
    assert sent.value == datetime(2026, 10, 12, 14, 5)
    assert sent.number_format == "DD.MM.YYYY HH:MM"
    assert sheet["F2"].value == 3 and sheet["F2"].data_type == "n"
    assert sheet["D3"].value is None
    assert 10 <= sheet.column_dimensions["B"].width <= 50


def test_xlsx_bytes_are_deterministic() -> None:
    first = render_table(SAMPLE, ExportFormat.XLSX, stamp=STAMP)
    assert first == render_table(SAMPLE, ExportFormat.XLSX, stamp=STAMP)


def test_xlsx_refuses_text_no_cell_can_hold() -> None:
    table = ExportTable("Spenden", ("Spender",), (("Name\x00",),))
    with pytest.raises(DomainInvariantError) as error:
        render_table(table, ExportFormat.XLSX, stamp=STAMP)
    assert error.value.code == "export_cell_unrepresentable"
    # CSV carries any text.
    assert render_table(table, ExportFormat.CSV, stamp=STAMP)
