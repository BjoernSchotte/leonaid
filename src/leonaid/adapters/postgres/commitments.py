"""Transactional PostgreSQL repository for server-priced commitments."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from leonaid.adapters.postgres.activity_events import (
    order_event_payload,
    record_member_event,
)
from leonaid.application.activity_feed import ActivityEventType
from leonaid.adapters.postgres.retry import (
    is_retryable,
    RETRY_CANDIDATES,
    SERIALIZABLE_ATTEMPTS,
    serialization_pause,
)
from leonaid.adapters.postgres.invoice_payment_state import ACTIVE_PAID_MINOR_SQL
from leonaid.adapters.postgres.order_numbers import (
    free_order_number,
    order_number_taken,
)
from leonaid.adapters.postgres.donations import (
    donation_offered,
    pledge_order_donation,
)
from leonaid.adapters.postgres.order_mail_jobs import queue_confirmation
from leonaid.adapters.postgres.delivery import (
    guard_window_booking,
    read_configuration,
    lock_configuration,
    lock_order_windows,
    decode_window_snapshot,
    decode_contact_snapshot,
    write_order_delivery,
)

from leonaid.application.commitments import (
    CommitmentCaptureContext,
    CommitmentCompletion,
    CommitmentDraft,
    CommitmentRecord,
    CommitmentRepository,
    OrderDonationState,
)
from leonaid.application.errors import Conflict, PermissionDenied, ResourceNotFound
from leonaid.domain.donations import DonationSource, DonationStatus
from leonaid.domain.errors import DomainInvariantError
from leonaid.application.order_mails import OrderMailLinks, mail_due
from leonaid.domain.action_templates import OfferingStatus, OfferingUnit
from leonaid.domain.captures import bounded_captured_at
from leonaid.domain.commitments import (
    BuyerSnapshot,
    Commitment,
    CommitmentLine,
    CommitmentSource,
    CommitmentStatus,
    DeliveryRecipientSnapshot,
    InvoiceRecipientSnapshot,
    Money,
    Offering,
)
from leonaid.domain.invoices import InvoiceStatus
from leonaid.domain.order_cancellation import OrderCancellation, OrderInvoiceState

COMMAND_TYPE = "create_commitment_v1"
COMPLETE_COMMAND_TYPE = "complete_commitment_v1"


def _json_object(value: object, *, label: str) -> dict[str, object]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise RuntimeError(f"{label} besitzt kein gültiges JSON-Objekt.")
    return {str(key): item for key, item in value.items()}


def _donation_recipient_required() -> DomainInvariantError:
    return DomainInvariantError(
        "commitment_donation_recipient_required",
        "Eine Bestellung mit Spende benötigt einen vollständigen "
        "Rechnungsempfänger: Er ist der Spender.",
    )


class AsyncpgCommitmentRepository(CommitmentRepository):
    def __init__(self, pool: asyncpg.Pool[Any]) -> None:
        self._pool = pool

    async def get_internal(
        self,
        *,
        action_id: UUID,
        commitment_id: UUID,
        actor_user_id: UUID,
        as_manager: bool,
    ) -> Commitment:
        async with self._pool.acquire() as connection:
            async with connection.transaction(isolation="repeatable_read"):
                await self._authorize_order(
                    connection,
                    action_id=action_id,
                    commitment_id=commitment_id,
                    actor_user_id=actor_user_id,
                    as_manager=as_manager,
                    for_update=False,
                )
                return await self._get(connection, commitment_id, replayed=False)

    async def complete_draft(
        self,
        *,
        action_id: UUID,
        commitment_id: UUID,
        actor_user_id: UUID,
        as_manager: bool,
        completion: CommitmentCompletion,
        idempotency_key: str,
        request_hash: str,
        request_id: str,
        occurred_at: datetime,
        mail_links: OrderMailLinks | None = None,
    ) -> Commitment:
        async with self._pool.acquire() as connection:
            for attempt in range(SERIALIZABLE_ATTEMPTS):
                try:
                    async with connection.transaction(isolation="serializable"):
                        return await self._complete_once(
                            connection,
                            action_id=action_id,
                            commitment_id=commitment_id,
                            actor_user_id=actor_user_id,
                            as_manager=as_manager,
                            completion=completion,
                            idempotency_key=idempotency_key,
                            request_hash=request_hash,
                            request_id=request_id,
                            occurred_at=occurred_at,
                            mail_links=mail_links,
                        )
                except RETRY_CANDIDATES as error:
                    if not is_retryable(error):
                        raise
                    if attempt == SERIALIZABLE_ATTEMPTS - 1:
                        raise Conflict(
                            "commitment_concurrent_retry",
                            "Die Bestellung wurde gleichzeitig verarbeitet. Bitte denselben Vorgang erneut ausführen.",
                        ) from None
                    await serialization_pause(attempt)
        raise RuntimeError("Der Entwurfsabschluss wurde nicht ausgeführt.")

    @staticmethod
    async def _authorize_order(
        connection: asyncpg.Connection[Any],
        *,
        action_id: UUID,
        commitment_id: UUID,
        actor_user_id: UUID,
        as_manager: bool,
        for_update: bool = True,
    ) -> asyncpg.Record:
        row = await connection.fetchrow(
            """
            SELECT commitment.status, commitment.source, commitment.customer_snapshot,
                EXISTS (
                    SELECT 1 FROM audit_event
                    WHERE entity_type = 'commitment' AND entity_id = commitment.id
                        AND event_type = 'commitment_created' AND actor_user_id = $3
                ) AS own_order
            FROM commitment WHERE id = $1 AND action_id = $2
            """
            + (" FOR UPDATE OF commitment" if for_update else ""),
            commitment_id,
            action_id,
            actor_user_id,
        )
        if row is None:
            raise ResourceNotFound(
                "commitment_not_found", "Die Bestellung wurde nicht gefunden."
            )
        if not as_manager:
            if (
                row["source"] != CommitmentSource.ACQUISITION.value
                or not row["own_order"]
            ):
                raise PermissionDenied(
                    "commitment_owner_required",
                    "Nur eigene Akquise-Bestellungen können aufgerufen werden.",
                )
            buyer = BuyerSnapshot.from_payload(
                _json_object(row["customer_snapshot"], label="Besteller-Snapshot")
            )
            await AsyncpgCommitmentRepository._require_assignment(
                connection,
                action_id=action_id,
                actor_user_id=actor_user_id,
                buyer=buyer,
            )
        return row

    async def _complete_once(
        self,
        connection: asyncpg.Connection[Any],
        *,
        action_id: UUID,
        commitment_id: UUID,
        actor_user_id: UUID,
        as_manager: bool,
        completion: CommitmentCompletion,
        idempotency_key: str,
        request_hash: str,
        request_id: str,
        occurred_at: datetime,
        mail_links: OrderMailLinks | None,
    ) -> Commitment:
        await connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
            idempotency_key,
        )
        action = await connection.fetchrow(
            """
            SELECT status, EXISTS (
                SELECT 1 FROM charity_action_capability
                WHERE action_id = charity_action.id AND capability = 'ordering'
            ) AS ordering_enabled
            FROM charity_action WHERE id = $1 FOR SHARE
            """,
            action_id,
        )
        if action is None:
            raise ResourceNotFound(
                "commitment_action_not_found",
                "Die Charity-Aktion wurde nicht gefunden.",
            )
        delivery = await lock_configuration(connection, action_id)
        # Lock order (retry.py): windows before the order row.
        await lock_order_windows(
            connection,
            action_id=action_id,
            commitment_id=commitment_id,
            target_window_id=completion.delivery_window_id,
        )
        row = await self._authorize_order(
            connection,
            action_id=action_id,
            commitment_id=commitment_id,
            actor_user_id=actor_user_id,
            as_manager=as_manager,
        )
        replayed = await self._existing_command(
            connection,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            command_type=COMPLETE_COMMAND_TYPE,
        )
        if replayed is not None:
            return await self._get(connection, replayed, replayed=True)
        # Only a new completion is bound to the window (PLAN §11.2, D5).
        if completion.captured_at is not None:
            bounded_captured_at(completion.captured_at, received_at=occurred_at)
        if row["status"] != "draft" or row["source"] == "public_form":
            raise Conflict(
                "commitment_not_draft",
                "Nur ein interner Entwurf kann verbindlich abgeschlossen werden.",
            )
        if not action["ordering_enabled"] or action["status"] not in {
            "draft",
            "scheduled",
            "active",
        }:
            raise Conflict(
                "commitment_action_closed",
                "Für diese Aktion können keine Bestellungen mehr abgeschlossen werden.",
            )
        snapshot = delivery.validate_order(
            window_id=completion.delivery_window_id,
            has_address=completion.delivery_recipient is not None,
            contact=completion.delivery_contact,
            complete=True,
            now=datetime.now(timezone.utc),
        )
        full_window_booked = await guard_window_booking(
            connection,
            window_id=completion.delivery_window_id,
            allow_full_window=completion.allow_full_window,
        )
        # Buyer, prices, lines and invoice recipient remain the stored draft values.
        await connection.execute(
            """
            UPDATE commitment SET status = 'review_ready',
                delivery_recipient_snapshot = $2::jsonb, updated_at = $3
            WHERE id = $1
            """,
            commitment_id,
            json.dumps(completion.delivery_recipient.payload())
            if completion.delivery_recipient
            else None,
            occurred_at,
        )
        await write_order_delivery(
            connection,
            commitment_id=commitment_id,
            window_id=completion.delivery_window_id,
            window_snapshot=snapshot,
            contact=completion.delivery_contact,
        )
        await connection.execute(
            """
            INSERT INTO audit_event (
                id, action_id, actor_user_id, event_type, entity_type, entity_id,
                request_id, payload, occurred_at
            ) VALUES ($1,$2,$3,'commitment_completed','commitment',$4,$5,
                $6::jsonb,$7)
            """,
            uuid4(),
            action_id,
            actor_user_id,
            commitment_id,
            request_id,
            json.dumps(
                {
                    "previousStatus": "draft",
                    "status": "review_ready",
                    **({"fullWindowBooked": True} if full_window_booked else {}),
                    **(
                        {
                            "capturedAt": completion.captured_at.astimezone(
                                timezone.utc
                            ).isoformat()
                        }
                        if completion.captured_at is not None
                        else {}
                    ),
                },
                separators=(",", ":"),
            ),
            occurred_at,
        )
        await connection.execute(
            """
            UPDATE command_receipt SET result = $2::jsonb, completed_at = $3
            WHERE idempotency_key = $1
            """,
            idempotency_key,
            json.dumps({"commitmentId": str(commitment_id)}),
            occurred_at,
        )
        completed = await self._get(connection, commitment_id, replayed=False)
        await self._announce_order(
            connection,
            completed,
            actor_user_id=actor_user_id,
            occurred_at=occurred_at,
        )
        await self._pledge_order_donation(
            connection,
            completed,
            actor_user_id=actor_user_id,
            request_id=request_id,
            occurred_at=occurred_at,
        )
        await self._confirm_to_buyer(
            connection, completed, mail_links=mail_links, occurred_at=occurred_at
        )
        return completed

    @staticmethod
    async def _confirm_to_buyer(
        connection: asyncpg.Connection[Any],
        commitment: Commitment,
        *,
        mail_links: OrderMailLinks | None,
        occurred_at: datetime,
    ) -> None:
        """See ``order_mail_jobs.queue_confirmation``."""

        await queue_confirmation(
            connection, commitment, mail_links=mail_links, occurred_at=occurred_at
        )

    async def capture_context(
        self,
        *,
        action_id: UUID,
        evaluated_at: datetime,
    ) -> CommitmentCaptureContext:
        async with self._pool.acquire() as connection:
            action = await connection.fetchrow(
                """
                SELECT
                    name,
                    status,
                    EXISTS (
                        SELECT 1
                        FROM charity_action_capability
                        WHERE action_id = charity_action.id
                          AND capability = 'ordering'
                    ) AS ordering_enabled
                FROM charity_action
                WHERE id = $1
                """,
                action_id,
            )
            if action is None:
                raise ResourceNotFound(
                    "commitment_action_not_found",
                    "Die Charity-Aktion wurde nicht gefunden.",
                )
            if not bool(action["ordering_enabled"]):
                raise Conflict(
                    "commitment_ordering_disabled",
                    "Für diese Charity-Aktion sind Bestellungen nicht aktiviert.",
                )
            if str(action["status"]) not in {"draft", "scheduled", "active"}:
                raise Conflict(
                    "commitment_action_closed",
                    "Für diese Charity-Aktion können keine Bestellungen mehr erfasst werden.",
                )
            rows = await connection.fetch(
                """
                SELECT
                    id, action_id, code, name, status, unit,
                    allowed_quantity_units, pieces_per_unit,
                    unit_price_minor, currency,
                    available_from, available_until
                FROM offering
                WHERE action_id = $1
                ORDER BY name, id
                """,
                action_id,
            )
            offerings = tuple(
                offering
                for row in rows
                if (offering := self._offering_from_row(row)).available_at(evaluated_at)
            )
            return CommitmentCaptureContext(
                action_id=action_id,
                action_name=str(action["name"]),
                offerings=offerings,
                delivery_configuration=await read_configuration(connection, action_id),
                donation_receiving_body=await donation_offered(connection, action_id),
                **await self._buyer_mail_switches(connection, action_id),
            )

    @staticmethod
    async def _buyer_mail_switches(
        connection: asyncpg.Connection[Any], action_id: UUID
    ) -> dict[str, bool]:
        row = await connection.fetchrow(
            "SELECT internal_order_mails, delivery_day_mail "
            "FROM action_buyer_mail_configuration WHERE action_id = $1",
            action_id,
        )
        return {
            "internal_order_mails": bool(row and row["internal_order_mails"]),
            "delivery_day_mail": bool(row and row["delivery_day_mail"]),
        }

    async def list_for_action(
        self,
        *,
        action_id: UUID,
    ) -> tuple[CommitmentRecord, ...]:
        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                f"""
                SELECT
                    commitment.id,
                    commitment.action_id,
                    commitment.source,
                    commitment.status,
                    commitment.customer_snapshot,
                    commitment.invoice_recipient_snapshot,
                    commitment.delivery_recipient_snapshot,
                    commitment.delivery_window_id, commitment.delivery_window_snapshot, commitment.delivery_contact_snapshot,
                    commitment.message_snapshot,
                    commitment.public_reference,
                    commitment.currency,
                    commitment.total_minor,
                    commitment.idempotency_key,
                    commitment.created_at,
                    commitment.captured_at,
                    CASE WHEN commitment.photo_consent_revoked_at IS NULL
                        THEN commitment.photo_consent_at END AS photo_consent_at,
                    commitment.donation_pledge_minor,
                    donation.id AS donation_id,
                    donation.number AS donation_number,
                    donation.status AS donation_status,
                    creator.display_name AS captured_by_display_name,
                    invoice.id AS invoice_id,
                    invoice.number AS invoice_number,
                    invoice.status AS invoice_status,
                    NULLIF(btrim(invoice.recipient_snapshot ->> 'email'), '')
                        AS invoice_recipient_email,
                    {ACTIVE_PAID_MINOR_SQL} AS invoice_paid_minor,
                    COALESCE(delivery.state = 'delivered', false) AS delivered,
                    COALESCE(mails.internal_order_mails, false)
                        AS internal_order_mails,
                    cancellation.id AS cancellation_id,
                    cancellation.previous_status AS cancellation_previous_status,
                    cancellation.reason_snapshot AS cancellation_reason,
                    cancellation.note_snapshot AS cancellation_note,
                    cancellation.requested_by_user_id
                        AS cancellation_requested_by_user_id,
                    cancellation.requested_at AS cancellation_requested_at,
                    cancellation.invoice_cancellation_id,
                    (
                        SELECT invoice_cancellation.number
                        FROM invoice_cancellation
                        WHERE invoice_cancellation.id
                            = cancellation.invoice_cancellation_id
                    ) AS invoice_cancellation_number,
                    canceller.display_name AS cancellation_requested_by_name,
                    commitment_line.id AS line_id,
                    commitment_line.offering_id,
                    commitment_line.description_snapshot,
                    commitment_line.quantity,
                    commitment_line.unit_snapshot,
                    commitment_line.pieces_per_unit_snapshot,
                    commitment_line.unit_price_minor,
                    commitment_line.line_total_minor
                FROM commitment
                JOIN commitment_line
                  ON commitment_line.commitment_id = commitment.id
                LEFT JOIN LATERAL (
                    SELECT actor_user_id
                    FROM audit_event
                    WHERE entity_type = 'commitment'
                      AND entity_id = commitment.id
                      AND event_type = 'commitment_created'
                    ORDER BY occurred_at, id
                    LIMIT 1
                ) AS creation_event ON true
                LEFT JOIN user_account AS creator
                  ON creator.id = creation_event.actor_user_id
                LEFT JOIN invoice ON invoice.commitment_id = commitment.id
                LEFT JOIN donation ON donation.commitment_id = commitment.id
                LEFT JOIN commitment_delivery AS delivery
                  ON delivery.commitment_id = commitment.id
                LEFT JOIN commitment_cancellation AS cancellation
                  ON cancellation.commitment_id = commitment.id
                LEFT JOIN user_account AS canceller
                  ON canceller.id = cancellation.requested_by_user_id
                LEFT JOIN action_buyer_mail_configuration AS mails
                  ON mails.action_id = commitment.action_id
                WHERE commitment.action_id = $1
                ORDER BY
                    commitment.created_at DESC,
                    commitment.id DESC,
                    commitment_line.id
                """,
                action_id,
            )
        headers: dict[UUID, asyncpg.Record] = {}
        line_rows: dict[UUID, list[asyncpg.Record]] = {}
        for row in rows:
            commitment_id = row["id"]
            headers.setdefault(commitment_id, row)
            line_rows.setdefault(commitment_id, []).append(row)
        return tuple(
            self._record_from_rows(header, tuple(line_rows[commitment_id]))
            for commitment_id, header in headers.items()
        )

    async def create(
        self,
        *,
        action_id: UUID,
        actor_user_id: UUID,
        source: CommitmentSource,
        status: CommitmentStatus,
        draft: CommitmentDraft,
        idempotency_key: str,
        request_hash: str,
        request_id: str,
        occurred_at: datetime,
        mail_links: OrderMailLinks | None = None,
    ) -> Commitment:
        async with self._pool.acquire() as connection:
            for attempt in range(SERIALIZABLE_ATTEMPTS):
                try:
                    async with connection.transaction(isolation="serializable"):
                        return await self._create_once(
                            connection,
                            action_id=action_id,
                            actor_user_id=actor_user_id,
                            source=source,
                            status=status,
                            draft=draft,
                            idempotency_key=idempotency_key,
                            request_hash=request_hash,
                            request_id=request_id,
                            occurred_at=occurred_at,
                            mail_links=mail_links,
                        )
                except RETRY_CANDIDATES as error:
                    # A taken order or document number is retried like a lost
                    # serialization check: the next run derives a new one.
                    if not (is_retryable(error) or order_number_taken(error)):
                        raise
                    if attempt == SERIALIZABLE_ATTEMPTS - 1:
                        raise Conflict(
                            "commitment_concurrent_retry",
                            "Die Bestellung wurde gleichzeitig verarbeitet. "
                            "Bitte denselben Vorgang erneut ausführen.",
                        ) from None
                    await serialization_pause(attempt)
            raise RuntimeError("Die Commitment-Transaktion wurde nicht ausgeführt.")

    async def _create_once(
        self,
        connection: asyncpg.Connection[Any],
        *,
        action_id: UUID,
        actor_user_id: UUID,
        source: CommitmentSource,
        status: CommitmentStatus,
        draft: CommitmentDraft,
        idempotency_key: str,
        request_hash: str,
        request_id: str,
        occurred_at: datetime,
        mail_links: OrderMailLinks | None,
    ) -> Commitment:
        await connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
            idempotency_key,
        )
        replayed = await self._existing_command(
            connection,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        if replayed is not None:
            await self._authorize_order(
                connection,
                action_id=action_id,
                commitment_id=replayed,
                actor_user_id=actor_user_id,
                as_manager=source is CommitmentSource.ADMIN,
                for_update=False,
            )
            return await self._get(
                connection,
                replayed,
                replayed=True,
            )
        # Only a new order is bound to the window (PLAN §11.2, D5); a lost
        # answer replays above even after 14 days. Stored in UTC.
        captured_at = (
            bounded_captured_at(draft.captured_at, received_at=occurred_at)
            if draft.captured_at is not None
            else None
        )

        action = await connection.fetchrow(
            """
            SELECT
                status,
                EXISTS (
                    SELECT 1
                    FROM charity_action_capability
                    WHERE action_id = charity_action.id
                      AND capability = 'ordering'
                ) AS ordering_enabled
            FROM charity_action
            WHERE id = $1
            FOR SHARE
            """,
            action_id,
        )
        if action is None:
            raise ResourceNotFound(
                "commitment_action_not_found",
                "Die Charity-Aktion wurde nicht gefunden.",
            )
        if not bool(action["ordering_enabled"]):
            raise Conflict(
                "commitment_ordering_disabled",
                "Für diese Charity-Aktion sind Bestellungen nicht aktiviert.",
            )
        if str(action["status"]) not in {"draft", "scheduled", "active"}:
            raise Conflict(
                "commitment_action_closed",
                "Für diese Charity-Aktion können keine Bestellungen mehr erfasst werden.",
            )
        if source is CommitmentSource.ACQUISITION:
            await self._require_assignment(
                connection,
                action_id=action_id,
                actor_user_id=actor_user_id,
                buyer=draft.buyer,
            )

        delivery = await lock_configuration(connection, action_id)
        window_snapshot = delivery.validate_order(
            window_id=draft.delivery_window_id,
            has_address=draft.delivery_recipient is not None,
            contact=draft.delivery_contact,
            complete=status is not CommitmentStatus.DRAFT,
            now=datetime.now(timezone.utc),
        )
        # A draft books nothing yet; its completion applies the switch.
        full_window_booked = (
            await guard_window_booking(
                connection,
                window_id=draft.delivery_window_id,
                allow_full_window=draft.allow_full_window,
            )
            if status is not CommitmentStatus.DRAFT
            else False
        )
        offerings = await self._offerings(
            connection,
            action_id=action_id,
            offering_ids=tuple(line.offering_id for line in draft.lines),
        )
        priced_lines = tuple(
            CommitmentLine.price_from(
                offerings[line.offering_id],
                quantity=line.quantity,
                unit=line.unit,
                evaluated_at=occurred_at,
            )
            for line in draft.lines
        )
        total = Money(0, priced_lines[0].unit_price.currency)
        for line in priced_lines:
            total = total.plus(line.line_total)
        if draft.captured_at is not None:
            self._guard_quoted_prices(draft, priced_lines, total)
        commitment_id = uuid4()
        commitment = Commitment(
            id=commitment_id,
            action_id=action_id,
            source=source,
            status=status,
            buyer=draft.buyer,
            invoice_recipient=draft.invoice_recipient,
            lines=priced_lines,
            total=total,
            delivery_recipient=draft.delivery_recipient,
            delivery_window_id=draft.delivery_window_id,
            delivery_window_snapshot=window_snapshot,
            delivery_contact=draft.delivery_contact,
            message=draft.message,
            public_reference=await free_order_number(connection, commitment_id),
            idempotency_key=idempotency_key,
            captured_at=captured_at,
        )
        await self._insert(
            connection,
            commitment=commitment,
            actor_user_id=actor_user_id,
            request_id=request_id,
            request_hash=request_hash,
            occurred_at=occurred_at,
            full_window_booked=full_window_booked,
        )
        if draft.donation_amount_minor is not None:
            if commitment.invoice_recipient is None:
                # A draft too: completing it keeps the invoice recipient, so
                # a draft without one could never become binding.
                raise _donation_recipient_required()
            if await donation_offered(connection, action_id) is None:
                raise Conflict(
                    "commitment_donation_not_offered",
                    "Für diese Aktion kann mit einer Bestellung derzeit keine "
                    "Spende zugesagt werden.",
                )
            await connection.execute(
                "UPDATE commitment SET donation_pledge_minor = $2 WHERE id = $1",
                commitment.id,
                draft.donation_amount_minor,
            )
            if status is CommitmentStatus.REVIEW_READY:
                await self._pledge_order_donation(
                    connection,
                    commitment,
                    actor_user_id=actor_user_id,
                    request_id=request_id,
                    occurred_at=occurred_at,
                )
        await self._confirm_to_buyer(
            connection, commitment, mail_links=mail_links, occurred_at=occurred_at
        )
        return commitment

    @staticmethod
    async def _pledge_order_donation(
        connection: asyncpg.Connection[Any],
        commitment: Commitment,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> None:
        """Creates the donation of an order that just became binding, when
        the buyer added one. Donor is the order's invoice recipient; the
        pledge is sent by a manager, not by itself."""

        amount = await connection.fetchval(
            "SELECT donation_pledge_minor FROM commitment WHERE id = $1",
            commitment.id,
        )
        if amount is None:
            return
        if commitment.invoice_recipient is None:
            raise _donation_recipient_required()
        if await donation_offered(connection, commitment.action_id) is None:
            # Only a draft saved while the donation was offered gets here.
            raise Conflict(
                "commitment_donation_not_offered",
                "Für diese Aktion kann mit einer Bestellung derzeit keine "
                "Spende mehr zugesagt werden. Der Entwurf enthält eine Spende "
                "und lässt sich deshalb nicht abschließen: Stornieren Sie ihn "
                "und erfassen Sie die Bestellung ohne Spende neu.",
            )
        await pledge_order_donation(
            connection,
            action_id=commitment.action_id,
            commitment_id=commitment.id,
            amount_minor=int(amount),
            recipient=commitment.invoice_recipient,
            buyer=commitment.buyer,
            source=(
                DonationSource.ACQUISITION
                if commitment.source is CommitmentSource.ACQUISITION
                else DonationSource.ADMIN
            ),
            actor_user_id=actor_user_id,
            request_id=request_id,
            occurred_at=occurred_at,
            send_pledge=False,
        )

    @staticmethod
    def _guard_quoted_prices(
        draft: CommitmentDraft,
        priced_lines: tuple[CommitmentLine, ...],
        total: Money,
    ) -> None:
        """Refuse a queued order whose captured price is no longer valid.

        Online capture takes the server price silently; a queued order was
        confirmed by the acquirer at the price they saw, so a change needs
        their decision (PLAN §11.3). The refusal rolls back the receipt.
        """

        quotes = {
            line.offering_id: line.quoted_unit_price_minor for line in draft.lines
        }
        if all(
            quotes[line.offering_id] == line.unit_price.amount_minor
            for line in priced_lines
        ):
            return
        raise Conflict(
            "commitment_price_changed",
            "Der Preis hat sich seit der Erfassung geändert. Bitte den neuen "
            "Preis bestätigen.",
            details={
                "lines": [
                    {
                        "offeringId": str(line.offering_id),
                        "quotedUnitPriceMinor": quotes[line.offering_id],
                        "unitPriceMinor": line.unit_price.amount_minor,
                        "lineTotalMinor": line.line_total.amount_minor,
                    }
                    for line in priced_lines
                ],
                "totalMinor": total.amount_minor,
                "currency": total.currency,
            },
        )

    @staticmethod
    async def _existing_command(
        connection: asyncpg.Connection[Any],
        *,
        idempotency_key: str,
        request_hash: str,
        command_type: str = COMMAND_TYPE,
    ) -> UUID | None:
        inserted = await connection.fetchval(
            """
            INSERT INTO command_receipt (
                idempotency_key, command_type, request_hash
            )
            VALUES ($1, $2, $3)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING true
            """,
            idempotency_key,
            command_type,
            request_hash,
        )
        if inserted:
            return None
        row = await connection.fetchrow(
            """
            SELECT command_type, request_hash, result
            FROM command_receipt
            WHERE idempotency_key = $1
            FOR UPDATE
            """,
            idempotency_key,
        )
        if row is None:
            raise RuntimeError("Der Commitment-Befehlsnachweis ist verschwunden.")
        if (
            str(row["command_type"]) != command_type
            or str(row["request_hash"]) != request_hash
        ):
            raise Conflict(
                "idempotency_conflict",
                "Diese Vorgangs-ID wurde bereits für andere Daten verwendet.",
            )
        result = _json_object(row["result"], label="Commitment-Befehlsnachweis")
        commitment_id = result.get("commitmentId")
        if commitment_id is None:
            raise RuntimeError("Der Commitment-Befehlsnachweis ist unvollständig.")
        return UUID(str(commitment_id))

    @staticmethod
    async def _require_assignment(
        connection: asyncpg.Connection[Any],
        *,
        action_id: UUID,
        actor_user_id: UUID,
        buyer: BuyerSnapshot,
    ) -> None:
        assigned = await connection.fetchval(
            """
            SELECT EXISTS (
                SELECT 1
                FROM acquisition_assignment
                WHERE action_id = $1
                  AND acquirer_user_id = $2
                  AND twenty_company_id IS NOT DISTINCT FROM $3
                  AND twenty_person_id IS NOT DISTINCT FROM $4
            )
            """,
            action_id,
            actor_user_id,
            buyer.company_id,
            buyer.person_id,
        )
        if not assigned:
            raise PermissionDenied(
                "commitment_party_not_assigned",
                "Der Sponsor ist diesem Konto für diese Charity-Aktion nicht zugeordnet.",
            )

    @staticmethod
    async def _offerings(
        connection: asyncpg.Connection[Any],
        *,
        action_id: UUID,
        offering_ids: tuple[UUID, ...],
    ) -> dict[UUID, Offering]:
        rows = await connection.fetch(
            """
            SELECT
                id, action_id, code, name, status, unit,
                allowed_quantity_units, pieces_per_unit,
                unit_price_minor, currency,
                available_from, available_until
            FROM offering
            WHERE action_id = $1
              AND id = ANY($2::uuid[])
            FOR SHARE
            """,
            action_id,
            list(offering_ids),
        )
        if len(rows) != len(offering_ids):
            raise ResourceNotFound(
                "commitment_offering_not_found",
                "Mindestens ein ausgewähltes Angebot wurde nicht gefunden.",
            )
        return {
            row["id"]: AsyncpgCommitmentRepository._offering_from_row(row)
            for row in rows
        }

    @staticmethod
    def _offering_from_row(row: asyncpg.Record) -> Offering:
        return Offering(
            id=row["id"],
            action_id=row["action_id"],
            code=str(row["code"]),
            name=str(row["name"]),
            status=OfferingStatus(str(row["status"])),
            pricing_unit=OfferingUnit(str(row["unit"])),
            allowed_quantity_units=frozenset(
                OfferingUnit(str(value)) for value in row["allowed_quantity_units"]
            ),
            pieces_per_unit=(
                int(row["pieces_per_unit"])
                if row["pieces_per_unit"] is not None
                else None
            ),
            unit_price=Money(
                int(row["unit_price_minor"]),
                str(row["currency"]),
            ),
            available_from=row["available_from"],
            available_until=row["available_until"],
        )

    @staticmethod
    def _record_from_rows(
        header: asyncpg.Record,
        lines: tuple[asyncpg.Record, ...],
    ) -> CommitmentRecord:
        currency = str(header["currency"])
        recipient_value = header["invoice_recipient_snapshot"]
        delivery_value = header["delivery_recipient_snapshot"]
        commitment = Commitment(
            id=header["id"],
            action_id=header["action_id"],
            source=CommitmentSource(str(header["source"])),
            status=CommitmentStatus(str(header["status"])),
            buyer=BuyerSnapshot.from_payload(
                _json_object(
                    header["customer_snapshot"],
                    label="Besteller-Snapshot",
                )
            ),
            invoice_recipient=(
                InvoiceRecipientSnapshot.from_payload(
                    _json_object(
                        recipient_value,
                        label="Rechnungsempfänger-Snapshot",
                    )
                )
                if recipient_value is not None
                else None
            ),
            lines=tuple(
                CommitmentLine(
                    id=row["line_id"],
                    offering_id=row["offering_id"],
                    description_snapshot=str(row["description_snapshot"]),
                    quantity=int(row["quantity"]),
                    unit_snapshot=OfferingUnit(str(row["unit_snapshot"])),
                    pieces_per_unit_snapshot=(
                        int(row["pieces_per_unit_snapshot"])
                        if row["pieces_per_unit_snapshot"] is not None
                        else None
                    ),
                    unit_price=Money(int(row["unit_price_minor"]), currency),
                    line_total=Money(int(row["line_total_minor"]), currency),
                )
                for row in lines
            ),
            total=Money(int(header["total_minor"]), currency),
            delivery_window_id=header["delivery_window_id"],
            delivery_window_snapshot=decode_window_snapshot(
                header["delivery_window_snapshot"]
            ),
            delivery_contact=decode_contact_snapshot(
                header["delivery_contact_snapshot"]
            ),
            photo_consent_at=header.get("photo_consent_at"),
            delivery_recipient=(
                DeliveryRecipientSnapshot.from_payload(
                    _json_object(
                        delivery_value,
                        label="Lieferempfänger-Snapshot",
                    )
                )
                if delivery_value is not None
                else None
            ),
            message=(
                str(header["message_snapshot"])
                if header["message_snapshot"] is not None
                else None
            ),
            public_reference=str(header["public_reference"]),
            idempotency_key=(
                str(header["idempotency_key"])
                if header["idempotency_key"] is not None
                else None
            ),
            captured_at=header["captured_at"],
        )
        invoice = (
            OrderInvoiceState(
                id=header["invoice_id"],
                number=str(header["invoice_number"]),
                status=InvoiceStatus(str(header["invoice_status"])),
                payment_recorded=int(header["invoice_paid_minor"] or 0) > 0,
                paid_minor=int(header["invoice_paid_minor"] or 0),
                recipient_email=(
                    str(header["invoice_recipient_email"])
                    if header["invoice_recipient_email"] is not None
                    else None
                ),
            )
            if header["invoice_id"] is not None
            else None
        )
        cancellation = (
            OrderCancellation(
                id=header["cancellation_id"],
                action_id=commitment.action_id,
                commitment_id=commitment.id,
                previous_status=CommitmentStatus(
                    str(header["cancellation_previous_status"])
                ),
                reason=str(header["cancellation_reason"]),
                note=(
                    str(header["cancellation_note"])
                    if header["cancellation_note"] is not None
                    else None
                ),
                requested_by_user_id=header["cancellation_requested_by_user_id"],
                requested_at=header["cancellation_requested_at"],
                invoice_cancellation_id=header["invoice_cancellation_id"],
                invoice_cancellation_number=(
                    str(header["invoice_cancellation_number"])
                    if header["invoice_cancellation_number"] is not None
                    else None
                ),
                invoice_number=(
                    invoice.number
                    if invoice is not None
                    and header["invoice_cancellation_id"] is not None
                    else None
                ),
                requested_by_display_name=(
                    str(header["cancellation_requested_by_name"])
                    if header["cancellation_requested_by_name"] is not None
                    else None
                ),
            )
            if header["cancellation_id"] is not None
            else None
        )
        return CommitmentRecord(
            commitment=commitment,
            created_at=header["created_at"],
            captured_by_display_name=(
                str(header["captured_by_display_name"])
                if header["captured_by_display_name"] is not None
                else None
            ),
            cancellation=cancellation,
            invoice=invoice,
            donation=(
                OrderDonationState(
                    pledged_minor=int(header["donation_pledge_minor"]),
                    donation_id=header["donation_id"],
                    number=(
                        str(header["donation_number"])
                        if header["donation_number"] is not None
                        else None
                    ),
                    status=(
                        DonationStatus(str(header["donation_status"]))
                        if header["donation_status"] is not None
                        else None
                    ),
                )
                if header["donation_pledge_minor"] is not None
                else None
            ),
            delivered=bool(header["delivered"]),
            buyer_mail_due=(
                commitment.status is not CommitmentStatus.CANCELLED
                and mail_due(
                    commitment,
                    internal_order_mails=bool(header["internal_order_mails"]),
                )
            ),
        )

    @staticmethod
    async def _announce_order(
        connection: asyncpg.Connection[Any],
        commitment: Commitment,
        *,
        actor_user_id: UUID,
        occurred_at: datetime,
    ) -> None:
        await record_member_event(
            connection,
            action_id=commitment.action_id,
            event_type=ActivityEventType.ORDER_RECORDED,
            company_id=commitment.buyer.company_id,
            person_id=commitment.buyer.person_id,
            actor_user_id=actor_user_id,
            payload=order_event_payload(commitment),
            occurred_at=occurred_at,
        )

    @staticmethod
    async def _insert(
        connection: asyncpg.Connection[Any],
        *,
        commitment: Commitment,
        actor_user_id: UUID,
        request_id: str,
        request_hash: str,
        occurred_at: datetime,
        full_window_booked: bool = False,
    ) -> None:
        await connection.execute(
            """
            INSERT INTO commitment (
                id, action_id, twenty_company_id, twenty_person_id,
                source, status, customer_snapshot,
                invoice_recipient_snapshot, delivery_recipient_snapshot,
                message_snapshot, public_reference, currency, total_minor,
                idempotency_key, created_at, updated_at, captured_at
            )
            VALUES (
                $1, $2, $3, $4,
                $5, $6, $7::jsonb,
                $8::jsonb, $9::jsonb,
                $10, $11, $12, $13,
                $14, $15, $15, $16
            )
            """,
            commitment.id,
            commitment.action_id,
            commitment.buyer.company_id,
            commitment.buyer.person_id,
            commitment.source.value,
            commitment.status.value,
            json.dumps(commitment.buyer.payload(), separators=(",", ":")),
            (
                json.dumps(
                    commitment.invoice_recipient.payload(),
                    separators=(",", ":"),
                )
                if commitment.invoice_recipient is not None
                else None
            ),
            (
                json.dumps(
                    commitment.delivery_recipient.payload(),
                    separators=(",", ":"),
                )
                if commitment.delivery_recipient is not None
                else None
            ),
            commitment.message,
            commitment.public_reference,
            commitment.total.currency,
            commitment.total.amount_minor,
            commitment.idempotency_key,
            occurred_at,
            commitment.captured_at,
        )
        await write_order_delivery(
            connection,
            commitment_id=commitment.id,
            window_id=commitment.delivery_window_id,
            window_snapshot=commitment.delivery_window_snapshot,
            contact=commitment.delivery_contact,
        )
        await connection.executemany(
            """
            INSERT INTO commitment_line (
                id, commitment_id, offering_id, description_snapshot,
                quantity, unit_snapshot, pieces_per_unit_snapshot,
                unit_price_minor, line_total_minor
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            """,
            [
                (
                    line.id,
                    commitment.id,
                    line.offering_id,
                    line.description_snapshot,
                    line.quantity,
                    line.unit_snapshot.value,
                    line.pieces_per_unit_snapshot,
                    line.unit_price.amount_minor,
                    line.line_total.amount_minor,
                )
                for line in commitment.lines
            ],
        )
        await connection.execute(
            """
            INSERT INTO audit_event (
                id, action_id, actor_user_id, event_type,
                entity_type, entity_id, request_id, payload, occurred_at
            )
            VALUES (
                $1, $2, $3, 'commitment_created',
                'commitment', $4, $5, $6::jsonb, $7
            )
            """,
            uuid4(),
            commitment.action_id,
            actor_user_id,
            commitment.id,
            request_id,
            json.dumps(
                {
                    "source": commitment.source.value,
                    "status": commitment.status.value,
                    "lineCount": len(commitment.lines),
                    "totalMinor": commitment.total.amount_minor,
                    "currency": commitment.total.currency,
                    **({"fullWindowBooked": True} if full_window_booked else {}),
                    **(
                        {
                            "capturedAt": commitment.captured_at.astimezone(
                                timezone.utc
                            ).isoformat()
                        }
                        if commitment.captured_at is not None
                        else {}
                    ),
                },
                separators=(",", ":"),
            ),
            occurred_at,
        )
        # A draft is not an order yet; its completion is the news.
        if commitment.status is not CommitmentStatus.DRAFT:
            await AsyncpgCommitmentRepository._announce_order(
                connection,
                commitment,
                actor_user_id=actor_user_id,
                occurred_at=occurred_at,
            )
        updated = await connection.execute(
            """
            UPDATE command_receipt
            SET result = $2::jsonb,
                completed_at = $3
            WHERE idempotency_key = $1
              AND command_type = $4
              AND request_hash = $5
              AND result IS NULL
            """,
            commitment.idempotency_key,
            json.dumps(
                {"commitmentId": str(commitment.id)},
                separators=(",", ":"),
            ),
            occurred_at,
            COMMAND_TYPE,
            request_hash,
        )
        if updated != "UPDATE 1":
            raise RuntimeError(
                "Der Commitment-Befehlsnachweis wurde nicht abgeschlossen."
            )

    @staticmethod
    async def _get(
        connection: asyncpg.Connection[Any],
        commitment_id: UUID,
        *,
        replayed: bool,
    ) -> Commitment:
        row = await connection.fetchrow(
            """
            SELECT
                id, action_id, source, status,
                customer_snapshot, invoice_recipient_snapshot,
                delivery_recipient_snapshot, delivery_window_id, delivery_window_snapshot, delivery_contact_snapshot, message_snapshot, public_reference,
                currency, total_minor, idempotency_key, captured_at,
                CASE WHEN photo_consent_revoked_at IS NULL
                    THEN photo_consent_at END AS photo_consent_at
            FROM commitment
            WHERE id = $1
            """,
            commitment_id,
        )
        if row is None:
            raise RuntimeError("Das bereits bestätigte Commitment fehlt.")
        line_rows = await connection.fetch(
            """
            SELECT
                id, offering_id, description_snapshot, quantity,
                unit_snapshot, pieces_per_unit_snapshot,
                unit_price_minor, line_total_minor
            FROM commitment_line
            WHERE commitment_id = $1
            ORDER BY id
            """,
            commitment_id,
        )
        currency = str(row["currency"])
        recipient_value = row["invoice_recipient_snapshot"]
        delivery_value = row["delivery_recipient_snapshot"]
        return Commitment(
            id=row["id"],
            action_id=row["action_id"],
            source=CommitmentSource(str(row["source"])),
            status=CommitmentStatus(str(row["status"])),
            buyer=BuyerSnapshot.from_payload(
                _json_object(row["customer_snapshot"], label="Besteller-Snapshot")
            ),
            invoice_recipient=(
                InvoiceRecipientSnapshot.from_payload(
                    _json_object(recipient_value, label="Rechnungsempfänger-Snapshot")
                )
                if recipient_value is not None
                else None
            ),
            lines=tuple(
                CommitmentLine(
                    id=item["id"],
                    offering_id=item["offering_id"],
                    description_snapshot=str(item["description_snapshot"]),
                    quantity=int(item["quantity"]),
                    unit_snapshot=OfferingUnit(str(item["unit_snapshot"])),
                    pieces_per_unit_snapshot=(
                        int(item["pieces_per_unit_snapshot"])
                        if item["pieces_per_unit_snapshot"] is not None
                        else None
                    ),
                    unit_price=Money(int(item["unit_price_minor"]), currency),
                    line_total=Money(int(item["line_total_minor"]), currency),
                )
                for item in line_rows
            ),
            total=Money(int(row["total_minor"]), currency),
            delivery_window_id=row["delivery_window_id"],
            delivery_window_snapshot=decode_window_snapshot(
                row["delivery_window_snapshot"]
            ),
            delivery_contact=decode_contact_snapshot(row["delivery_contact_snapshot"]),
            photo_consent_at=row["photo_consent_at"],
            delivery_recipient=(
                DeliveryRecipientSnapshot.from_payload(
                    _json_object(
                        delivery_value,
                        label="Lieferempfänger-Snapshot",
                    )
                )
                if delivery_value is not None
                else None
            ),
            message=(
                str(row["message_snapshot"])
                if row["message_snapshot"] is not None
                else None
            ),
            public_reference=str(row["public_reference"]),
            idempotency_key=(
                str(row["idempotency_key"])
                if row["idempotency_key"] is not None
                else None
            ),
            replayed=replayed,
            captured_at=row["captured_at"],
        )
