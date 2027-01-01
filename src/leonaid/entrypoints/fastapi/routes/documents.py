"""Generated documents of an action."""

from __future__ import annotations

from typing import cast
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request, Response

from leonaid.application.documents import (
    GeneratedDocumentList,
    GeneratedDocumentRecord,
    GeneratedDocumentReference,
    GeneratedDocumentReferenceKind,
    GeneratedDocumentService,
)
from leonaid.entrypoints.fastapi.routes.common import identity_service, session_token
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    GeneratedDocumentListResponse,
    GeneratedDocumentRecordResponse,
    GeneratedDocumentReferenceResponse,
    GeneratedDocumentResponse,
)

router = APIRouter()


def document_service(request: Request) -> GeneratedDocumentService:
    return cast(GeneratedDocumentService, request.app.state.document_service)


def generated_document_record_response(
    record: GeneratedDocumentRecord,
) -> GeneratedDocumentRecordResponse:
    document = record.document
    return GeneratedDocumentRecordResponse(
        document=GeneratedDocumentResponse(
            id=document.id,
            action_id=document.action_id,
            commitment_id=document.commitment_id,
            invoice_id=document.invoice_id,
            donation_id=document.donation_id,
            twenty_company_id=document.twenty_company_id,
            twenty_person_id=document.twenty_person_id,
            document_type=document.document_type.value,
            media_type=document.media_type,
            filename=document.filename,
            size_bytes=document.size_bytes,
            render_version=document.render_version,
            version=document.version,
            status=document.status.value,
            created_at=document.created_at,
            available_at=document.available_at,
            sent_at=document.sent_at,
        ),
        invoice_number=record.invoice_number,
        document_number=record.document_number,
        buyer_display_name=record.buyer_display_name,
    )


def generated_document_list_response(
    value: GeneratedDocumentList,
) -> GeneratedDocumentListResponse:
    return GeneratedDocumentListResponse(
        action_id=value.action_id,
        reference=GeneratedDocumentReferenceResponse(
            kind=value.reference.kind.value,
            id=value.reference.id,
        ),
        items=[generated_document_record_response(record) for record in value.records],
    )


async def _list_generated_documents(
    *,
    action_id: UUID,
    reference: GeneratedDocumentReference,
    request: Request,
    response: Response,
) -> GeneratedDocumentListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    documents = await document_service(request).list_for_reference(
        actor,
        action_id,
        reference,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return generated_document_list_response(documents)


@router.get(
    "/api/v1/actions/{action_id}/documents",
    operation_id="listActionDocuments",
    response_model=GeneratedDocumentListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["documents"],
)
async def list_action_documents(
    action_id: UUID,
    request: Request,
    response: Response,
) -> GeneratedDocumentListResponse:
    return await _list_generated_documents(
        action_id=action_id,
        reference=GeneratedDocumentReference(
            kind=GeneratedDocumentReferenceKind.ACTION,
            id=action_id,
        ),
        request=request,
        response=response,
    )


@router.get(
    "/api/v1/actions/{action_id}/commitments/{commitment_id}/documents",
    operation_id="listCommitmentDocuments",
    response_model=GeneratedDocumentListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["documents"],
)
async def list_commitment_documents(
    action_id: UUID,
    commitment_id: UUID,
    request: Request,
    response: Response,
) -> GeneratedDocumentListResponse:
    return await _list_generated_documents(
        action_id=action_id,
        reference=GeneratedDocumentReference(
            kind=GeneratedDocumentReferenceKind.COMMITMENT,
            id=commitment_id,
        ),
        request=request,
        response=response,
    )


@router.get(
    "/api/v1/actions/{action_id}/invoices/{invoice_id}/documents",
    operation_id="listInvoiceDocuments",
    response_model=GeneratedDocumentListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["documents"],
)
async def list_invoice_documents(
    action_id: UUID,
    invoice_id: UUID,
    request: Request,
    response: Response,
) -> GeneratedDocumentListResponse:
    return await _list_generated_documents(
        action_id=action_id,
        reference=GeneratedDocumentReference(
            kind=GeneratedDocumentReferenceKind.INVOICE,
            id=invoice_id,
        ),
        request=request,
        response=response,
    )


@router.get(
    "/api/v1/actions/{action_id}/crm/companies/{company_id}/documents",
    operation_id="listCompanyDocuments",
    response_model=GeneratedDocumentListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["documents"],
)
async def list_company_documents(
    action_id: UUID,
    company_id: UUID,
    request: Request,
    response: Response,
) -> GeneratedDocumentListResponse:
    return await _list_generated_documents(
        action_id=action_id,
        reference=GeneratedDocumentReference(
            kind=GeneratedDocumentReferenceKind.TWENTY_COMPANY,
            id=company_id,
        ),
        request=request,
        response=response,
    )


@router.get(
    "/api/v1/actions/{action_id}/crm/people/{person_id}/documents",
    operation_id="listPersonDocuments",
    response_model=GeneratedDocumentListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["documents"],
)
async def list_person_documents(
    action_id: UUID,
    person_id: UUID,
    request: Request,
    response: Response,
) -> GeneratedDocumentListResponse:
    return await _list_generated_documents(
        action_id=action_id,
        reference=GeneratedDocumentReference(
            kind=GeneratedDocumentReferenceKind.TWENTY_PERSON,
            id=person_id,
        ),
        request=request,
        response=response,
    )


@router.get(
    "/api/v1/actions/{action_id}/documents/{document_id}/download",
    operation_id="downloadGeneratedDocument",
    response_class=Response,
    responses={
        **AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
        200: {
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}}
            },
            "description": "Autorisierte unveränderliche PDF-Version",
        },
    },
    tags=["documents"],
)
async def download_generated_document(
    action_id: UUID,
    document_id: UUID,
    request: Request,
    inline: bool = False,
) -> Response:
    actor = await identity_service(request).authenticate(session_token(request))
    download = await document_service(request).download(
        actor,
        action_id,
        document_id,
    )
    filename = download.document.filename or f"Dokument-{document_id}.pdf"
    disposition = "inline" if inline else "attachment"
    return Response(
        content=download.content,
        media_type=download.document.media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": (
                f"{disposition}; filename*=UTF-8''{quote(filename, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
            "X-Document-SHA256": download.document.sha256 or "",
            "X-Document-Version": str(download.document.version),
        },
    )
