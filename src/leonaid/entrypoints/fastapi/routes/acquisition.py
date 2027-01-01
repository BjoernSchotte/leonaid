"""Sponsors, assignments and contacts of the acquisition."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status

from leonaid.application.acquisition import AcquisitionParty, AcquisitionPolicyService
from leonaid.application.activities import (
    AcquisitionActivityItem,
    AcquisitionActivityService,
    AcquisitionWorkItem,
)
from leonaid.application.assignments import (
    AssignmentHandoverResult,
    AssignmentManagementService,
)
from leonaid.application.crm import CrmPartyKind
from leonaid.application.errors import DependencyUnavailable
from leonaid.application.sponsor_matching import (
    SponsorDraft,
    SponsorMatchResult,
    SponsorMatchStatus,
    SponsorMatchingService,
    SponsorResolution,
)
from leonaid.domain.acquisition import (
    AcquisitionAssignment,
    ActivityChannel,
    ActivityOutcome,
    AssignmentHistoryEntry,
    AssignmentPartyKind,
    AssignmentStatus,
)
from leonaid.domain.errors import DomainInvariantError
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    ACTIVITY_RECORD_CONFLICT_RESPONSES,
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    AcquirerActivityResponse,
    AcquisitionActivityBoardResponse,
    AcquisitionActivityListResponse,
    AcquisitionActivityResponse,
    AcquisitionActivityWorkItemResponse,
    AcquisitionAssignmentDetailsResponse,
    AcquisitionAssignmentHandoverResponse,
    AcquisitionAssignmentHistoryResponse,
    AcquisitionAssignmentMutationResponse,
    AcquisitionAssignmentResponse,
    AcquisitionDocumentResponse,
    AcquisitionPageQuery,
    AcquisitionPartyCountResponse,
    AcquisitionPartyExportResponse,
    AcquisitionPartyListResponse,
    AcquisitionPartyResponse,
    AcquisitionSearchQuery,
    AssignedAcquirerResponse,
    CreateAcquisitionAssignmentRequest,
    HandOverAcquisitionAssignmentRequest,
    PaginationQuery,
    RecordAcquisitionActivityRequest,
    RecordAcquisitionActivityResponse,
    RecordedAcquisitionActivityResponse,
    ResolveSponsorMatchRequest,
    SponsorDraftRequest,
    SponsorMatchResponse,
    SponsorResolutionResponse,
    UpdateAcquisitionAssignmentRequest,
)

router = APIRouter()


def acquisition_service(request: Request) -> AcquisitionPolicyService:
    service = request.app.state.acquisition_service
    if not isinstance(service, AcquisitionPolicyService):
        raise DependencyUnavailable(
            "crm_integration_not_configured",
            "Die geschützte CRM-Anbindung ist noch nicht konfiguriert.",
        )
    return service


def sponsor_matching_service(request: Request) -> SponsorMatchingService:
    service = request.app.state.sponsor_matching_service
    if not isinstance(service, SponsorMatchingService):
        raise DependencyUnavailable(
            "crm_integration_not_configured",
            "Die geschützte CRM-Anbindung ist noch nicht konfiguriert.",
        )
    return service


def assignment_management_service(request: Request) -> AssignmentManagementService:
    service = request.app.state.assignment_management_service
    if not isinstance(service, AssignmentManagementService):
        raise DependencyUnavailable(
            "crm_integration_not_configured",
            "Die geschützte CRM-Anbindung ist noch nicht konfiguriert.",
        )
    return service


def activity_management_service(request: Request) -> AcquisitionActivityService:
    service = request.app.state.activity_management_service
    if not isinstance(service, AcquisitionActivityService):
        raise DependencyUnavailable(
            "crm_integration_not_configured",
            "Die geschützte CRM-Anbindung ist noch nicht konfiguriert.",
        )
    return service


def acquisition_party_response(
    party: AcquisitionParty,
) -> AcquisitionPartyResponse:
    return AcquisitionPartyResponse.model_validate(party)


def sponsor_draft(body: SponsorDraftRequest) -> SponsorDraft:
    try:
        return SponsorDraft(
            company_name=body.company_name,
            given_name=body.given_name,
            family_name=body.family_name,
            email=body.email,
            street_line_1=body.street_line_1,
            postal_code=body.postal_code,
            city=body.city,
        )
    except ValueError as error:
        raise DomainInvariantError(
            "sponsor_draft_invalid",
            str(error),
        ) from error


def sponsor_match_response(result: SponsorMatchResult) -> SponsorMatchResponse:
    return SponsorMatchResponse.model_validate(result)


def sponsor_resolution_response(
    resolution: SponsorResolution,
) -> SponsorResolutionResponse:
    return SponsorResolutionResponse.model_validate(resolution)


def acquisition_assignment_response(
    assignment: AcquisitionAssignment,
) -> AcquisitionAssignmentResponse:
    return AcquisitionAssignmentResponse(
        id=assignment.id,
        action_id=assignment.action_id,
        party_kind=assignment.party_kind.value,
        party_id=assignment.party_id,
        acquirer_user_id=assignment.acquirer_user_id,
        acquirer_display_name=assignment.acquirer_display_name,
        status=assignment.state.status.value,
        priority=assignment.state.priority,
        next_action=assignment.state.next_action,
        due_at=assignment.state.due_at,
        revision=assignment.revision,
        created_at=assignment.created_at,
        updated_at=assignment.updated_at,
    )


def acquisition_assignment_history_response(
    entry: AssignmentHistoryEntry,
) -> AcquisitionAssignmentHistoryResponse:
    return AcquisitionAssignmentHistoryResponse.model_validate(entry)


def acquisition_assignment_handover_response(
    result: AssignmentHandoverResult,
) -> AcquisitionAssignmentHandoverResponse:
    return AcquisitionAssignmentHandoverResponse(
        source=acquisition_assignment_response(result.source),
        target=acquisition_assignment_response(result.target),
        target_created=result.target_created,
    )


def acquisition_activity_work_item_response(
    item: AcquisitionWorkItem,
) -> AcquisitionActivityWorkItemResponse:
    return AcquisitionActivityWorkItemResponse(
        assignment_id=item.assignment.id,
        party_kind=item.assignment.party_kind.value,
        party_id=item.assignment.party_id,
        party_display_name=item.party_display_name,
        postal_code=item.postal_code,
        city=item.city,
        contact_name=item.contact_name,
        email=item.email,
        phone=item.phone,
        suppressed_channels=[channel.value for channel in item.suppressed_channels],
        assigned_acquirers=[
            AssignedAcquirerResponse(
                user_id=assignee.user_id,
                display_name=assignee.display_name,
            )
            for assignee in item.assigned_acquirers
        ],
        status=item.assignment.state.status.value,
        priority=item.assignment.state.priority,
        next_action=item.assignment.state.next_action,
        due_at=item.assignment.state.due_at,
        urgency=item.urgency.value,
        revision=item.assignment.revision,
        acquirer_user_id=item.assignment.acquirer_user_id,
        acquirer_display_name=item.assignment.acquirer_display_name,
        last_contact_at=item.last_contact_at,
    )


def recorded_acquisition_activity_response(
    item: AcquisitionActivityItem,
) -> RecordedAcquisitionActivityResponse:
    activity = item.activity
    return RecordedAcquisitionActivityResponse(
        id=activity.id,
        action_id=activity.action_id,
        assignment_id=activity.assignment_id,
        party_kind=activity.party_kind.value,
        party_id=activity.party_id,
        party_display_name=item.party_display_name,
        actor_user_id=activity.actor_user_id,
        actor_display_name=activity.actor_display_name,
        channel=activity.channel.value,
        outcome=activity.outcome.value,
        note=activity.note,
        next_action=activity.next_action,
        due_at=activity.due_at,
        assignment_revision=activity.assignment_revision,
        occurred_at=activity.occurred_at,
    )


@router.get(
    "/api/v1/actions/{action_id}/acquisition/parties",
    operation_id="listAcquisitionParties",
    response_model=AcquisitionPartyListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def list_acquisition_parties(
    action_id: UUID,
    request: Request,
    response: Response,
    filters: Annotated[AcquisitionPageQuery, Query()],
) -> AcquisitionPartyListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    page = await acquisition_service(request).list_parties(
        actor,
        action_id,
        query=filters.q,
        offset=filters.offset,
        limit=filters.limit,
    )
    response.headers["Cache-Control"] = "no-store"
    return AcquisitionPartyListResponse(
        items=[acquisition_party_response(item) for item in page.items],
        total=page.total,
        offset=page.offset,
        limit=page.limit,
    )


@router.post(
    "/api/v1/actions/{action_id}/acquisition/assignments",
    operation_id="createAcquisitionAssignment",
    response_model=AcquisitionAssignmentMutationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["acquisition"],
)
async def create_acquisition_assignment(
    action_id: UUID,
    request: Request,
    body: CreateAcquisitionAssignmentRequest,
    response: Response,
) -> AcquisitionAssignmentMutationResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await assignment_management_service(request).create_proactive(
        actor,
        action_id,
        party_kind=AssignmentPartyKind(body.party_kind),
        party_id=body.party_id,
        acquirer_user_id=body.acquirer_user_id,
        request_id=request_id(request),
    )
    if not result.created:
        response.status_code = status.HTTP_200_OK
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/acquisition/assignments/{result.assignment.id}"
    )
    return AcquisitionAssignmentMutationResponse(
        assignment=acquisition_assignment_response(result.assignment),
        created=result.created,
    )


@router.get(
    "/api/v1/actions/{action_id}/acquisition/assignments/{assignment_id}",
    operation_id="getAcquisitionAssignment",
    response_model=AcquisitionAssignmentDetailsResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def get_acquisition_assignment(
    action_id: UUID,
    assignment_id: UUID,
    request: Request,
    response: Response,
) -> AcquisitionAssignmentDetailsResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    details = await assignment_management_service(request).details(
        actor,
        action_id,
        assignment_id,
    )
    response.headers["Cache-Control"] = "no-store"
    return AcquisitionAssignmentDetailsResponse(
        assignment=acquisition_assignment_response(details.assignment),
        history=[
            acquisition_assignment_history_response(item) for item in details.history
        ],
    )


@router.patch(
    "/api/v1/actions/{action_id}/acquisition/assignments/{assignment_id}",
    operation_id="updateAcquisitionAssignment",
    response_model=AcquisitionAssignmentResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def update_acquisition_assignment(
    action_id: UUID,
    assignment_id: UUID,
    request: Request,
    body: UpdateAcquisitionAssignmentRequest,
    response: Response,
) -> AcquisitionAssignmentResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    assignment = await assignment_management_service(request).update(
        actor,
        action_id,
        assignment_id,
        expected_revision=body.revision,
        status=AssignmentStatus(body.status),
        priority=body.priority,
        next_action=body.next_action,
        due_at=body.due_at,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return acquisition_assignment_response(assignment)


@router.post(
    "/api/v1/actions/{action_id}/acquisition/assignments/{assignment_id}/handover",
    operation_id="handOverAcquisitionAssignment",
    response_model=AcquisitionAssignmentHandoverResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def hand_over_acquisition_assignment(
    action_id: UUID,
    assignment_id: UUID,
    request: Request,
    body: HandOverAcquisitionAssignmentRequest,
    response: Response,
) -> AcquisitionAssignmentHandoverResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await assignment_management_service(request).hand_over(
        actor,
        action_id,
        assignment_id,
        expected_revision=body.revision,
        target_acquirer_user_id=body.target_acquirer_user_id,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = (
        f"/api/v1/actions/{action_id}/acquisition/assignments/{result.target.id}"
    )
    return acquisition_assignment_handover_response(result)


@router.post(
    "/api/v1/actions/{action_id}/acquisition/sponsor-match",
    operation_id="previewSponsorMatch",
    response_model=SponsorMatchResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def preview_sponsor_match(
    action_id: UUID,
    request: Request,
    body: SponsorDraftRequest,
    response: Response,
) -> SponsorMatchResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    result = await sponsor_matching_service(request).preview(
        actor,
        action_id,
        sponsor_draft(body),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return sponsor_match_response(result)


@router.post(
    "/api/v1/actions/{action_id}/acquisition/sponsor-match/resolve",
    operation_id="resolveSponsorMatch",
    response_model=SponsorResolutionResponse,
    status_code=status.HTTP_201_CREATED,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def resolve_sponsor_match(
    action_id: UUID,
    request: Request,
    body: ResolveSponsorMatchRequest,
    response: Response,
) -> SponsorResolutionResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    resolution = await sponsor_matching_service(request).resolve(
        actor,
        action_id,
        sponsor_draft(body.sponsor),
        expected_status=SponsorMatchStatus(body.expected_status),
        selected_twenty_id=body.selected_twenty_id,
        confirm_existing_assignments=body.confirm_existing_assignments,
        command_id=body.command_id,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return sponsor_resolution_response(resolution)


@router.get(
    "/api/v1/actions/{action_id}/acquisition/parties/count",
    operation_id="countAcquisitionParties",
    response_model=AcquisitionPartyCountResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def count_acquisition_parties(
    action_id: UUID,
    request: Request,
    response: Response,
    filters: Annotated[AcquisitionSearchQuery, Query()],
) -> AcquisitionPartyCountResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    total = await acquisition_service(request).count_parties(
        actor,
        action_id,
        query=filters.q,
    )
    response.headers["Cache-Control"] = "no-store"
    return AcquisitionPartyCountResponse(total=total)


@router.get(
    "/api/v1/actions/{action_id}/acquisition/parties/export",
    operation_id="exportAcquisitionParties",
    response_model=AcquisitionPartyExportResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def export_acquisition_parties(
    action_id: UUID,
    request: Request,
    response: Response,
    filters: Annotated[AcquisitionSearchQuery, Query()],
) -> AcquisitionPartyExportResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    parties = await acquisition_service(request).export_parties(
        actor,
        action_id,
        query=filters.q,
    )
    response.headers["Cache-Control"] = "no-store"
    return AcquisitionPartyExportResponse(
        action_id=action_id,
        items=[acquisition_party_response(item) for item in parties],
    )


@router.get(
    "/api/v1/actions/{action_id}/acquisition/parties/{party_kind}/{party_id}",
    operation_id="getAcquisitionParty",
    response_model=AcquisitionPartyResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def get_acquisition_party(
    action_id: UUID,
    party_kind: CrmPartyKind,
    party_id: UUID,
    request: Request,
    response: Response,
) -> AcquisitionPartyResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    party = await acquisition_service(request).party(
        actor,
        action_id,
        party_kind,
        party_id,
    )
    response.headers["Cache-Control"] = "no-store"
    return acquisition_party_response(party)


@router.get(
    "/api/v1/actions/{action_id}/acquisition/activity-board",
    operation_id="getAcquisitionActivityBoard",
    response_model=AcquisitionActivityBoardResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def get_acquisition_activity_board(
    action_id: UUID,
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    scope: Literal["personal", "action"] = "personal",
) -> AcquisitionActivityBoardResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    board = await activity_management_service(request).board(
        actor,
        action_id,
        action_wide=scope == "action",
        limit=limit,
    )
    response.headers["Cache-Control"] = "no-store"
    return AcquisitionActivityBoardResponse(
        action_id=board.action_id,
        generated_at=board.generated_at,
        work_items=[
            acquisition_activity_work_item_response(item) for item in board.work_items
        ],
        activities=[
            recorded_acquisition_activity_response(item) for item in board.activities
        ],
        acquirers=[
            AcquirerActivityResponse(
                user_id=item.user_id,
                display_name=item.display_name,
                sponsor_count=item.sponsor_count,
                last_contact_at=item.last_contact_at,
            )
            for item in board.acquirers
        ],
    )


@router.post(
    "/api/v1/actions/{action_id}/acquisition/activities",
    operation_id="recordAcquisitionActivity",
    response_model=RecordAcquisitionActivityResponse,
    status_code=status.HTTP_201_CREATED,
    responses=ACTIVITY_RECORD_CONFLICT_RESPONSES,
    tags=["acquisition"],
)
async def record_acquisition_activity(
    action_id: UUID,
    request: Request,
    body: RecordAcquisitionActivityRequest,
    response: Response,
) -> RecordAcquisitionActivityResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    result, item = await activity_management_service(request).record(
        actor,
        action_id,
        party_kind=AssignmentPartyKind(body.party_kind),
        party_id=body.party_id,
        expected_revision=body.revision,
        channel=ActivityChannel(body.channel),
        outcome=ActivityOutcome(body.outcome),
        note=body.note,
        next_action=body.next_action,
        due_on=body.due_on,
        request_id=request_id(request),
        captured_at=body.captured_at,
        # Optional for one release (PLAN §11.1); the PWA queue always sends it.
        idempotency_key=request.headers.get("Idempotency-Key"),
    )
    response.headers["Cache-Control"] = "no-store"
    return RecordAcquisitionActivityResponse(
        assignment=acquisition_assignment_response(result.assignment),
        activity=recorded_acquisition_activity_response(item),
        assignment_updated=result.assignment_updated,
        replayed=result.replayed,
    )


@router.get(
    "/api/v1/actions/{action_id}/acquisition/activities",
    operation_id="listAcquisitionActivities",
    response_model=AcquisitionActivityListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def list_acquisition_activities(
    action_id: UUID,
    request: Request,
    response: Response,
    filters: Annotated[PaginationQuery, Query()],
) -> AcquisitionActivityListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    page = await acquisition_service(request).activities(
        actor,
        action_id,
        offset=filters.offset,
        limit=filters.limit,
    )
    response.headers["Cache-Control"] = "no-store"
    return AcquisitionActivityListResponse(
        items=[AcquisitionActivityResponse.model_validate(item) for item in page.items],
        total=page.total,
        offset=page.offset,
        limit=page.limit,
    )


@router.get(
    "/api/v1/actions/{action_id}/acquisition/documents/{document_id}",
    operation_id="getAcquisitionDocument",
    response_model=AcquisitionDocumentResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["acquisition"],
)
async def get_acquisition_document(
    action_id: UUID,
    document_id: UUID,
    request: Request,
    response: Response,
) -> AcquisitionDocumentResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    document = await acquisition_service(request).document(
        actor,
        action_id,
        document_id,
    )
    response.headers["Cache-Control"] = "no-store"
    return AcquisitionDocumentResponse.model_validate(document)
