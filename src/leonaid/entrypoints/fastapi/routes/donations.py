"""Donations, pledges and donation receipts."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from fastapi import APIRouter, Request, Response, status

from leonaid.application.donation_receipts import DonationReceiptService
from leonaid.application.donations import (
    DonationDraft,
    DonationReceiptRecord,
    DonationRecord,
    DonationService,
)
from leonaid.application.invoice_deliveries import InvoiceDelivery
from leonaid.domain.commitments import Money
from leonaid.domain.donation_receipts import ReceiptVoidEvidence
from leonaid.domain.donations import DonationStatus, DonorPartyKind, DonorSnapshot
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    CreateDonationRequest,
    DonationCancellationResponse,
    DonationDeliveryResponse,
    DonationDonorResponse,
    DonationListResponse,
    DonationPaymentResponse,
    DonationPaymentWithdrawalResponse,
    DonationPledgeDocumentResponse,
    DonationReasonRequest,
    DonationReceiptResponse,
    DonationReceiptVoidResponse,
    DonationResponse,
    RecordDonationPaymentRequest,
    VoidDonationReceiptRequest,
)

router = APIRouter()


def donation_service(request: Request) -> DonationService:
    return cast(DonationService, request.app.state.donation_service)


def donation_delivery_response(
    delivery: InvoiceDelivery, *, document_current: bool = True
) -> DonationDeliveryResponse:
    """``document_current``: the document may still go out (an unpaid pledge,
    a valid receipt). A failed mail of any other cannot be started again."""

    if delivery.donation_id is None:
        raise RuntimeError("Ein Rechnungsversand ist kein Spendenversand.")
    return DonationDeliveryResponse(
        id=delivery.id,
        donation_id=delivery.donation_id,
        generated_document_id=delivery.generated_document_id,
        recipient_email=delivery.recipient_email,
        subject=delivery.subject,
        status=delivery.status.value,
        attempts=delivery.attempts,
        last_error_code=delivery.last_error_code,
        last_error_detail=delivery.last_error_detail,
        requested_at=delivery.requested_at,
        sent_at=delivery.sent_at,
        can_retry=delivery.can_retry and document_current,
    )


def donation_receipt_service(request: Request) -> DonationReceiptService:
    return cast(DonationReceiptService, request.app.state.donation_receipt_service)


def donation_receipt_response(item: DonationReceiptRecord) -> DonationReceiptResponse:
    receipt = item.receipt
    document = item.document
    return DonationReceiptResponse(
        id=receipt.id,
        number=receipt.number,
        issued_on=receipt.document.issued_on,
        issued_at=receipt.document.issued_at,
        issued_by_display_name=receipt.issued_by_display_name,
        amount_minor=receipt.document.amount.amount_minor,
        received_on=receipt.document.received_on,
        signing=receipt.document.body.signing.value,
        void=(
            DonationReceiptVoidResponse(
                reason=receipt.void.reason,
                evidence=receipt.void.evidence.value,
                voided_by_display_name=receipt.void.voided_by_display_name,
                voided_at=receipt.void.voided_at,
            )
            if receipt.void is not None
            else None
        ),
        document=DonationPledgeDocumentResponse(
            id=document.id,
            status=document.status.value,
            version=document.version,
            filename=document.filename,
            size_bytes=document.size_bytes,
            created_at=document.created_at,
            available_at=document.available_at,
        ),
        deliveries=[
            donation_delivery_response(entry, document_current=receipt.valid)
            for entry in item.deliveries
        ],
    )


def donation_response(record: DonationRecord) -> DonationResponse:
    donation = record.donation
    donor = donation.donor
    document = record.pledge_document
    return DonationResponse(
        id=donation.id,
        action_id=donation.action_id,
        number=donation.number,
        donor=DonationDonorResponse(
            name=donor.name,
            street_line_1=donor.street_line_1,
            postal_code=donor.postal_code,
            city=donor.city,
            country_code=donor.country_code,
            email=donor.email,
            party_kind=donor.party_kind.value if donor.party_kind else None,
            twenty_id=donor.twenty_id,
        ),
        pledged_minor=donation.pledged.amount_minor,
        currency=donation.pledged.currency,
        source=donation.source.value,
        status=donation.status.value,
        commitment_id=donation.commitment_id,
        note=donation.note,
        pledged_at=donation.pledged_at,
        created_by_display_name=donation.created_by_display_name,
        payment=(
            DonationPaymentResponse(
                amount_minor=donation.payment.amount.amount_minor,
                received_on=donation.payment.received_on,
                note=donation.payment.note,
                recorded_by_display_name=donation.payment.recorded_by_display_name,
                recorded_at=donation.payment.recorded_at,
            )
            if donation.payment is not None
            else None
        ),
        payment_withdrawals=[
            DonationPaymentWithdrawalResponse(
                id=item.id,
                amount_minor=item.amount.amount_minor,
                received_on=item.received_on,
                note=item.note,
                recorded_by_display_name=item.recorded_by_display_name,
                recorded_at=item.recorded_at,
                reason=item.reason,
                withdrawn_by_display_name=item.withdrawn_by_display_name,
                withdrawn_at=item.withdrawn_at,
            )
            for item in donation.payment_withdrawals
        ],
        cancellation=(
            DonationCancellationResponse(
                reason=donation.cancellation.reason,
                cancelled_by_display_name=(
                    donation.cancellation.cancelled_by_display_name
                ),
                cancelled_at=donation.cancellation.cancelled_at,
            )
            if donation.cancellation is not None
            else None
        ),
        pledge_document=DonationPledgeDocumentResponse(
            id=document.id,
            status=document.status.value,
            version=document.version,
            filename=document.filename,
            size_bytes=document.size_bytes,
            created_at=document.created_at,
            available_at=document.available_at,
        ),
        pledge_deliveries=[
            donation_delivery_response(
                item, document_current=donation.status is DonationStatus.PLEDGED
            )
            for item in record.pledge_deliveries
        ],
        receipts=[donation_receipt_response(item) for item in record.receipts],
        replayed=donation.replayed,
    )


@router.get(
    "/api/v1/actions/{action_id}/donations",
    operation_id="listDonations",
    response_model=DonationListResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["donations"],
)
async def list_donations(
    action_id: UUID, request: Request, response: Response
) -> DonationListResponse:
    """The donations of an action with the `donations` capability.

    Read as invoices. `receivingBodyName` is null while the legal
    configuration has no part "Spenden"; no donation can be recorded then.
    """
    actor = await identity_service(request).authenticate(session_token(request))
    listing = await donation_service(request).list_for_action(actor, action_id)
    response.headers["Cache-Control"] = "no-store"
    return DonationListResponse(
        action_id=listing.action_id,
        action_name=listing.action_name,
        items=[donation_response(record) for record in listing.records],
        receiving_body_name=listing.receiving_body_name,
        may_manage=listing.may_manage,
        may_send=listing.may_send,
        donor_search=listing.donor_search,
        receipt_signing=(
            listing.receipt_signing.value if listing.receipt_signing else None
        ),
        receipt_notice_valid_until=listing.receipt_notice_valid_until,
        received_total_minor=listing.received_total.amount_minor,
        pledged_open_total_minor=listing.pledged_open_total.amount_minor,
        currency="EUR",
    )


@router.post(
    "/api/v1/actions/{action_id}/donations",
    operation_id="createDonation",
    response_model=DonationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["donations"],
)
async def create_donation(
    action_id: UUID,
    request: Request,
    body: CreateDonationRequest,
    response: Response,
) -> DonationResponse:
    """Record a donation. It gets its number and its pledge document at once.

    409 `donation_receiving_body_missing` without the part "Spenden" in the
    active legal configuration, 409 `donation_capability_disabled` without
    the capability.
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    record = await donation_service(request).create(
        actor,
        action_id,
        draft=DonationDraft(
            donor=DonorSnapshot(
                name=body.donor.name,
                street_line_1=body.donor.street_line_1,
                postal_code=body.donor.postal_code,
                city=body.donor.city,
                country_code=body.donor.country_code,
                email=body.donor.email,
                party_kind=(
                    DonorPartyKind(body.donor.party_kind)
                    if body.donor.party_kind is not None
                    else None
                ),
                twenty_id=body.donor.twenty_id,
            ),
            pledged=Money(body.pledged_minor, "EUR"),
            note=body.note,
        ),
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_response(record)


@router.post(
    "/api/v1/actions/{action_id}/donations/{donation_id}/payment",
    operation_id="recordDonationPayment",
    response_model=DonationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["donations"],
)
async def record_donation_payment(
    action_id: UUID,
    donation_id: UUID,
    request: Request,
    body: RecordDonationPaymentRequest,
    response: Response,
) -> DonationResponse:
    """Record the one payment of a donation: what arrived, and when.

    The amount may differ from the pledge. Same gate as recording an invoice
    payment: fresh login and `Idempotency-Key`.
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    record = await donation_service(request).record_payment(
        actor,
        action_id,
        donation_id,
        amount_minor=body.amount_minor,
        received_on=body.received_on,
        note=body.note,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_response(record)


@router.post(
    "/api/v1/actions/{action_id}/donations/{donation_id}/payment/withdrawal",
    operation_id="withdrawDonationPayment",
    response_model=DonationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["donations"],
)
async def withdraw_donation_payment(
    action_id: UUID,
    donation_id: UUID,
    request: Request,
    body: DonationReasonRequest,
    response: Response,
) -> DonationResponse:
    """Take the payment back, with a reason; the donation is pledged again."""
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    record = await donation_service(request).withdraw_payment(
        actor,
        action_id,
        donation_id,
        reason=body.reason,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_response(record)


@router.post(
    "/api/v1/actions/{action_id}/donations/{donation_id}/cancellation",
    operation_id="cancelDonation",
    response_model=DonationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["donations"],
)
async def cancel_donation(
    action_id: UUID,
    donation_id: UUID,
    request: Request,
    body: DonationReasonRequest,
    response: Response,
) -> DonationResponse:
    """Cancel an unpaid donation. 409 `donation_paid` for a paid one."""
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    record = await donation_service(request).cancel(
        actor,
        action_id,
        donation_id,
        reason=body.reason,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_response(record)


@router.post(
    "/api/v1/actions/{action_id}/donations/{donation_id}/receipts",
    operation_id="issueDonationReceipt",
    response_model=DonationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["donations"],
)
async def issue_donation_receipt(
    action_id: UUID, donation_id: UUID, request: Request, response: Response
) -> DonationResponse:
    """Issue the donation receipt ("Zuwendungsbestätigung") of a paid donation.

    It confirms the amount and the day that arrived. One valid receipt per
    donation: 422 `donation_receipt_already_issued`. 409
    `donation_receipt_requires_payment` for an unpaid donation, 409
    `donation_receipt_notice_expired` when the notice of the receiving body
    is too old (§ 63 Abs. 5 AO).
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    record = await donation_receipt_service(request).issue(
        actor,
        action_id,
        donation_id,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_response(record)


@router.post(
    ("/api/v1/actions/{action_id}/donations/{donation_id}/receipts/{receipt_id}/void"),
    operation_id="voidDonationReceipt",
    response_model=DonationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["donations"],
)
async def void_donation_receipt(
    action_id: UUID,
    donation_id: UUID,
    receipt_id: UUID,
    request: Request,
    body: VoidDonationReceiptRequest,
    response: Response,
) -> DonationResponse:
    """Declare a receipt void, with a reason and with what happened to the
    donor's paper. The receipt and its PDF stay stored; a new receipt can be
    issued afterwards."""
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    record = await donation_receipt_service(request).void(
        actor,
        action_id,
        donation_id,
        receipt_id,
        reason=body.reason,
        evidence=ReceiptVoidEvidence(body.evidence),
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_response(record)


@router.post(
    (
        "/api/v1/actions/{action_id}/donations/{donation_id}/receipts/"
        "{receipt_id}/deliveries"
    ),
    operation_id="sendDonationReceipt",
    response_model=DonationDeliveryResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["donations"],
)
async def send_donation_receipt(
    action_id: UUID,
    donation_id: UUID,
    receipt_id: UUID,
    request: Request,
    response: Response,
) -> DonationDeliveryResponse:
    """Send a valid receipt to the donor by mail (action manager).

    Only a receipt made by the machine procedure: 409
    `donation_receipt_signed_by_hand` otherwise. A failed delivery is
    started again with `retryDonationPledgeDelivery`, which serves every
    delivery of a donation.
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    delivery = await donation_receipt_service(request).send(
        actor,
        action_id,
        donation_id,
        receipt_id,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_delivery_response(delivery)


@router.post(
    "/api/v1/actions/{action_id}/donations/{donation_id}/pledge/deliveries",
    operation_id="sendDonationPledge",
    response_model=DonationDeliveryResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["donations"],
)
async def send_donation_pledge(
    action_id: UUID, donation_id: UUID, request: Request, response: Response
) -> DonationDeliveryResponse:
    """Send the donation pledge to the donor by mail (action manager)."""
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    delivery = await donation_service(request).send_pledge(
        actor,
        action_id,
        donation_id,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_delivery_response(delivery)


@router.post(
    (
        "/api/v1/actions/{action_id}/donations/{donation_id}/pledge/deliveries/"
        "{delivery_id}/retry"
    ),
    operation_id="retryDonationPledgeDelivery",
    response_model=DonationDeliveryResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["donations"],
)
async def retry_donation_pledge_delivery(
    action_id: UUID,
    donation_id: UUID,
    delivery_id: UUID,
    request: Request,
    response: Response,
) -> DonationDeliveryResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    delivery = await donation_service(request).retry_pledge_delivery(
        actor,
        action_id,
        donation_id,
        delivery_id,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return donation_delivery_response(delivery)
