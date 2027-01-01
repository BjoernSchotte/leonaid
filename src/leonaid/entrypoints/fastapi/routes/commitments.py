"""Orders of an action, their completion, cancellation and mails."""

from __future__ import annotations

from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response, status

from leonaid.application.buyer_mails import BuyerMailStatus
from leonaid.application.commitments import (
    CommitmentCaptureContext,
    CommitmentCompletion,
    CommitmentDraft,
    CommitmentLineDraft,
    CommitmentList,
    CommitmentRecord,
    CommitmentService,
)
from leonaid.application.delivery_completion import (
    DeliveryCompletionDraft,
    DeliveryCompletionService,
    delivery_completion_version,
)
from leonaid.application.order_cancellation import (
    OrderCancellationRequest,
    OrderCancellationService,
)
from leonaid.application.order_mails import OrderMailKind
from leonaid.domain.action_templates import OfferingUnit
from leonaid.domain.commitments import (
    BuyerSnapshot,
    Commitment,
    CommitmentPartyKind,
    CommitmentSource,
    DeliveryRecipientSnapshot,
    InvoiceRecipientSnapshot,
)
from leonaid.domain.delivery import DeliveryContactSnapshot
from leonaid.domain.order_cancellation import OrderCancellation
from leonaid.entrypoints.fastapi.routes.common import (
    buyer_mail_service,
    delivery_configuration_response,
    identity_service,
    request_id,
    session_token,
    unit_quantity_responses,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    BuyerMailCompletionResponse,
    BuyerMailKindValue,
    BuyerMailListResponse,
    BuyerMailResendResponse,
    BuyerMailStatusResponse,
    COMMITMENT_COMPLETE_CONFLICT_RESPONSES,
    COMMITMENT_CREATE_CONFLICT_RESPONSES,
    CancelCommitmentRequest,
    CommitmentBuyerResponse,
    CommitmentCancellationResponse,
    CommitmentCancellationResultResponse,
    CommitmentCaptureContextResponse,
    CommitmentCurrencyTotalResponse,
    CommitmentDonationResponse,
    CommitmentInvoiceRecipientResponse,
    CommitmentInvoiceSummaryResponse,
    CommitmentLineResponse,
    CommitmentListResponse,
    CommitmentRecordResponse,
    CommitmentResponse,
    CompleteCommitmentDeliveryRequest,
    CompleteCommitmentRequest,
    ConfiguredOfferingResponse,
    CreateCommitmentRequest,
    DeliveryContactRequest,
    PublicOrderDeliveryRecipientRequest,
)

router = APIRouter()


def commitment_service(request: Request) -> CommitmentService:
    return cast(CommitmentService, request.app.state.commitment_service)


def order_cancellation_service(request: Request) -> OrderCancellationService:
    return cast(
        OrderCancellationService,
        request.app.state.order_cancellation_service,
    )


def commitment_response(commitment: Commitment) -> CommitmentResponse:
    recipient = commitment.invoice_recipient
    return CommitmentResponse(
        photo_consent_at=commitment.photo_consent_at,
        delivery_completion_version=delivery_completion_version(commitment),
        delivery_recipient=PublicOrderDeliveryRecipientRequest.model_validate(
            commitment.delivery_recipient
        )
        if commitment.delivery_recipient
        else None,
        delivery_window_id=commitment.delivery_window_id,
        delivery_window_snapshot=commitment.delivery_window_snapshot,
        delivery_contact=DeliveryContactRequest.model_validate(
            commitment.delivery_contact
        )
        if commitment.delivery_contact
        else None,
        id=commitment.id,
        action_id=commitment.action_id,
        source=commitment.source.value,
        status=commitment.status.value,
        public_reference=commitment.public_reference,
        buyer=CommitmentBuyerResponse(
            party_kind=commitment.buyer.party_kind.value,
            twenty_id=commitment.buyer.twenty_id,
            display_name=commitment.buyer.display_name,
            email=commitment.buyer.email,
        ),
        invoice_recipient=(
            CommitmentInvoiceRecipientResponse(
                recipient_name=recipient.recipient_name,
                street_line_1=recipient.street_line_1,
                postal_code=recipient.postal_code,
                city=recipient.city,
                country_code=recipient.country_code,
                email=recipient.email,
            )
            if recipient is not None
            else None
        ),
        lines=[
            CommitmentLineResponse(
                id=line.id,
                offering_id=line.offering_id,
                description=line.description_snapshot,
                quantity=line.quantity,
                unit=line.unit_snapshot.value,
                pieces_per_unit=line.pieces_per_unit_snapshot,
                piece_count=line.piece_count,
                box_count=line.box_count,
                unit_price_minor=line.unit_price.amount_minor,
                line_total_minor=line.line_total.amount_minor,
                currency=line.line_total.currency,
            )
            for line in commitment.lines
        ],
        total_minor=commitment.total.amount_minor,
        currency=commitment.total.currency,
        total_pieces=commitment.total_pieces,
        total_boxes=commitment.total_boxes,
        quantities=unit_quantity_responses(commitment.quantities),
        replayed=commitment.replayed,
        captured_at=commitment.captured_at,
    )


def commitment_capture_context_response(
    context: CommitmentCaptureContext,
) -> CommitmentCaptureContextResponse:
    return CommitmentCaptureContextResponse(
        donation_receiving_body=context.donation_receiving_body,
        internal_order_mails=context.internal_order_mails,
        delivery_day_mail=context.delivery_day_mail,
        delivery_configuration=delivery_configuration_response(
            context.delivery_configuration, available_only=True
        )
        if context.delivery_configuration
        else None,
        action_id=context.action_id,
        action_name=context.action_name,
        offerings=[
            ConfiguredOfferingResponse(
                id=offering.id,
                code=offering.code,
                name=offering.name,
                status=offering.status.value,
                unit=offering.pricing_unit.value,
                allowed_quantity_units=sorted(
                    unit.value for unit in offering.allowed_quantity_units
                ),
                pieces_per_unit=offering.pieces_per_unit,
                unit_price_minor=offering.unit_price.amount_minor,
                currency=offering.unit_price.currency,
                available_from=offering.available_from,
                available_until=offering.available_until,
            )
            for offering in context.offerings
        ],
    )


def commitment_record_response(
    record: CommitmentRecord,
) -> CommitmentRecordResponse:
    invoice = record.invoice
    return CommitmentRecordResponse(
        commitment=commitment_response(record.commitment),
        created_at=record.created_at,
        captured_by_display_name=record.captured_by_display_name,
        cancellation=(
            commitment_cancellation_response(record.cancellation)
            if record.cancellation is not None
            else None
        ),
        invoice=(
            CommitmentInvoiceSummaryResponse(
                id=invoice.id,
                number=invoice.number,
                status=invoice.status.value,
                payment_recorded=invoice.payment_recorded,
                paid_minor=invoice.paid_minor,
                recipient_email=invoice.recipient_email,
            )
            if invoice is not None
            else None
        ),
        donation=(
            CommitmentDonationResponse(
                pledged_minor=record.donation.pledged_minor,
                donation_id=record.donation.donation_id,
                number=record.donation.number,
                status=(
                    record.donation.status.value
                    if record.donation.status is not None
                    else None
                ),
            )
            if record.donation is not None
            else None
        ),
        delivered=record.delivered,
        buyer_mail_due=record.buyer_mail_due,
    )


def commitment_cancellation_response(
    cancellation: OrderCancellation,
) -> CommitmentCancellationResponse:
    return CommitmentCancellationResponse(
        id=cancellation.id,
        previous_status=cast(
            Literal["draft", "review_ready", "confirmed", "invoiced"],
            cancellation.previous_status.value,
        ),
        reason=cancellation.reason,
        note=cancellation.note,
        requested_by_display_name=cancellation.requested_by_display_name,
        requested_at=cancellation.requested_at,
        invoice_cancellation_id=cancellation.invoice_cancellation_id,
        invoice_number=cancellation.invoice_number,
        invoice_cancellation_number=cancellation.invoice_cancellation_number,
    )


def commitment_list_response(value: CommitmentList) -> CommitmentListResponse:
    return CommitmentListResponse(
        action_id=value.action_id,
        items=[commitment_record_response(record) for record in value.records],
        currency_totals=[
            CommitmentCurrencyTotalResponse(
                currency=item.currency,
                total_minor=item.total.amount_minor,
            )
            for item in value.currency_totals
        ],
        total_pieces=value.total_pieces,
        total_boxes=value.total_boxes,
        quantities=unit_quantity_responses(value.quantities),
    )


def commitment_draft(body: CreateCommitmentRequest) -> CommitmentDraft:
    recipient = body.invoice_recipient
    return CommitmentDraft(
        allow_full_window=body.allow_full_window,
        captured_at=body.captured_at,
        donation_amount_minor=body.donation_amount_minor,
        delivery_window_id=body.delivery_window_id,
        delivery_contact=DeliveryContactSnapshot(**body.delivery_contact.model_dump())
        if body.delivery_contact
        else None,
        delivery_recipient=DeliveryRecipientSnapshot(
            **body.delivery_recipient.model_dump()
        )
        if body.delivery_recipient
        else None,
        buyer=BuyerSnapshot(
            party_kind=CommitmentPartyKind(body.buyer.party_kind),
            twenty_id=body.buyer.twenty_id,
            display_name=body.buyer.display_name,
            email=body.buyer.email,
        ),
        invoice_recipient=(
            InvoiceRecipientSnapshot(
                recipient_name=recipient.recipient_name,
                street_line_1=recipient.street_line_1,
                postal_code=recipient.postal_code,
                city=recipient.city,
                country_code=recipient.country_code,
                email=recipient.email,
            )
            if recipient is not None
            else None
        ),
        lines=tuple(
            CommitmentLineDraft(
                offering_id=line.offering_id,
                quantity=line.quantity,
                unit=OfferingUnit(line.unit),
                quoted_unit_price_minor=line.quoted_unit_price_minor,
            )
            for line in body.lines
        ),
    )


@router.get(
    "/api/v1/actions/{action_id}/commitment-capture",
    operation_id="getCommitmentCaptureContext",
    response_model=CommitmentCaptureContextResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["commitments"],
)
async def get_commitment_capture_context(
    action_id: UUID,
    request: Request,
    response: Response,
) -> CommitmentCaptureContextResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    context = await commitment_service(request).capture_context(actor, action_id)
    response.headers["Cache-Control"] = "no-store"
    return commitment_capture_context_response(context)


@router.get(
    "/api/v1/actions/{action_id}/commitments",
    operation_id="listCommitments",
    response_model=CommitmentListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["commitments"],
)
async def list_commitments(
    action_id: UUID,
    request: Request,
    response: Response,
) -> CommitmentListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    commitments = await commitment_service(request).list_for_action(actor, action_id)
    response.headers["Cache-Control"] = "no-store"
    return commitment_list_response(commitments)


@router.post(
    "/api/v1/actions/{action_id}/commitments",
    operation_id="createCommitment",
    response_model=CommitmentResponse,
    responses=COMMITMENT_CREATE_CONFLICT_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["commitments"],
)
async def create_commitment(
    action_id: UUID,
    request: Request,
    body: CreateCommitmentRequest,
    response: Response,
) -> CommitmentResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    commitment = await commitment_service(request).create_internal(
        actor,
        action_id,
        source=CommitmentSource(body.source),
        ready_for_review=body.ready_for_review,
        draft=commitment_draft(body),
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/commitments/{commitment.id}"
    )
    return commitment_response(commitment)


@router.get(
    "/api/v1/actions/{action_id}/commitments/{commitment_id}",
    operation_id="getCommitment",
    response_model=CommitmentResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["commitments"],
)
async def get_commitment(
    action_id: UUID,
    commitment_id: UUID,
    request: Request,
    response: Response,
) -> CommitmentResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    commitment = await commitment_service(request).get_internal(
        actor, action_id, commitment_id
    )
    response.headers["Cache-Control"] = "private, no-store"
    return commitment_response(commitment)


@router.post(
    "/api/v1/actions/{action_id}/commitments/{commitment_id}/complete",
    operation_id="completeCommitment",
    response_model=CommitmentResponse,
    responses=COMMITMENT_COMPLETE_CONFLICT_RESPONSES,
    tags=["commitments"],
)
async def complete_commitment(
    action_id: UUID,
    commitment_id: UUID,
    request: Request,
    body: CompleteCommitmentRequest,
    response: Response,
) -> CommitmentResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    address = body.delivery_recipient
    contact = body.delivery_contact
    completion = CommitmentCompletion(
        allow_full_window=body.allow_full_window,
        captured_at=body.captured_at,
        delivery_recipient=DeliveryRecipientSnapshot(
            address.recipient_name,
            address.street_line_1,
            address.postal_code,
            address.city,
            address.country_code,
        )
        if address is not None
        else None,
        delivery_window_id=body.delivery_window_id,
        delivery_contact=DeliveryContactSnapshot(
            contact.name, contact.phone, contact.driver_note
        )
        if contact is not None
        else None,
    )
    commitment = await commitment_service(request).complete_draft(
        actor,
        action_id,
        commitment_id,
        completion=completion,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return commitment_response(commitment)


@router.post(
    "/api/v1/actions/{action_id}/commitments/{commitment_id}/delivery-completion",
    operation_id="completeCommitmentDelivery",
    response_model=CommitmentResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["commitments"],
)
async def complete_commitment_delivery(
    action_id: UUID,
    commitment_id: UUID,
    request: Request,
    body: CompleteCommitmentDeliveryRequest,
    response: Response,
) -> CommitmentResponse:
    """Manager completion of delivery and billing details before invoicing."""
    actor = await identity_service(request).authenticate(session_token(request))
    address = body.delivery_recipient
    contact = body.delivery_contact
    recipient = body.invoice_recipient
    draft = DeliveryCompletionDraft(
        expected_version=body.expected_version,
        allow_full_window=body.allow_full_window,
        invoice_recipient=InvoiceRecipientSnapshot(
            recipient_name=recipient.recipient_name,
            street_line_1=recipient.street_line_1,
            postal_code=recipient.postal_code,
            city=recipient.city,
            country_code=recipient.country_code,
            email=recipient.email,
        ),
        delivery_recipient=DeliveryRecipientSnapshot(
            address.recipient_name,
            address.street_line_1,
            address.postal_code,
            address.city,
            address.country_code,
        )
        if address is not None
        else None,
        delivery_window_id=body.delivery_window_id,
        delivery_contact=DeliveryContactSnapshot(
            contact.name, contact.phone, contact.driver_note
        )
        if contact is not None
        else None,
    )
    commitment = await cast(
        DeliveryCompletionService, request.app.state.delivery_completion_service
    ).complete(
        actor,
        action_id,
        commitment_id,
        draft=draft,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return commitment_response(commitment)


@router.post(
    "/api/v1/actions/{action_id}/commitments/{commitment_id}/cancellation",
    operation_id="cancelCommitment",
    response_model=CommitmentCancellationResultResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["commitments"],
)
async def cancel_commitment(
    action_id: UUID,
    commitment_id: UUID,
    request: Request,
    body: CancelCommitmentRequest,
    response: Response,
) -> CommitmentCancellationResultResponse:
    """Cancel an order that is not delivered yet, with a required reason.

    Answers 409 for a stale ``expectedVersion``, a delivered order, a booked
    payment or an order that is already cancelled. An issued, unpaid invoice
    is cancelled with the order (ADR-0009); that needs a fresh login (401
    ``fresh_login_required``).
    """
    actor, fresh = await identity_service(request).authenticate_with_freshness(
        session_token(request)
    )
    result = await order_cancellation_service(request).cancel(
        actor,
        action_id,
        commitment_id,
        request=OrderCancellationRequest(
            expected_version=body.expected_version,
            reason=body.reason,
            note=body.note,
            send_invoice_cancellation=body.send_invoice_cancellation,
            cancel_donation=body.cancel_donation,
        ),
        fresh_login=fresh,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/commitments/{commitment_id}/cancellation"
    )
    return CommitmentCancellationResultResponse(
        commitment=commitment_response(result.commitment),
        cancellation=commitment_cancellation_response(result.cancellation),
        replayed=result.replayed,
    )


def buyer_mail_status_response(status: BuyerMailStatus) -> BuyerMailStatusResponse:
    return BuyerMailStatusResponse(
        kind=status.kind.value,
        state=status.state.value,
        sent_at=status.sent_at,
        reason=status.reason.value if status.reason is not None else None,
        can_resend=status.can_resend,
    )


@router.get(
    "/api/v1/actions/{action_id}/commitments/{commitment_id}/buyer-mails",
    operation_id="listBuyerMails",
    response_model=BuyerMailListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["commitments"],
)
async def list_buyer_mails(
    action_id: UUID,
    commitment_id: UUID,
    request: Request,
    response: Response,
) -> BuyerMailListResponse:
    """The mails to the buyer of one order: one entry per kind that applies.

    The confirmation always; the mail on the delivery day for an order with
    a delivery window, while the action sends it; the cancellation notice
    once the order is cancelled. Managers only. For a draft, `completion`
    says whether completing it now sends the confirmation.
    """
    actor = await identity_service(request).authenticate(session_token(request))
    overview = await buyer_mail_service(request).overview(
        actor, action_id, commitment_id
    )
    response.headers["Cache-Control"] = "private, no-store"
    late = overview.confirmation_on_completion
    return BuyerMailListResponse(
        commitment_id=commitment_id,
        mails=[buyer_mail_status_response(status) for status in overview.statuses],
        completion=(
            BuyerMailCompletionResponse(
                confirmation_due=late is None,
                reason=late.value if late is not None else None,
            )
            if overview.draft
            else None
        ),
    )


@router.post(
    (
        "/api/v1/actions/{action_id}/commitments/{commitment_id}/buyer-mails/"
        "{kind}/resend"
    ),
    operation_id="resendBuyerMail",
    response_model=BuyerMailResendResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["commitments"],
)
async def resend_buyer_mail(
    action_id: UUID,
    commitment_id: UUID,
    kind: BuyerMailKindValue,
    request: Request,
    response: Response,
) -> BuyerMailResendResponse:
    """Send a mail to the buyer, again or for the first time.

    Allowed whenever the mail is due and no job of it waits (`canResend`):
    after it was sent or failed, and when it never went out (never queued,
    or its job ended without a mail). Answers 409 while the mail waits in
    the queue or is not due (no address, switched off, draft; for a
    confirmation also a cancelled or delivered order, a delivery window that
    is over, a completed action; for the delivery-day mail also before the
    delivery day and its send time). The worker applies the limit per
    mailbox. Idempotent per `Idempotency-Key`; `replayed` tells a repeated
    call.
    """
    actor = await identity_service(request).authenticate(session_token(request))
    result, replayed = await buyer_mail_service(request).resend(
        actor,
        action_id,
        commitment_id,
        OrderMailKind(kind),
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return BuyerMailResendResponse(
        **buyer_mail_status_response(result).model_dump(), replayed=replayed
    )
