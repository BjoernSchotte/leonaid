"""Privacy requests: lookup, export, consent and erasure."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Request, Response

from leonaid.application.privacy import OPEN_LEGAL_DECISIONS, PrivacyService
from leonaid.domain.privacy import ConsentRecord, PrivacySubjectReport
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    PrivacyConsentResponse,
    PrivacyErasureRequest,
    PrivacyErasureResponse,
    PrivacyOrderDeliveryResponse,
    PrivacyReferenceResponse,
    PrivacyRetentionResponse,
    PrivacySubjectReportResponse,
    PrivacySubjectRequest,
    PrivacySuppressionResponse,
    RevokePrivacyConsentRequest,
)

router = APIRouter()


def privacy_service(request: Request) -> PrivacyService:
    return cast(PrivacyService, request.app.state.privacy_service)


def privacy_consent_response(item: ConsentRecord) -> PrivacyConsentResponse:
    return PrivacyConsentResponse(
        id=item.id,
        action_id=item.action_id,
        commitment_id=item.commitment_id,
        purpose=item.purpose.value,
        channel=item.channel.value,
        text_version=item.text_version,
        source=item.source,
        evidence_kind=item.evidence_kind.value,
        legal_basis_status=item.legal_basis_status.value,
        granted_at=item.granted_at,
        revoked_at=item.revoked_at,
        legal_basis=item.legal_basis,
        legal_configuration_version=item.legal_configuration_version,
    )


def privacy_report_response(
    report: PrivacySubjectReport,
) -> PrivacySubjectReportResponse:
    references = (
        *report.commitments,
        *report.invoices,
        *report.documents,
        *report.assignments,
        *report.activities,
        *report.module_references,
    )
    return PrivacySubjectReportResponse(
        found=report.found,
        subject_email=report.normalized_recipient,
        crm_deletion_status="pending_manual_review",
        retention=PrivacyRetentionResponse.model_validate(report.retention),
        consents=[privacy_consent_response(item) for item in report.consents],
        suppressions=[
            PrivacySuppressionResponse(
                id=item.id,
                channel=item.channel.value,
                purpose=item.purpose.value,
                reason=item.reason,
                suppressed_at=item.suppressed_at,
            )
            for item in report.suppressions
        ],
        references=[
            PrivacyReferenceResponse.model_validate(item) for item in references
        ],
        order_deliveries=[
            PrivacyOrderDeliveryResponse.model_validate(item)
            for item in report.order_deliveries
        ],
        open_legal_decisions=list(OPEN_LEGAL_DECISIONS),
        generated_at=datetime.now(timezone.utc),
    )


@router.post(
    "/api/v1/admin/privacy/lookup",
    operation_id="lookupPrivacySubject",
    response_model=PrivacySubjectReportResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["privacy"],
)
async def lookup_privacy_subject(
    body: PrivacySubjectRequest,
    request: Request,
    response: Response,
) -> PrivacySubjectReportResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    report = await privacy_service(request).lookup(actor, email=body.email)
    response.headers["Cache-Control"] = "no-store"
    return privacy_report_response(report)


@router.post(
    "/api/v1/admin/privacy/exports",
    operation_id="exportPrivacySubject",
    response_model=PrivacySubjectReportResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["privacy"],
)
async def export_privacy_subject(
    body: PrivacySubjectRequest,
    request: Request,
    response: Response,
) -> PrivacySubjectReportResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    report = await privacy_service(request).export(actor, email=body.email)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Disposition"] = (
        'attachment; filename="leonaid-datenauskunft.json"'
    )
    return privacy_report_response(report)


@router.post(
    "/api/v1/admin/privacy/consents/{consent_id}/revoke",
    operation_id="revokePrivacyConsent",
    response_model=PrivacyConsentResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["privacy"],
)
async def revoke_privacy_consent(
    consent_id: UUID,
    body: RevokePrivacyConsentRequest,
    request: Request,
    response: Response,
) -> PrivacyConsentResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    item = await privacy_service(request).revoke(
        actor,
        consent_id=consent_id,
        reason=body.reason,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return privacy_consent_response(item)


@router.post(
    "/api/v1/admin/privacy/orders/{commitment_id}/photo-consent/revoke",
    operation_id="revokePrivacyPhotoConsent",
    status_code=204,
    response_class=Response,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["privacy"],
)
async def revoke_privacy_photo_consent(
    commitment_id: UUID,
    body: RevokePrivacyConsentRequest,
    request: Request,
) -> Response:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    await privacy_service(request).revoke_photo_consent(
        actor,
        commitment_id=commitment_id,
        reason=body.reason,
        request_id=request_id(request),
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post(
    "/api/v1/admin/privacy/erasures",
    operation_id="erasePrivacySubject",
    response_model=PrivacyErasureResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["privacy"],
)
async def erase_privacy_subject(
    body: PrivacyErasureRequest,
    request: Request,
    response: Response,
) -> PrivacyErasureResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await privacy_service(request).erase(
        actor,
        email=body.email,
        confirmation=body.confirmation,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return PrivacyErasureResponse(
        case_id=result.case_id,
        subject_hash=result.subject_hash,
        status=result.status.value,
        retention=PrivacyRetentionResponse.model_validate(result.retention),
        anonymized_commitments=result.anonymized_commitments,
        cleared_activity_notes=result.cleared_activity_notes,
        cleared_reminders=result.cleared_reminders,
        revoked_consents=result.revoked_consents,
        retained_invoice_ids=list(result.retained_invoice_ids),
        retained_document_ids=list(result.retained_document_ids),
        retention_reasons=list(result.retention_reasons),
        open_decisions=list(result.open_decisions),
        completed_at=result.completed_at,
    )
