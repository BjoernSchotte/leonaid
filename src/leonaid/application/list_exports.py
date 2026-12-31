"""CSV/XLSX export of the admin lists: orders, invoices and donations.

The browser filters, searches and sorts the lists; it sends the ids of the
rows it shows, in display order. The server loads the rows itself through
the list use cases (same permission as the list), keeps that order and
refuses an id that is not a row of the list. Columns carry German headers
and the status labels of the admin UI. Only the export is audited (list,
format, row count): no ids, no personal data.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from leonaid.application.commitments import CommitmentRecord, CommitmentService
from leonaid.application.donations import DonationRecord, DonationService
from leonaid.application.invoices import InvoiceRecord, InvoiceService
from leonaid.application.order_mails import delivery_window_label
from leonaid.domain.calendar import INSTALLATION_TIME_ZONE, local_day
from leonaid.domain.commitments import (
    Commitment,
    CommitmentSource,
    CommitmentStatus,
    Money,
)
from leonaid.domain.donations import DonationSource, DonationStatus
from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.identity import IdentityPrincipal
from leonaid.domain.invoice_settlements import SettlementStatus
from leonaid.domain.invoices import InvoiceStatus
from leonaid.domain.order_cancellation import OrderInvoiceState

MAX_EXPORT_ROWS = 5000
EXPORT_EVENT_TYPE = "action_list_exported"


class ExportList(StrEnum):
    ORDERS = "orders"
    INVOICES = "invoices"
    DONATIONS = "donations"


class ExportFormat(StrEnum):
    CSV = "csv"
    XLSX = "xlsx"


# A cell: text, whole number, money (Decimal, two places), day, or local
# time (naive, Europe/Berlin); None stays empty.
Cell = str | int | Decimal | date | datetime | None


@dataclass(frozen=True, slots=True)
class ExportTable:
    title: str
    headers: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]

    def __post_init__(self) -> None:
        if any(len(row) != len(self.headers) for row in self.rows):
            raise ValueError("export_row_width_mismatch")


@dataclass(frozen=True, slots=True)
class ListExportFile:
    filename: str
    media_type: str
    content: bytes
    rows: int


class TableRenderer(Protocol):
    def __call__(
        self, table: ExportTable, export_format: ExportFormat, *, stamp: datetime
    ) -> bytes: ...


class ListExportRepository(Protocol):
    async def action_slug(self, action_id: UUID) -> str | None: ...

    async def delivers(self, action_id: UUID) -> bool:
        """Whether delivery planning is on for the action."""
        ...

    async def order_numbers(
        self, action_id: UUID, commitment_ids: Sequence[UUID]
    ) -> Mapping[UUID, str]: ...

    async def record_export(
        self,
        *,
        action_id: UUID,
        actor_user_id: UUID,
        request_id: str,
        export_list: ExportList,
        export_format: ExportFormat,
        rows: int,
        occurred_at: datetime,
    ) -> None: ...


# ----- labels (the admin UI's wording) -----

ORDER_STATUS_LABELS: Mapping[CommitmentStatus, str] = {
    CommitmentStatus.DRAFT: "Entwurf",
    CommitmentStatus.REVIEW_READY: "Prüfbereit",
    CommitmentStatus.CONFIRMED: "Bestätigt",
    CommitmentStatus.INVOICED: "Rechnung gestellt",
    CommitmentStatus.CANCELLED: "Storniert",
}
# A review-ready order whose invoice cannot be released yet.
ORDER_INCOMPLETE_LABEL = "Angaben fehlen"
ORDER_SOURCE_LABELS: Mapping[CommitmentSource, str] = {
    CommitmentSource.ACQUISITION: "Akquise",
    CommitmentSource.ADMIN: "Verwaltung",
    CommitmentSource.PUBLIC_FORM: "Öffentliches Formular",
}
DONATION_STATUS_LABELS: Mapping[DonationStatus, str] = {
    DonationStatus.PLEDGED: "Offen",
    DonationStatus.PAID: "Bezahlt",
    DonationStatus.CANCELLED: "Storniert",
}
DONATION_SOURCE_LABELS: Mapping[DonationSource, str] = {
    DonationSource.PUBLIC_FORM: "Öffentliches Formular",
    DonationSource.ADMIN: "Verwaltung",
    DonationSource.ACQUISITION: "Akquise",
}


class InvoiceListStatus(StrEnum):
    OPEN = "open"
    PARTIAL = "partial"
    OVERDUE = "overdue"
    PAID = "paid"
    OVERPAID = "overpaid"
    CANCELLED = "cancelled"


INVOICE_STATUS_LABELS: Mapping[InvoiceListStatus, str] = {
    InvoiceListStatus.OPEN: "Offen",
    InvoiceListStatus.PARTIAL: "Teilweise bezahlt",
    InvoiceListStatus.OVERDUE: "Überfällig",
    InvoiceListStatus.PAID: "Bezahlt",
    InvoiceListStatus.OVERPAID: "Überzahlt",
    InvoiceListStatus.CANCELLED: "Storniert",
}


def invoice_list_status(record: InvoiceRecord, today: date) -> InvoiceListStatus:
    """The status the invoice list shows (invoice-model.ts invoiceListStatus).

    "Überfällig" is an invoice with a remainder past its due day, so an
    overdue partial payment counts as overdue.
    """

    balance = record.balance
    if balance.status is SettlementStatus.CANCELLED:
        return InvoiceListStatus.CANCELLED
    if balance.status is SettlementStatus.OVERPAID:
        return InvoiceListStatus.OVERPAID
    if balance.status is SettlementStatus.PAID or record.open_amount.amount_minor == 0:
        return InvoiceListStatus.PAID
    if record.invoice.due_on < today:
        return InvoiceListStatus.OVERDUE
    if balance.status is SettlementStatus.PARTIALLY_PAID:
        return InvoiceListStatus.PARTIAL
    return InvoiceListStatus.OPEN


def order_invoice_label(invoice: OrderInvoiceState) -> str:
    """The order's invoice in short: no due day is known here, so no
    "Überfällig"; the invoice list has the full status."""

    if invoice.status is InvoiceStatus.CANCELLED:
        return "Storniert"
    if invoice.status is InvoiceStatus.PAID:
        return "Bezahlt"
    if invoice.paid_minor > 0:
        return "Teilweise bezahlt"
    return "Offen"


# ----- cell helpers -----


def money(value: Money | int | None) -> Decimal | None:
    if value is None:
        return None
    minor = value.amount_minor if isinstance(value, Money) else value
    return (Decimal(minor) / 100).quantize(Decimal("0.01"))


def local_time(moment: datetime | None) -> datetime | None:
    """Berlin wall-clock time without zone: spreadsheets know no zones."""

    if moment is None:
        return None
    return moment.astimezone(INSTALLATION_TIME_ZONE).replace(tzinfo=None)


def _address(street: str, postal_code: str, city: str, country: str) -> str:
    place = f"{postal_code} {city}"
    if country != "DE":
        place += f" ({country})"
    return f"{street}, {place}"


# ----- tables -----

ORDER_HEADERS = (
    "Bestellnummer",
    "Status",
    "Herkunft",
    "Eingang",
    "Besteller",
    "E-Mail",
    "Rechnungsempfänger",
    "Lieferempfänger",
    "Straße",
    "PLZ",
    "Ort",
    "Lieferfenster",
    "Positionen",
    "Boxen",
    "Stück",
    "Betrag",
    "Spende",
    "Rechnungsnummer",
    "Rechnungsstatus",
    "Bezahlt",
    "Erfasst von",
    "Storniert am",
)

INVOICE_HEADERS = (
    "Rechnungsnummer",
    "Status",
    "Rechnungsdatum",
    "Leistungsdatum",
    "Fällig am",
    "Empfänger",
    "E-Mail",
    "Netto",
    "USt",
    "Brutto",
    "Bezahlt",
    "Offen",
    "Zahlungsreferenz",
    "Versendet",
    "Storniert am",
    "Bestellnummer",
)

DONATION_HEADERS = (
    "Spendennummer",
    "Status",
    "Herkunft",
    "Zugesagt am",
    "Spender",
    "E-Mail",
    "Anschrift",
    "Zugesagt",
    "Eingegangen",
    "Eingang am",
    "Zuwendungsbestätigung",
    "Storniert am",
    "Bestellnummer",
    "Erfasst von",
)


def order_status_label(commitment: Commitment, *, delivers: bool) -> str:
    """The status word of the order list, also for orders that lack data."""

    if commitment.status is CommitmentStatus.REVIEW_READY and (
        commitment.invoice_recipient is None
        or (
            delivers
            and (
                commitment.delivery_recipient is None
                or commitment.delivery_window_id is None
            )
        )
    ):
        return ORDER_INCOMPLETE_LABEL
    return ORDER_STATUS_LABELS[commitment.status]


def order_row(record: CommitmentRecord, *, delivers: bool) -> tuple[Cell, ...]:
    commitment = record.commitment
    billing = commitment.invoice_recipient
    delivery = commitment.delivery_recipient
    # The delivery address where there is one, else the billing address.
    address = delivery or billing
    invoice = record.invoice
    return (
        commitment.public_reference,
        order_status_label(commitment, delivers=delivers),
        ORDER_SOURCE_LABELS[commitment.source],
        local_time(record.created_at),
        commitment.buyer.display_name,
        commitment.buyer.email or (billing.email if billing else None),
        billing.recipient_name if billing else None,
        delivery.recipient_name if delivery else None,
        address.street_line_1 if address else None,
        address.postal_code if address else None,
        address.city if address else None,
        (
            delivery_window_label(commitment.delivery_window_snapshot)
            if commitment.delivery_window_snapshot
            else None
        ),
        "; ".join(
            f"{line.quantity} × {line.description_snapshot}"
            for line in commitment.lines
        ),
        commitment.total_boxes,
        commitment.total_pieces,
        money(commitment.total),
        money(record.donation.pledged_minor) if record.donation else None,
        invoice.number if invoice else None,
        order_invoice_label(invoice) if invoice else None,
        money(invoice.paid_minor) if invoice else None,
        record.captured_by_display_name,
        local_time(record.cancellation.requested_at) if record.cancellation else None,
    )


def invoice_row(
    record: InvoiceRecord, *, order_numbers: Mapping[UUID, str], today: date
) -> tuple[Cell, ...]:
    invoice = record.invoice
    sent = [delivery.sent_at for delivery in record.deliveries if delivery.sent_at]
    return (
        invoice.number,
        INVOICE_STATUS_LABELS[invoice_list_status(record, today)],
        invoice.issued_on,
        invoice.service_on,
        invoice.due_on,
        invoice.recipient.recipient_name,
        invoice.recipient.email,
        money(invoice.net),
        money(invoice.tax),
        money(invoice.gross),
        money(record.balance.paid),
        money(record.open_amount),
        invoice.payment_reference,
        local_time(max(sent)) if sent else None,
        local_time(record.cancellation.requested_at) if record.cancellation else None,
        order_numbers.get(invoice.commitment_id),
    )


def donation_row(
    record: DonationRecord, *, order_numbers: Mapping[UUID, str]
) -> tuple[Cell, ...]:
    donation = record.donation
    donor = donation.donor
    payment = donation.payment
    receipt = record.valid_receipt
    return (
        donation.number,
        DONATION_STATUS_LABELS[donation.status],
        DONATION_SOURCE_LABELS[donation.source],
        local_time(donation.pledged_at),
        donor.name,
        donor.email,
        _address(
            donor.street_line_1, donor.postal_code, donor.city, donor.country_code
        ),
        money(donation.pledged),
        money(payment.amount) if payment else None,
        payment.received_on if payment else None,
        receipt.receipt.number if receipt else None,
        (
            local_time(donation.cancellation.cancelled_at)
            if donation.cancellation
            else None
        ),
        order_numbers.get(donation.commitment_id) if donation.commitment_id else None,
        donation.created_by_display_name,
    )


def orders_table(records: Sequence[CommitmentRecord], *, delivers: bool) -> ExportTable:
    return ExportTable(
        "Bestellungen",
        ORDER_HEADERS,
        tuple(order_row(item, delivers=delivers) for item in records),
    )


def invoices_table(
    records: Sequence[InvoiceRecord],
    *,
    order_numbers: Mapping[UUID, str],
    today: date,
) -> ExportTable:
    return ExportTable(
        "Rechnungen",
        INVOICE_HEADERS,
        tuple(
            invoice_row(item, order_numbers=order_numbers, today=today)
            for item in records
        ),
    )


def donations_table(
    records: Sequence[DonationRecord], *, order_numbers: Mapping[UUID, str]
) -> ExportTable:
    return ExportTable(
        "Spenden",
        DONATION_HEADERS,
        tuple(donation_row(item, order_numbers=order_numbers) for item in records),
    )


FILE_PREFIXES: Mapping[ExportList, str] = {
    ExportList.ORDERS: "bestellungen",
    ExportList.INVOICES: "rechnungen",
    ExportList.DONATIONS: "spenden",
}
MEDIA_TYPES: Mapping[ExportFormat, str] = {
    ExportFormat.CSV: "text/csv; charset=utf-8",
    ExportFormat.XLSX: (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    ),
}


def export_filename(
    export_list: ExportList,
    export_format: ExportFormat,
    *,
    action_label: str,
    day: date,
) -> str:
    return (
        f"{FILE_PREFIXES[export_list]}-{action_label}-{day.isoformat()}"
        f".{export_format.value}"
    )


def _pick[T](ids: Sequence[UUID], by_id: Mapping[UUID, T]) -> list[T]:
    """The rows in the requested order; refuses ids the list does not hold."""

    if any(item not in by_id for item in ids):
        raise DomainInvariantError(
            "export_rows_unknown",
            "Mindestens eine Zeile gehört nicht zu dieser Liste. "
            "Nach dem Neuladen der Liste erneut exportieren.",
        )
    return [by_id[item] for item in ids]


def validate_ids(ids: Sequence[UUID]) -> None:
    if not ids:
        raise DomainInvariantError(
            "export_rows_empty", "Der Export braucht mindestens eine Zeile."
        )
    if len(ids) > MAX_EXPORT_ROWS:
        raise DomainInvariantError(
            "export_rows_too_many",
            f"Ein Export umfasst höchstens {MAX_EXPORT_ROWS} Zeilen.",
        )
    if len(set(ids)) != len(ids):
        raise DomainInvariantError(
            "export_rows_duplicate", "Jede Zeile darf nur einmal im Export stehen."
        )


class ListExportService:
    def __init__(
        self,
        repository: ListExportRepository,
        *,
        commitments: CommitmentService,
        invoices: InvoiceService,
        donations: DonationService,
        renderer: TableRenderer,
    ) -> None:
        self._repository = repository
        self._commitments = commitments
        self._invoices = invoices
        self._donations = donations
        self._renderer = renderer

    async def export(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        *,
        export_list: ExportList,
        export_format: ExportFormat,
        ids: Sequence[UUID],
        request_id: str,
        occurred_at: datetime | None = None,
    ) -> ListExportFile:
        moment = occurred_at or datetime.now(timezone.utc)
        today = local_day(moment)
        # The list use case checks the permission before anything is read.
        table = await self._table(actor, action_id, export_list, ids, today)
        content = self._renderer(table, export_format, stamp=moment)
        slug = await self._repository.action_slug(action_id)
        await self._repository.record_export(
            action_id=action_id,
            actor_user_id=actor.account.id,
            request_id=request_id,
            export_list=export_list,
            export_format=export_format,
            rows=len(table.rows),
            occurred_at=moment,
        )
        return ListExportFile(
            filename=export_filename(
                export_list,
                export_format,
                action_label=slug or str(action_id),
                day=today,
            ),
            media_type=MEDIA_TYPES[export_format],
            content=content,
            rows=len(table.rows),
        )

    async def _table(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        export_list: ExportList,
        ids: Sequence[UUID],
        today: date,
    ) -> ExportTable:
        if export_list is ExportList.ORDERS:
            orders = await self._commitments.list_for_action(actor, action_id)
            validate_ids(ids)
            return orders_table(
                _pick(ids, {item.commitment.id: item for item in orders.records}),
                delivers=await self._repository.delivers(action_id),
            )
        if export_list is ExportList.INVOICES:
            invoices = await self._invoices.list_for_action(actor, action_id)
            validate_ids(ids)
            picked = _pick(ids, {item.invoice.id: item for item in invoices.records})
            numbers = await self._repository.order_numbers(
                action_id, [item.invoice.commitment_id for item in picked]
            )
            return invoices_table(picked, order_numbers=numbers, today=today)
        donations = await self._donations.list_for_action(actor, action_id)
        validate_ids(ids)
        chosen = _pick(ids, {item.donation.id: item for item in donations.records})
        numbers = await self._repository.order_numbers(
            action_id,
            [
                item.donation.commitment_id
                for item in chosen
                if item.donation.commitment_id is not None
            ],
        )
        return donations_table(chosen, order_numbers=numbers)
