"""Invitations and changes of a member's login e-mail."""

from __future__ import annotations

from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status

from leonaid.application.email_changes import EmailChangeService
from leonaid.application.identity import ROLE_LABELS
from leonaid.application.invitations import InvitationService
from leonaid.domain.identity import ActionRole
from leonaid.domain.invitations import InvitationStatus
from leonaid.entrypoints.fastapi.routes.common import (
    authentication_service,
    device_hint,
    identity_service,
    request_id,
    session_token,
    set_session_cookie,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    AcceptInvitationRequest,
    ConfirmEmailChangeRequest,
    CorrectInvitationAddressRequest,
    CreateEmailChangeRequest,
    CreateInvitationRequest,
    ERROR_RESPONSES,
    EmailChangeConfirmationResponse,
    EmailChangeDispatchResponse,
    InvitationAcceptanceResponse,
    InvitationDispatchResponse,
    InvitationListResponse,
    InvitationOptionsResponse,
    InvitationRevocationResponse,
)

router = APIRouter()


def invitation_service(request: Request) -> InvitationService:
    return cast(InvitationService, request.app.state.invitation_service)


def email_change_service(request: Request) -> EmailChangeService:
    return cast(EmailChangeService, request.app.state.email_change_service)


@router.get(
    "/api/v1/invitations/options",
    operation_id="getInvitationOptions",
    response_model=InvitationOptionsResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["identity"],
)
async def invitation_options(
    request: Request,
    response: Response,
) -> InvitationOptionsResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    actions = await invitation_service(request).options(actor)
    response.headers["Cache-Control"] = "no-store"
    return InvitationOptionsResponse.model_validate(
        {
            "actions": actions,
            "roles": [
                {"value": role.value, "label": ROLE_LABELS[role]} for role in ActionRole
            ],
        }
    )


@router.post(
    "/api/v1/invitations",
    operation_id="createInvitation",
    response_model=InvitationDispatchResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["identity"],
)
async def create_invitation(
    request: Request,
    body: CreateInvitationRequest,
    response: Response,
) -> InvitationDispatchResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    dispatched = await invitation_service(request).create(
        actor,
        action_id=body.action_id,
        email=str(body.email),
        display_name=body.display_name,
        role=ActionRole(body.role),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return InvitationDispatchResponse.model_validate(dispatched)


@router.get(
    "/api/v1/invitations",
    operation_id="listInvitations",
    response_model=InvitationListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["identity"],
)
async def list_invitations(
    request: Request,
    response: Response,
    action_id: Annotated[UUID | None, Query(alias="actionId")] = None,
    invitation_status: Annotated[
        Literal["pending", "accepted", "expired", "revoked"] | None,
        Query(alias="status"),
    ] = None,
) -> InvitationListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    invitations = await invitation_service(request).list(
        actor,
        action_id=action_id,
        status=(
            InvitationStatus(invitation_status)
            if invitation_status is not None
            else None
        ),
    )
    response.headers["Cache-Control"] = "no-store"
    return InvitationListResponse.model_validate({"items": invitations})


@router.post(
    "/api/v1/invitations/{invitation_id}/resend",
    operation_id="resendInvitation",
    response_model=InvitationDispatchResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["identity"],
)
async def resend_invitation(
    invitation_id: UUID,
    request: Request,
    response: Response,
) -> InvitationDispatchResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    dispatched = await invitation_service(request).resend(
        actor,
        invitation_id,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return InvitationDispatchResponse.model_validate(dispatched)


@router.post(
    "/api/v1/invitations/{invitation_id}/correct-address",
    operation_id="correctInvitationAddress",
    response_model=InvitationDispatchResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["identity"],
)
async def correct_invitation_address(
    invitation_id: UUID,
    body: CorrectInvitationAddressRequest,
    request: Request,
    response: Response,
) -> InvitationDispatchResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    dispatched = await invitation_service(request).correct_address(
        actor,
        invitation_id,
        email=body.email,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return InvitationDispatchResponse.model_validate(dispatched)


@router.post(
    "/api/v1/invitations/accept",
    operation_id="acceptInvitation",
    response_model=InvitationAcceptanceResponse,
    responses=ERROR_RESPONSES,
    tags=["identity"],
)
async def accept_invitation(
    request: Request,
    body: AcceptInvitationRequest,
    response: Response,
) -> InvitationAcceptanceResponse:
    if body.magic_token is not None:
        accepted = await invitation_service(request).accept_magic_link(
            body.magic_token,
            request_id=request_id(request),
        )
    else:
        accepted = await invitation_service(request).accept_code(
            str(body.email),
            cast(str, body.code),
            request_id=request_id(request),
        )
    grant = await authentication_service(request).issue_for_user(
        accepted.user_id,
        device_hint=device_hint(request),
        request_id=request_id(request),
    )
    set_session_cookie(response, grant)
    return InvitationAcceptanceResponse(
        status="accepted",
        action_id=accepted.action_id,
        action_name=accepted.action_name,
        role=accepted.role.value,
    )


@router.delete(
    "/api/v1/invitations/{invitation_id}",
    operation_id="revokeInvitation",
    response_model=InvitationRevocationResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["identity"],
)
async def revoke_invitation(
    invitation_id: UUID,
    request: Request,
    response: Response,
) -> InvitationRevocationResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    await invitation_service(request).revoke(
        actor,
        invitation_id,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return InvitationRevocationResponse(status="revoked")


@router.post(
    "/api/v1/identity/members/{user_id}/email-change",
    operation_id="createMemberEmailChange",
    response_model=EmailChangeDispatchResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["identity"],
)
async def create_member_email_change(
    user_id: UUID,
    body: CreateEmailChangeRequest,
    request: Request,
    response: Response,
) -> EmailChangeDispatchResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    dispatched = await email_change_service(request).request(
        actor,
        user_id,
        new_email=body.new_email,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return EmailChangeDispatchResponse.model_validate(dispatched)


@router.post(
    "/api/v1/email-changes/confirm",
    operation_id="confirmEmailChange",
    response_model=EmailChangeConfirmationResponse,
    responses=ERROR_RESPONSES,
    tags=["identity"],
)
async def confirm_email_change(
    body: ConfirmEmailChangeRequest,
    request: Request,
    response: Response,
) -> EmailChangeConfirmationResponse:
    if body.magic_token is not None:
        confirmed = await email_change_service(request).confirm_magic(
            body.magic_token,
            request_id=request_id(request),
        )
    else:
        confirmed = await email_change_service(request).confirm_code(
            str(body.email),
            cast(str, body.code),
            request_id=request_id(request),
        )
    response.headers["Cache-Control"] = "no-store"
    return EmailChangeConfirmationResponse.model_validate(confirmed)
