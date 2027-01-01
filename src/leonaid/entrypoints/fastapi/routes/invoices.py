"""Invoices, payments, cancellation invoices and their delivery."""

from __future__ import annotations

from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response, status

from leonaid.application.invoice_deliveries import (
    InvoiceDelivery,
    InvoiceDeliveryKind,
    InvoiceDeliveryService,
)
from leonaid.application.invoice_settlements import InvoiceSettlementService
from leonaid.application.invoices import (
    InvoiceContext,
    InvoiceList,
    InvoiceRecord,
    InvoiceService,
)
from leonaid.domain.invoice_settlements import (
    InvoiceCancellation,
    PaymentRecord,
    PaymentReversal,
)
from leonaid.domain.invoices import Invoice, InvoiceProfile
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    CancelInvoiceRequest,
    CommitmentInvoiceRecipientResponse,
    InvoiceCancellationResponse,
    InvoiceContextResponse,
    InvoiceCurrencyTotalResponse,
    InvoiceDeliveryResponse,
    InvoiceIssuerResponse,
    InvoiceLineResponse,
    InvoiceListResponse,
    InvoicePaymentDetailsResponse,
    InvoicePaymentResponse,
    InvoicePaymentReversalResponse,
    InvoiceProfileResponse,
    InvoiceRecordResponse,
    InvoiceRefundWithdrawalResponse,
    InvoiceResponse,
    IssueInvoiceRequest,
    RecordInvoicePaymentRequest,
    ReverseInvoicePaymentRequest,
    SettleInvoiceRefundRequest,
    WithdrawInvoiceRefundRequest,
)

router = APIRouter()


def invoice_service(request: Request) -> InvoiceService:
    return cast(InvoiceService, request.app.state.invoice_service)


def invoice_delivery_service(request: Request) -> InvoiceDeliveryService:
    return cast(
        InvoiceDeliveryService,
        request.app.state.invoice_delivery_service,
    )


def invoice_settlement_service(request: Request) -> InvoiceSettlementService:
    return cast(
        InvoiceSettlementService,
        request.app.state.invoice_settlement_service,
    )


def invoice_issuer_response(profile: InvoiceProfile) -> InvoiceIssuerResponse:
    issuer = profile.issuer
    return InvoiceIssuerResponse(
        legal_name=issuer.legal_name,
        street_line_1=issuer.street_line_1,
        postal_code=issuer.postal_code,
        city=issuer.city,
        country_code=issuer.country_code,
        tax_identifier=issuer.tax_identifier,
        email=issuer.email,
    )


def invoice_profile_response(profile: InvoiceProfile) -> InvoiceProfileResponse:
    return InvoiceProfileResponse(
        legal_configuration_version_id=profile.legal_configuration_version_id,
        issuer=invoice_issuer_response(profile),
        payment_details=(
            InvoicePaymentDetailsResponse(
                account_holder=profile.payment_details.account_holder,
                iban=profile.payment_details.iban,
                bic=profile.payment_details.bic,
            )
            if profile.payment_details is not None
            else None
        ),
        tax_treatment=profile.tax_treatment.value,
        tax_rate_basis_points=profile.tax_rate_basis_points,
        tax_note=profile.tax_note,
        next_invoice_number=profile.next_invoice_number,
        payment_terms_days=profile.payment_terms_days,
        confirmed_at=profile.confirmed_at,
        ready_to_issue=profile.ready_to_issue,
    )


def invoice_response(invoice: Invoice) -> InvoiceResponse:
    recipient = invoice.recipient
    issuer = invoice.issuer
    return InvoiceResponse(
        id=invoice.id,
        action_id=invoice.action_id,
        commitment_id=invoice.commitment_id,
        number=invoice.number,
        status=invoice.status.value,
        issued_at=invoice.issued_at,
        service_on=invoice.service_on,
        due_on=invoice.due_on,
        issuer=InvoiceIssuerResponse(
            legal_name=issuer.legal_name,
            street_line_1=issuer.street_line_1,
            postal_code=issuer.postal_code,
            city=issuer.city,
            country_code=issuer.country_code,
            tax_identifier=issuer.tax_identifier,
            email=issuer.email,
        ),
        payment_details=InvoicePaymentDetailsResponse(
            account_holder=invoice.payment_details.account_holder,
            iban=invoice.payment_details.iban,
            bic=invoice.payment_details.bic,
        ),
        recipient=CommitmentInvoiceRecipientResponse(
            recipient_name=recipient.recipient_name,
            street_line_1=recipient.street_line_1,
            postal_code=recipient.postal_code,
            city=recipient.city,
            country_code=recipient.country_code,
            email=recipient.email,
        ),
        lines=[
            InvoiceLineResponse(
                description=line.description,
                quantity=line.quantity,
                unit=line.unit.value,
                unit_price_gross_minor=line.unit_price_gross.amount_minor,
                tax_rate_basis_points=line.tax_rate_basis_points,
                net_minor=line.net.amount_minor,
                tax_minor=line.tax.amount_minor,
                gross_minor=line.gross.amount_minor,
                currency=line.gross.currency,
            )
            for line in invoice.lines
        ],
        tax_treatment=invoice.tax_treatment.value,
        tax_note=invoice.tax_note,
        net_minor=invoice.net.amount_minor,
        tax_minor=invoice.tax.amount_minor,
        gross_minor=invoice.gross.amount_minor,
        currency=invoice.gross.currency,
        payment_reference=invoice.payment_reference,
        approved_by_user_id=invoice.approved_by_user_id,
        replayed=invoice.replayed,
    )


def invoice_context_response(context: InvoiceContext) -> InvoiceContextResponse:
    return InvoiceContextResponse(
        action_id=context.action_id,
        action_name=context.action_name,
        starts_on=context.starts_on,
        ends_on=context.ends_on,
        profile=(
            invoice_profile_response(context.profile)
            if context.profile is not None
            else None
        ),
        may_issue=context.may_issue,
        may_manage_settlements=context.may_manage_settlements,
    )


def invoice_record_response(record: InvoiceRecord) -> InvoiceRecordResponse:
    balance = record.balance
    return InvoiceRecordResponse(
        invoice=invoice_response(record.invoice),
        buyer_display_name=record.buyer_display_name,
        approved_by_display_name=record.approved_by_display_name,
        open_minor=record.open_amount.amount_minor,
        payments=[invoice_payment_response(item) for item in record.payments],
        paid_minor=balance.paid.amount_minor,
        overpaid_minor=balance.overpaid_amount.amount_minor,
        settlement_status=balance.status.value,
        settlement_version=record.settlement_version,
        payment=(
            invoice_payment_response(record.payment)
            if record.payment is not None
            else None
        ),
        cancellation=(
            invoice_cancellation_response(record.cancellation)
            if record.cancellation is not None
            else None
        ),
        deliveries=[
            invoice_delivery_response(delivery) for delivery in record.deliveries
        ],
        cancellation_deliveries=[
            invoice_delivery_response(delivery)
            for delivery in record.cancellation_deliveries
        ],
    )


def invoice_delivery_response(
    delivery: InvoiceDelivery,
) -> InvoiceDeliveryResponse:
    if delivery.invoice_id is None:
        raise RuntimeError("Ein Spendenversand ist kein Rechnungsversand.")
    return InvoiceDeliveryResponse(
        id=delivery.id,
        action_id=delivery.action_id,
        invoice_id=delivery.invoice_id,
        generated_document_id=delivery.generated_document_id,
        recipient_email=delivery.recipient_email,
        subject=delivery.subject,
        status=delivery.status.value,
        message_id=delivery.message_id,
        attempts=delivery.attempts,
        last_error_code=delivery.last_error_code,
        last_error_detail=delivery.last_error_detail,
        requested_at=delivery.requested_at,
        requested_by_display_name=delivery.requested_by_display_name,
        last_retried_at=delivery.last_retried_at,
        last_retried_by_display_name=delivery.last_retried_by_display_name,
        sent_at=delivery.sent_at,
        can_retry=delivery.can_retry,
        kind=cast(Literal["invoice", "invoice_cancellation"], delivery.kind.value),
    )


def invoice_payment_response(payment: PaymentRecord) -> InvoicePaymentResponse:
    return InvoicePaymentResponse(
        id=payment.id,
        action_id=payment.action_id,
        invoice_id=payment.invoice_id,
        amount_minor=payment.amount.amount_minor,
        currency=payment.amount.currency,
        received_on=payment.received_on,
        reference=payment.reference,
        recorded_by_user_id=payment.recorded_by_user_id,
        recorded_by_display_name=payment.recorded_by_display_name,
        recorded_at=payment.recorded_at,
        replayed=payment.replayed,
        note=payment.note,
        reversal=(
            invoice_payment_reversal_response(payment.reversal)
            if payment.reversal is not None
            else None
        ),
    )


def invoice_payment_reversal_response(
    reversal: PaymentReversal,
) -> InvoicePaymentReversalResponse:
    return InvoicePaymentReversalResponse(
        id=reversal.id,
        action_id=reversal.action_id,
        invoice_id=reversal.invoice_id,
        payment_id=reversal.payment_id,
        reason=reversal.reason,
        reversed_by_user_id=reversal.reversed_by_user_id,
        reversed_by_display_name=reversal.reversed_by_display_name,
        reversed_at=reversal.reversed_at,
        replayed=reversal.replayed,
    )


def invoice_cancellation_response(
    cancellation: InvoiceCancellation,
) -> InvoiceCancellationResponse:
    refund = cancellation.refund
    return InvoiceCancellationResponse(
        id=cancellation.id,
        action_id=cancellation.action_id,
        invoice_id=cancellation.invoice_id,
        original_status=cast(
            Literal["issued", "sent", "paid"],
            cancellation.original_status.value,
        ),
        reason=cancellation.reason,
        requested_by_user_id=cancellation.requested_by_user_id,
        requested_by_display_name=cancellation.requested_by_display_name,
        requested_at=cancellation.requested_at,
        replayed=cancellation.replayed,
        number=cancellation.number,
        issued_on=cancellation.issued_on,
        received_minor=(
            cancellation.received.amount_minor
            if cancellation.received is not None
            else 0
        ),
        refund_open=cancellation.refund_open,
        refund_settled_on=refund.settled_on if refund is not None else None,
        refund_note=refund.note if refund is not None else None,
        refund_settled_by_display_name=(
            refund.settled_by_display_name if refund is not None else None
        ),
        refund_settled_at=refund.settled_at if refund is not None else None,
        refund_withdrawals=[
            InvoiceRefundWithdrawalResponse(
                id=item.id,
                settled_on=item.settled_on,
                note=item.note,
                settled_by_display_name=item.settled_by_display_name,
                settled_at=item.settled_at,
                reason=item.reason,
                withdrawn_by_display_name=item.withdrawn_by_display_name,
                withdrawn_at=item.withdrawn_at,
            )
            for item in cancellation.refund_withdrawals
        ],
    )


def invoice_list_response(value: InvoiceList) -> InvoiceListResponse:
    return InvoiceListResponse(
        action_id=value.action_id,
        items=[invoice_record_response(record) for record in value.records],
        currency_totals=[
            InvoiceCurrencyTotalResponse(
                currency=item.currency,
                gross_minor=item.gross_total.amount_minor,
                open_minor=item.open_total.amount_minor,
            )
            for item in value.currency_totals
        ],
    )


@router.get(
    "/api/v1/actions/{action_id}/invoice-context",
    operation_id="getInvoiceContext",
    response_model=InvoiceContextResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["invoices"],
)
async def get_invoice_context(
    action_id: UUID,
    request: Request,
    response: Response,
) -> InvoiceContextResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    context = await invoice_service(request).context(actor, action_id)
    response.headers["Cache-Control"] = "no-store"
    return invoice_context_response(context)


@router.get(
    "/api/v1/actions/{action_id}/invoices",
    operation_id="listInvoices",
    response_model=InvoiceListResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["invoices"],
)
async def list_invoices(
    action_id: UUID,
    request: Request,
    response: Response,
) -> InvoiceListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    invoices = await invoice_service(request).list_for_action(actor, action_id)
    response.headers["Cache-Control"] = "no-store"
    return invoice_list_response(invoices)


@router.post(
    "/api/v1/actions/{action_id}/commitments/{commitment_id}/invoice",
    operation_id="issueInvoice",
    response_model=InvoiceResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def issue_invoice(
    action_id: UUID,
    commitment_id: UUID,
    request: Request,
    body: IssueInvoiceRequest,
    response: Response,
) -> InvoiceResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    invoice = await invoice_service(request).issue(
        actor,
        action_id,
        commitment_id,
        service_on=body.service_on,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"/api/v1/actions/{action_id}/invoices/{invoice.id}"
    return invoice_response(invoice)


@router.post(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/payments",
    operation_id="recordInvoicePayment",
    response_model=InvoicePaymentResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def record_invoice_payment(
    action_id: UUID,
    invoice_id: UUID,
    request: Request,
    body: RecordInvoicePaymentRequest,
    response: Response,
) -> InvoicePaymentResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    payment = await invoice_settlement_service(request).record_payment(
        actor,
        action_id,
        invoice_id,
        amount_minor=body.amount_minor,
        currency=body.currency,
        received_on=body.received_on,
        reference=body.reference,
        note=body.note,
        expected_version=body.expected_settlement_version,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/invoices/{invoice_id}/payments/{payment.id}"
    )
    return invoice_payment_response(payment)


@router.post(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/payments/{payment_id}/reversal",
    operation_id="reverseInvoicePayment",
    response_model=InvoicePaymentReversalResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def reverse_invoice_payment(
    action_id: UUID,
    invoice_id: UUID,
    payment_id: UUID,
    request: Request,
    body: ReverseInvoicePaymentRequest,
    response: Response,
) -> InvoicePaymentReversalResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    reversal = await invoice_settlement_service(request).reverse_payment(
        actor,
        action_id,
        invoice_id,
        payment_id,
        reason=body.reason,
        expected_version=body.expected_settlement_version,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/invoices/{invoice_id}/payments/"
        f"{payment_id}/reversal"
    )
    return invoice_payment_reversal_response(reversal)


@router.post(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation",
    operation_id="cancelInvoice",
    response_model=InvoiceCancellationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def cancel_invoice(
    action_id: UUID,
    invoice_id: UUID,
    request: Request,
    body: CancelInvoiceRequest,
    response: Response,
) -> InvoiceCancellationResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    cancellation = await invoice_settlement_service(request).cancel(
        actor,
        action_id,
        invoice_id,
        reason=body.reason,
        send_document=body.send_cancellation,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation"
    )
    return invoice_cancellation_response(cancellation)


@router.post(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation/document",
    operation_id="issueInvoiceCancellationDocument",
    response_model=InvoiceCancellationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def issue_invoice_cancellation_document(
    action_id: UUID,
    invoice_id: UUID,
    request: Request,
    response: Response,
) -> InvoiceCancellationResponse:
    """Issue the cancellation invoice of an invoice cancelled before it existed.

    Cancelling an invoice issues its cancellation invoice in the same step.
    This is for older cancellations only; it answers 409
    ``invoice_cancellation_document_exists`` when the document exists.
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    cancellation = await invoice_settlement_service(
        request
    ).issue_cancellation_document(
        actor,
        action_id,
        invoice_id,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation"
    )
    return invoice_cancellation_response(cancellation)


@router.post(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation/refund",
    operation_id="settleInvoiceCancellationRefund",
    response_model=InvoiceCancellationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def settle_invoice_cancellation_refund(
    action_id: UUID,
    invoice_id: UUID,
    request: Request,
    body: SettleInvoiceRefundRequest,
    response: Response,
) -> InvoiceCancellationResponse:
    """Record that the money received for a cancelled invoice went back.

    LeonAid books no refund; this closes the reminder "Erstattung offen".
    A finance record like a payment reversal, with the same gate: fresh login
    and ``Idempotency-Key``. The same key again returns the stored marker
    (``replayed``); another command on a settled refund answers 409
    ``invoice_refund_already_settled``.
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    cancellation = await invoice_settlement_service(request).settle_refund(
        actor,
        action_id,
        invoice_id,
        settled_on=body.settled_on,
        note=body.note,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return invoice_cancellation_response(cancellation)


@router.post(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation/refund/withdrawal",
    operation_id="withdrawInvoiceCancellationRefund",
    response_model=InvoiceCancellationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def withdraw_invoice_cancellation_refund(
    action_id: UUID,
    invoice_id: UUID,
    request: Request,
    body: WithdrawInvoiceRefundRequest,
    response: Response,
) -> InvoiceCancellationResponse:
    """Take "Erstattung erledigt" back; the refund is open again.

    Same gate as recording it: fresh login and ``Idempotency-Key``. The
    answer lists the withdrawn marker with who set it and who withdrew it.
    409 ``invoice_refund_not_settled`` without a marker.
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    cancellation = await invoice_settlement_service(request).withdraw_refund(
        actor,
        action_id,
        invoice_id,
        reason=body.reason,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return invoice_cancellation_response(cancellation)


@router.post(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation/deliveries",
    operation_id="sendInvoiceCancellation",
    response_model=InvoiceDeliveryResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def send_invoice_cancellation(
    action_id: UUID,
    invoice_id: UUID,
    request: Request,
    response: Response,
) -> InvoiceDeliveryResponse:
    """Send the cancellation invoice to the invoice's recipient by mail."""
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    delivery = await invoice_delivery_service(request).send_cancellation(
        actor,
        action_id,
        invoice_id,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation/"
        f"deliveries/{delivery.id}"
    )
    return invoice_delivery_response(delivery)


@router.post(
    (
        "/api/v1/actions/{action_id}/invoices/{invoice_id}/cancellation/"
        "deliveries/{delivery_id}/retry"
    ),
    operation_id="retryInvoiceCancellationDelivery",
    response_model=InvoiceDeliveryResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["invoices"],
)
async def retry_invoice_cancellation_delivery(
    action_id: UUID,
    invoice_id: UUID,
    delivery_id: UUID,
    request: Request,
    response: Response,
) -> InvoiceDeliveryResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    delivery = await invoice_delivery_service(request).retry(
        actor,
        action_id,
        invoice_id,
        delivery_id,
        request_id=request_id(request),
        kind=InvoiceDeliveryKind.INVOICE_CANCELLATION,
    )
    response.headers["Cache-Control"] = "no-store"
    return invoice_delivery_response(delivery)


@router.post(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/deliveries",
    operation_id="sendInvoice",
    response_model=InvoiceDeliveryResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["invoices"],
)
async def send_invoice(
    action_id: UUID,
    invoice_id: UUID,
    request: Request,
    response: Response,
) -> InvoiceDeliveryResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    delivery = await invoice_delivery_service(request).send(
        actor,
        action_id,
        invoice_id,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/invoices/{invoice_id}/deliveries/{delivery.id}"
    )
    return invoice_delivery_response(delivery)


@router.post(
    (
        "/api/v1/actions/{action_id}/invoices/{invoice_id}/deliveries/"
        "{delivery_id}/retry"
    ),
    operation_id="retryInvoiceDelivery",
    response_model=InvoiceDeliveryResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["invoices"],
)
async def retry_invoice_delivery(
    action_id: UUID,
    invoice_id: UUID,
    delivery_id: UUID,
    request: Request,
    response: Response,
) -> InvoiceDeliveryResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    delivery = await invoice_delivery_service(request).retry(
        actor,
        action_id,
        invoice_id,
        delivery_id,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return invoice_delivery_response(delivery)
