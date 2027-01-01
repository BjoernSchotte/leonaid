"""Campaign addresses of an action and what they show."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from fastapi import APIRouter, Request, Response

from leonaid.application.campaign_aliases import (
    CampaignAliasCommand,
    CampaignAliasService,
)
from leonaid.application.campaign_renderer import CampaignRendererCommand
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    CampaignAliasListResponse,
    CampaignAliasMutationResponse,
    CampaignRendererResponse,
    CreateCampaignAliasRequest,
    RemoveCampaignAliasRequest,
    SelectCampaignRendererRequest,
    UpdateCampaignAliasRequest,
)

router = APIRouter()


def campaign_alias_service(request: Request) -> CampaignAliasService:
    return cast(CampaignAliasService, request.app.state.campaign_alias_service)


@router.get(
    "/api/v1/actions/{action_id}/redirect-aliases",
    operation_id="listCampaignAliases",
    response_model=CampaignAliasListResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def list_campaign_aliases(
    action_id: UUID, request: Request, response: Response
) -> CampaignAliasListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    result = await campaign_alias_service(request).list_for_action(actor, action_id)
    response.headers["Cache-Control"] = "no-store"
    return CampaignAliasListResponse.model_validate(result)


@router.post(
    "/api/v1/actions/{action_id}/redirect-aliases",
    operation_id="createCampaignAlias",
    response_model=CampaignAliasMutationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def create_campaign_alias(
    action_id: UUID,
    request: Request,
    body: CreateCampaignAliasRequest,
    response: Response,
) -> CampaignAliasMutationResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await campaign_alias_service(request).mutate(
        actor,
        CampaignAliasCommand(
            body.command_id,
            body.alias_id,
            action_id,
            action_id,
            "create",
            0,
            body.alias,
            body.enabled,
        ),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return CampaignAliasMutationResponse.model_validate(result)


@router.put(
    "/api/v1/actions/{action_id}/redirect-aliases/{alias_id}",
    operation_id="updateCampaignAlias",
    response_model=CampaignAliasMutationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def update_campaign_alias(
    action_id: UUID,
    alias_id: UUID,
    request: Request,
    body: UpdateCampaignAliasRequest,
    response: Response,
) -> CampaignAliasMutationResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await campaign_alias_service(request).mutate(
        actor,
        CampaignAliasCommand(
            body.command_id,
            alias_id,
            action_id,
            body.target_action_id,
            "update",
            body.revision,
            body.alias,
            body.enabled,
        ),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return CampaignAliasMutationResponse.model_validate(result)


@router.delete(
    "/api/v1/actions/{action_id}/redirect-aliases/{alias_id}",
    operation_id="removeCampaignAlias",
    response_model=CampaignAliasMutationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def remove_campaign_alias(
    action_id: UUID,
    alias_id: UUID,
    request: Request,
    body: RemoveCampaignAliasRequest,
    response: Response,
) -> CampaignAliasMutationResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await campaign_alias_service(request).mutate(
        actor,
        CampaignAliasCommand(
            body.command_id,
            alias_id,
            action_id,
            action_id,
            "remove",
            body.revision,
        ),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return CampaignAliasMutationResponse.model_validate(result)


@router.put(
    "/api/v1/actions/{action_id}/redirect-aliases/{alias_id}/renderer",
    operation_id="selectCampaignRenderer",
    response_model=CampaignRendererResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def select_campaign_renderer(
    action_id: UUID,
    alias_id: UUID,
    request: Request,
    body: SelectCampaignRendererRequest,
    response: Response,
) -> CampaignRendererResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    result = await campaign_alias_service(request).select_renderer(
        actor,
        CampaignRendererCommand(
            body.command_id, alias_id, action_id, body.revision, body.renderer
        ),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return CampaignRendererResponse.model_validate(result)
