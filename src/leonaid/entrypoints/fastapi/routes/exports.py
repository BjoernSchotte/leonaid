"""List exports of an action."""

from __future__ import annotations

from typing import cast
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request, Response

from leonaid.application.list_exports import (
    ExportFormat,
    ExportList,
    ListExportService,
    MEDIA_TYPES as EXPORT_MEDIA_TYPES,
)
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    ActionListExportRequest,
)

router = APIRouter()


def list_export_service(request: Request) -> ListExportService:
    return cast(ListExportService, request.app.state.list_export_service)


@router.post(
    "/api/v1/actions/{action_id}/exports",
    operation_id="exportActionList",
    response_class=Response,
    responses={
        **AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
        200: {
            "content": {
                "text/csv": {"schema": {"type": "string", "format": "binary"}},
                EXPORT_MEDIA_TYPES[ExportFormat.XLSX]: {
                    "schema": {"type": "string", "format": "binary"}
                },
            },
            "description": (
                "Die exportierten Zeilen als CSV (Semikolon, UTF-8 mit BOM) "
                "oder Excel-Datei, als Download."
            ),
        },
    },
    tags=["exports"],
)
async def export_action_list(
    action_id: UUID, request: Request, body: ActionListExportRequest
) -> Response:
    """Orders, invoices or donations of an action as CSV or XLSX.

    The client sends the ids of the rows its list shows, in display order;
    the file holds exactly these rows in that order. Same permission as the
    list: orders need the action's manager, invoices and donations the
    invoice read right. Audited without ids or personal data.
    """
    actor = await identity_service(request).authenticate(session_token(request))
    exported = await list_export_service(request).export(
        actor,
        action_id,
        export_list=ExportList(body.export_list),
        export_format=ExportFormat(body.export_format),
        ids=body.ids,
        request_id=request_id(request),
    )
    return Response(
        content=exported.content,
        media_type=exported.media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": (
                f'attachment; filename="{exported.filename}"; '
                f"filename*=UTF-8''{quote(exported.filename, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )
