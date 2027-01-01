"""Legal configuration: drafts, approval, activation and logos."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from fastapi import APIRouter, File, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError

from leonaid.application.document_logos import DocumentLogoService
from leonaid.domain.document_logos import DocumentLogo, MAX_LOGO_BYTES
from leonaid.domain.donations import ExemptionNoticeKind, ReceiptSigning, ReceivingBody
from leonaid.domain.invoices import InvoiceIssuerSnapshot, TaxTreatment
from leonaid.domain.legal_configuration import (
    EInvoiceDecision,
    LegalConfigurationDraft,
    LegalConfigurationState,
    LegalConfigurationVersion,
    LegalForm,
    RetentionSchedule,
)
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    legal_configuration_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    ActivateLegalConfigurationRequest,
    ApproveLegalConfigurationRequest,
    DocumentLogoReference,
    LegalConfigurationApprovalResponse,
    LegalConfigurationStateResponse,
    LegalConfigurationValuesResponse,
    LegalConfigurationVersionResponse,
    LegalIssuerResponse,
    LegalRetentionResponse,
    ReceivingBodyResponse,
    SaveLegalConfigurationDraftRequest,
)

router = APIRouter()


def legal_configuration_version_response(
    item: LegalConfigurationVersion,
    *,
    production: bool,
) -> LegalConfigurationVersionResponse:
    values = item.configuration
    return LegalConfigurationVersionResponse(
        id=item.id,
        version=item.version,
        values=LegalConfigurationValuesResponse(
            issuer=LegalIssuerResponse.model_validate(values.issuer),
            bank_account_holder=values.bank_account_holder,
            iban=values.iban,
            bic=values.bic,
            tax_treatment=values.tax_treatment.value,
            tax_rate_basis_points=values.tax_rate_basis_points,
            tax_note=values.tax_note,
            number_prefix=values.number_prefix,
            number_width=values.number_width,
            payment_terms_days=values.payment_terms_days,
            public_order_legal_basis=values.public_order_legal_basis,
            public_order_notice_text=values.public_order_notice_text,
            consent_text_version=values.consent_text_version,
            privacy_contact_email=values.privacy_contact_email,
            retention=LegalRetentionResponse.model_validate(values.retention),
            e_invoice_decision=values.e_invoice_decision.value,
            tax_evidence_id=values.tax_evidence_id,
            privacy_evidence_id=values.privacy_evidence_id,
            e_invoice_evidence_id=values.e_invoice_evidence_id,
            activation_blockers=list(values.activation_blockers(production=production)),
            activation_warnings=list(values.activation_warnings(production=production)),
            legal_form=(
                values.legal_form.value if values.legal_form is not None else None
            ),
            imprint_representatives=values.imprint_representatives,
            imprint_phone=values.imprint_phone,
            imprint_email=values.imprint_email,
            imprint_register_court=values.imprint_register_court,
            imprint_register_number=values.imprint_register_number,
            imprint_vat_id=values.imprint_vat_id,
            imprint_content_responsible_name=values.imprint_content_responsible_name,
            imprint_content_responsible_address=(
                values.imprint_content_responsible_address
            ),
            privacy_policy_text=values.privacy_policy_text,
            member_privacy_notice_text=values.member_privacy_notice_text,
            donations=(
                ReceivingBodyResponse.model_validate(
                    {
                        name: getattr(values.donations, name)
                        for name in ReceivingBodyResponse.model_fields
                    }
                )
                if values.donations is not None
                else None
            ),
        ),
        created_by_user_id=item.created_by_user_id,
        created_by_display_name=item.created_by_display_name,
        created_at=item.created_at,
    )


def legal_configuration_state_response(
    state: LegalConfigurationState,
    *,
    production: bool,
) -> LegalConfigurationStateResponse:
    return LegalConfigurationStateResponse(
        revision=state.revision,
        production=production,
        draft=(
            legal_configuration_version_response(
                state.draft,
                production=production,
            )
            if state.draft is not None
            else None
        ),
        active=(
            legal_configuration_version_response(
                state.active,
                production=production,
            )
            if state.active is not None
            else None
        ),
        draft_approval=(
            LegalConfigurationApprovalResponse(
                approved_by_user_id=state.draft_approval.approved_by_user_id,
                approved_by_display_name=(
                    state.draft_approval.approved_by_display_name
                ),
                evidence_id=state.draft_approval.evidence_id,
                approved_at=state.draft_approval.approved_at,
            )
            if state.draft_approval is not None
            else None
        ),
    )


@router.get(
    "/api/v1/admin/legal/configuration",
    operation_id="getLegalConfiguration",
    response_model=LegalConfigurationStateResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["legal-configuration"],
)
async def get_legal_configuration(
    request: Request,
    response: Response,
) -> LegalConfigurationStateResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    service = legal_configuration_service(request)
    state = await service.state(actor)
    response.headers["Cache-Control"] = "no-store"
    return legal_configuration_state_response(
        state,
        production=service.production,
    )


@router.put(
    "/api/v1/admin/legal/configuration/draft",
    operation_id="saveLegalConfigurationDraft",
    response_model=LegalConfigurationStateResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["legal-configuration"],
)
async def save_legal_configuration_draft(
    body: SaveLegalConfigurationDraftRequest,
    request: Request,
    response: Response,
) -> LegalConfigurationStateResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    issuer = body.issuer
    service = legal_configuration_service(request)
    state = await service.save_draft(
        actor,
        configuration=LegalConfigurationDraft(
            issuer=InvoiceIssuerSnapshot(
                legal_name=issuer.legal_name,
                street_line_1=issuer.street_line_1,
                postal_code=issuer.postal_code,
                city=issuer.city,
                country_code=issuer.country_code,
                tax_identifier=issuer.tax_identifier,
                email=issuer.email,
                logo=document_logo(issuer.logo),
            ),
            bank_account_holder=body.bank_account_holder,
            iban=body.iban,
            bic=body.bic,
            tax_treatment=TaxTreatment(body.tax_treatment),
            tax_rate_basis_points=body.tax_rate_basis_points,
            tax_note=body.tax_note,
            number_prefix=body.number_prefix,
            number_width=body.number_width,
            payment_terms_days=body.payment_terms_days,
            public_order_legal_basis=body.public_order_legal_basis,
            public_order_notice_text=body.public_order_notice_text,
            consent_text_version=body.consent_text_version,
            privacy_contact_email=body.privacy_contact_email,
            retention=RetentionSchedule(
                invoice_days=body.retention.invoice_days,
                commitment_days=body.retention.commitment_days,
                contact_days=body.retention.contact_days,
                consent_evidence_days=body.retention.consent_evidence_days,
                audit_days=body.retention.audit_days,
            ),
            e_invoice_decision=EInvoiceDecision(body.e_invoice_decision),
            tax_evidence_id=body.tax_evidence_id,
            privacy_evidence_id=body.privacy_evidence_id,
            e_invoice_evidence_id=body.e_invoice_evidence_id,
            legal_form=(
                LegalForm(body.legal_form) if body.legal_form is not None else None
            ),
            imprint_representatives=body.imprint_representatives,
            imprint_phone=body.imprint_phone,
            imprint_email=body.imprint_email,
            imprint_register_court=body.imprint_register_court,
            imprint_register_number=body.imprint_register_number,
            imprint_vat_id=body.imprint_vat_id,
            imprint_content_responsible_name=body.imprint_content_responsible_name,
            imprint_content_responsible_address=(
                body.imprint_content_responsible_address
            ),
            privacy_policy_text=body.privacy_policy_text,
            member_privacy_notice_text=body.member_privacy_notice_text,
            donations=(
                ReceivingBody(
                    **{
                        **body.donations.model_dump(exclude={"logo"}),
                        "notice_kind": ExemptionNoticeKind(body.donations.notice_kind),
                        "signing": ReceiptSigning(body.donations.signing),
                        "logo": document_logo(body.donations.logo),
                    }
                )
                if body.donations is not None
                else None
            ),
        ),
        expected_revision=body.expected_revision,
        request_id=request_id(request),
        omitted_fields=omitted_draft_fields(body),
    )
    response.headers["Cache-Control"] = "no-store"
    return legal_configuration_state_response(
        state,
        production=service.production,
    )


def omitted_draft_fields(body: SaveLegalConfigurationDraftRequest) -> frozenset[str]:
    """The request fields the client did not send, nested ones as
    ``issuer.logo``, ``donations.logo`` and ``donations.legal_name_addition``.
    An explicit null is sent, not omitted."""

    omitted = set(type(body).model_fields.keys() - body.model_fields_set)
    if "logo" not in body.issuer.model_fields_set:
        omitted.add("issuer.logo")
    if body.donations is not None:
        omitted.update(
            f"donations.{name}"
            for name in ("logo", "legal_name_addition")
            if name not in body.donations.model_fields_set
        )
    return frozenset(omitted)


def document_logo(reference: DocumentLogoReference | None) -> DocumentLogo | None:
    if reference is None:
        return None
    return DocumentLogo(
        sha256=reference.sha256,
        media_type=reference.media_type,
        width=reference.width,
        height=reference.height,
        size_bytes=reference.size_bytes,
    )


def document_logo_service(request: Request) -> DocumentLogoService:
    return cast(DocumentLogoService, request.app.state.document_logo_service)


@router.post(
    "/api/v1/admin/legal/logos",
    operation_id="uploadLegalLogo",
    response_model=DocumentLogoReference,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["legal-configuration"],
)
async def upload_legal_logo(
    request: Request,
    response: Response,
    file: UploadFile = File(
        description="PNG or JPEG, at most 2 MiB and 4000 × 4000 px."
    ),
) -> DocumentLogoReference:
    """Stores a logo for the legal configuration. It is printed only once a
    draft names it and that version is approved and activated."""

    actor = await identity_service(request).authenticate_fresh(session_token(request))
    form = await request.form()
    names = [key for key, _value in form.multi_items()]
    if names != ["file"]:
        raise RequestValidationError(
            [
                {
                    "loc": ("body",),
                    "type": "value_error",
                    "msg": "Erwartet wird genau ein Feld „file“.",
                }
            ]
        )
    # One byte more than allowed is enough to reject a too large file (422).
    content = await file.read(MAX_LOGO_BYTES + 1)
    logo = await document_logo_service(request).upload(
        actor, content, request_id=request_id(request)
    )
    response.headers["Cache-Control"] = "no-store"
    return DocumentLogoReference.model_validate(logo)


@router.get(
    "/api/v1/admin/legal/logos/{sha256}",
    operation_id="getLegalLogo",
    response_class=Response,
    responses={
        **AUTHENTICATED_ERROR_RESPONSES,
        200: {
            "content": {
                "image/png": {"schema": {"type": "string", "format": "binary"}},
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
            },
            "description": "The stored logo file.",
        },
    },
    tags=["legal-configuration"],
)
async def get_legal_logo(sha256: str, request: Request) -> Response:
    """The stored logo, for the preview in the legal configuration."""

    actor = await identity_service(request).authenticate(session_token(request))
    logo, content = await document_logo_service(request).download(actor, sha256)
    return Response(
        content=content,
        media_type=logo.media_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'inline; filename="logo.{logo.extension}"',
        },
    )


@router.post(
    "/api/v1/admin/legal/configuration/draft/{version_id}/approval",
    operation_id="approveLegalConfigurationDraft",
    response_model=LegalConfigurationStateResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["legal-configuration"],
)
async def approve_legal_configuration_draft(
    version_id: UUID,
    body: ApproveLegalConfigurationRequest,
    request: Request,
    response: Response,
) -> LegalConfigurationStateResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    service = legal_configuration_service(request)
    state = await service.approve(
        actor,
        version_id=version_id,
        evidence_id=body.evidence_id,
        expected_revision=body.expected_revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return legal_configuration_state_response(
        state,
        production=service.production,
    )


@router.post(
    "/api/v1/admin/legal/configuration/draft/{version_id}/activation",
    operation_id="activateLegalConfigurationDraft",
    response_model=LegalConfigurationStateResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["legal-configuration"],
)
async def activate_legal_configuration_draft(
    version_id: UUID,
    body: ActivateLegalConfigurationRequest,
    request: Request,
    response: Response,
) -> LegalConfigurationStateResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    service = legal_configuration_service(request)
    state = await service.activate(
        actor,
        version_id=version_id,
        expected_revision=body.expected_revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return legal_configuration_state_response(
        state,
        production=service.production,
    )
