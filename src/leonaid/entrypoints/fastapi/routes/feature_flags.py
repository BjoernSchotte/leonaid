"""Feature flags and the system status."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, cast

from fastapi import APIRouter, Query, Request, Response

from leonaid.application.feature_flags import FeatureFlagService
from leonaid.application.policies import require_system_admin
from leonaid.domain.feature_flags import FeatureFlagKey, FeatureFlagSurface
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    FeatureFlagAdminListResponse,
    FeatureFlagAdminResponse,
    FeatureFlagEvaluationListResponse,
    FeatureFlagEvaluationResponse,
    FeatureFlagSystemStatusResponse,
    UpdateFeatureFlagRequest,
)

router = APIRouter()


def feature_flag_service(request: Request) -> FeatureFlagService:
    return cast(FeatureFlagService, request.app.state.feature_flag_service)


@router.get(
    "/api/v1/feature-flags/evaluations",
    operation_id="getFeatureFlagEvaluations",
    response_model=FeatureFlagEvaluationListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["feature-flags"],
)
async def feature_flag_evaluations(
    request: Request,
    response: Response,
    surface: Literal["web", "pwa"] = Query(default="web"),
) -> FeatureFlagEvaluationListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    evaluations = await feature_flag_service(request).evaluations(
        actor,
        FeatureFlagSurface(surface),
    )
    response.headers["Cache-Control"] = "no-store"
    return FeatureFlagEvaluationListResponse(
        surface=surface,
        flags=[
            FeatureFlagEvaluationResponse.model_validate(evaluation)
            for evaluation in evaluations
        ],
    )


@router.get(
    "/api/v1/admin/feature-flags",
    operation_id="listFeatureFlags",
    response_model=FeatureFlagAdminListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["feature-flags"],
)
async def list_feature_flags(
    request: Request,
    response: Response,
) -> FeatureFlagAdminListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    items = await feature_flag_service(request).list_admin(actor)
    response.headers["Cache-Control"] = "no-store"
    return FeatureFlagAdminListResponse(
        flags=[
            FeatureFlagAdminResponse(
                key=definition.key.value,
                title=definition.title,
                description=definition.description,
                effect=definition.effect,
                enabled=state.enabled,
                default_enabled=definition.default_enabled,
                client_safe=definition.client_safe,
                revision=state.revision,
                updated_by_user_id=state.updated_by_user_id,
                updated_at=state.updated_at,
            )
            for definition, state in items
        ]
    )


@router.put(
    "/api/v1/admin/feature-flags/{key}",
    operation_id="updateFeatureFlag",
    response_model=FeatureFlagAdminResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["feature-flags"],
)
async def update_feature_flag(
    key: str,
    body: UpdateFeatureFlagRequest,
    request: Request,
    response: Response,
) -> FeatureFlagAdminResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    definition, state = await feature_flag_service(request).update(
        actor,
        key=key,
        enabled=body.enabled,
        expected_revision=body.expected_revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return FeatureFlagAdminResponse(
        key=definition.key.value,
        title=definition.title,
        description=definition.description,
        effect=definition.effect,
        enabled=state.enabled,
        default_enabled=definition.default_enabled,
        client_safe=definition.client_safe,
        revision=state.revision,
        updated_by_user_id=state.updated_by_user_id,
        updated_at=state.updated_at,
    )


@router.get(
    "/api/v1/admin/system-status",
    operation_id="getFeatureFlagSystemStatus",
    response_model=FeatureFlagSystemStatusResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["feature-flags"],
)
async def feature_flag_system_status(
    request: Request,
    response: Response,
) -> FeatureFlagSystemStatusResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    require_system_admin(actor)
    await feature_flag_service(request).require_enabled(
        actor,
        FeatureFlagKey.SYSTEM_STATUS_PANEL,
        surface=FeatureFlagSurface.WEB,
    )
    response.headers["Cache-Control"] = "no-store"
    return FeatureFlagSystemStatusResponse(
        status="operational",
        evaluated_by="openfeature",
        provider="leonaid-postgres-snapshot",
        checked_at=datetime.now(timezone.utc),
    )
