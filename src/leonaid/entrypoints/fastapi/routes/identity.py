"""The signed-in member, the member directory and roles."""

from __future__ import annotations

from dataclasses import fields
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from leonaid.application.identity import (
    AccountStatusReason,
    IdentityAdministrationService,
    MemberDirectoryQuery,
    PreferredSurface,
    ROLE_LABELS,
    RoleAssignmentChange,
    STATUS_LABELS,
    role_label,
)
from leonaid.domain.identity import AccountStatus, ActionRole, GlobalRole
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_ERROR_RESPONSES,
    ChangeMemberRoleRequest,
    ChangeMemberStatusRequest,
    CurrentIdentityResponse,
    GlobalRoleValue,
    InstallationResponse,
    MEMBER_ACTION_ROLE_CONFLICT_RESPONSES,
    MEMBER_GLOBAL_ROLE_CONFLICT_RESPONSES,
    MEMBER_STATUS_CONFLICT_RESPONSES,
    MemberDirectoryMemberResponse,
    MemberDirectoryResponse,
    MemberHistoryEntryResponse,
    MemberHistoryResponse,
    MemberRoleChangeResponse,
    MemberStatusChangeResponse,
    PreferredSurfaceRequest,
)

router = APIRouter()


def identity_administration_service(
    request: Request,
) -> IdentityAdministrationService:
    return cast(
        IdentityAdministrationService,
        request.app.state.identity_administration_service,
    )


@router.get(
    "/api/v1/identity/me",
    operation_id="getCurrentIdentity",
    response_model=CurrentIdentityResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["identity"],
)
async def current_identity(
    request: Request,
    response: Response,
) -> CurrentIdentityResponse:
    result = await identity_service(request).current_identity(session_token(request))
    response.headers["Cache-Control"] = "no-store"
    return CurrentIdentityResponse.model_validate(
        {
            **{field.name: getattr(result, field.name) for field in fields(result)},
            "installation": InstallationResponse(club_name=request.app.state.club_name),
        }
    )


@router.put(
    "/api/v1/identity/me/preferred-surface",
    operation_id="setPreferredSurface",
    response_model=CurrentIdentityResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["identity"],
)
async def set_preferred_surface(
    body: PreferredSurfaceRequest,
    request: Request,
    response: Response,
) -> CurrentIdentityResponse:
    result = await identity_service(request).set_preferred_surface(
        session_token(request),
        PreferredSurface(body.surface) if body.surface is not None else None,
    )
    response.headers["Cache-Control"] = "no-store"
    return CurrentIdentityResponse.model_validate(
        {
            **{field.name: getattr(result, field.name) for field in fields(result)},
            "installation": InstallationResponse(club_name=request.app.state.club_name),
        }
    )


@router.get(
    "/api/v1/admin/members",
    operation_id="listMembers",
    response_model=MemberDirectoryResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["identity"],
)
async def list_members(
    request: Request,
    response: Response,
    search: Annotated[str, Query(max_length=160)] = "",
    account_status: Annotated[
        Literal["invited", "active", "suspended", "archived"] | None,
        Query(alias="status"),
    ] = None,
    action_id: UUID | None = None,
    cursor: Annotated[str | None, Query(max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 6,
) -> MemberDirectoryResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    page = await identity_service(request).list_members(
        actor,
        MemberDirectoryQuery(
            search=search,
            status=AccountStatus(account_status) if account_status else None,
            action_id=action_id,
            cursor=cursor,
            limit=limit,
        ),
    )
    response.headers["Cache-Control"] = "no-store"
    return MemberDirectoryResponse.model_validate(page)


@router.get(
    "/api/v1/admin/members/{user_id}",
    operation_id="getMember",
    response_model=MemberDirectoryMemberResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["identity"],
)
async def get_member(
    user_id: UUID,
    request: Request,
    response: Response,
) -> MemberDirectoryMemberResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    member = await identity_service(request).get_member(actor, user_id)
    response.headers["Cache-Control"] = "no-store"
    return MemberDirectoryMemberResponse.model_validate(member)


@router.get(
    "/api/v1/admin/members/{user_id}/history",
    operation_id="getMemberHistory",
    response_model=MemberHistoryResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["identity"],
)
async def get_member_history(
    user_id: UUID,
    request: Request,
    response: Response,
) -> MemberHistoryResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    entries = await identity_service(request).member_history(actor, user_id)
    response.headers["Cache-Control"] = "no-store"
    return MemberHistoryResponse(
        items=[
            MemberHistoryEntryResponse.model_validate(
                {
                    "id": entry.id,
                    "event_type": entry.event_type,
                    "occurred_at": entry.occurred_at,
                    "actor_display_name": entry.actor_display_name,
                    "action_name": entry.action_name,
                    "role_label": (
                        role_label(
                            entry.role,
                            in_action=entry.event_type.startswith(
                                "identity.action_membership."
                            ),
                        )
                        if entry.role
                        else None
                    ),
                    "previous_status": entry.previous_status,
                    "new_status": entry.new_status,
                    "reason": entry.reason,
                    "via": entry.via,
                }
            )
            for entry in entries
        ]
    )


@router.patch(
    "/api/v1/admin/members/{user_id}/status",
    operation_id="changeMemberStatus",
    response_model=MemberStatusChangeResponse,
    responses=MEMBER_STATUS_CONFLICT_RESPONSES,
    tags=["identity"],
)
async def change_member_status(
    user_id: UUID,
    body: ChangeMemberStatusRequest,
    request: Request,
    response: Response,
) -> MemberStatusChangeResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await identity_administration_service(request).change_status(
        actor,
        user_id,
        AccountStatus(body.status),
        expected_revision=body.expected_revision,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
        reason=AccountStatusReason(body.reason) if body.reason else None,
    )
    response.headers["Cache-Control"] = "no-store"
    return MemberStatusChangeResponse(
        user_id=result.account.id,
        display_name=result.account.display_name,
        status=cast(
            Literal["active", "suspended", "archived"],
            result.account.status.value,
        ),
        status_label=STATUS_LABELS[result.account.status],
        previous_status=cast(
            Literal["active", "suspended"],
            result.previous_status.value,
        ),
        previous_status_label=STATUS_LABELS[result.previous_status],
        revision=result.account.revision,
        revoked_session_count=result.revoked_session_count,
        replayed=result.replayed,
    )


def member_role_change_response(
    result: RoleAssignmentChange,
) -> MemberRoleChangeResponse:
    return MemberRoleChangeResponse(
        user_id=result.user_id,
        revision=result.revision,
        scope="global" if isinstance(result.role, GlobalRole) else "action",
        role=cast(
            Literal[
                "system_admin",
                "finance_reader",
                "finance_manager",
                "privacy_officer",
                "charity_admin",
                "acquirer",
                "driver",
            ],
            result.role.value,
        ),
        role_label=ROLE_LABELS[result.role],
        enabled=result.enabled,
        action_id=result.action_id,
        action_name=result.action_name,
        replayed=result.replayed,
    )


@router.patch(
    "/api/v1/admin/members/{user_id}/global-roles/{role}",
    operation_id="changeMemberGlobalRole",
    response_model=MemberRoleChangeResponse,
    responses=MEMBER_GLOBAL_ROLE_CONFLICT_RESPONSES,
    tags=["identity"],
)
async def change_member_global_role(
    user_id: UUID,
    role: GlobalRoleValue,
    body: ChangeMemberRoleRequest,
    request: Request,
    response: Response,
) -> MemberRoleChangeResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await identity_administration_service(request).add_global_role(
        actor,
        user_id,
        GlobalRole(role),
        enabled=body.enabled,
        expected_revision=body.expected_revision,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return member_role_change_response(result)


@router.patch(
    "/api/v1/admin/members/{user_id}/actions/{action_id}/roles/{role}",
    operation_id="changeMemberActionRole",
    response_model=MemberRoleChangeResponse,
    responses=MEMBER_ACTION_ROLE_CONFLICT_RESPONSES,
    tags=["identity"],
)
async def change_member_action_role(
    user_id: UUID,
    action_id: UUID,
    role: Literal["charity_admin", "acquirer", "finance_reader", "driver"],
    body: ChangeMemberRoleRequest,
    request: Request,
    response: Response,
) -> MemberRoleChangeResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await identity_administration_service(request).add_action_membership(
        actor,
        user_id,
        action_id,
        ActionRole(role),
        enabled=body.enabled,
        expected_revision=body.expected_revision,
        idempotency_key=request.headers.get("Idempotency-Key", ""),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return member_role_change_response(result)
