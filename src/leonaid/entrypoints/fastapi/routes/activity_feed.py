"""The member's activity feed."""

from __future__ import annotations

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from leonaid.application.activity_feed import (
    ActivityEventType,
    ActivityFeedEvents,
    ActivityFeedItem,
    ActivityFeedService,
    ActivityFeedStatus,
)
from leonaid.domain.acquisition import ActivityChannel, ActivityOutcome
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    session_token,
    unit_quantity_responses,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_ERROR_RESPONSES,
    ActivityFeedItemResponse,
    ActivityFeedQuery,
    ActivityFeedReadAllQuery,
    ActivityFeedReadAllResponse,
    ActivityFeedResponse,
    UpdateActivityFeedItemRequest,
)

router = APIRouter()


def activity_feed_service(request: Request) -> ActivityFeedService:
    return cast(ActivityFeedService, request.app.state.activity_feed_service)


def activity_feed_item_response(
    item: ActivityFeedItem,
) -> ActivityFeedItemResponse:
    return ActivityFeedItemResponse(
        id=item.id,
        action_id=item.action_id,
        action_name=item.action_name,
        event_type=ActivityEventType(item.event_type).value,
        party_kind=item.party_kind,
        party_id=item.party_id,
        party_display_name=item.party_display_name,
        actor_display_name=item.actor_display_name,
        channel=ActivityChannel(item.channel).value if item.channel else None,
        outcome=ActivityOutcome(item.outcome).value if item.outcome else None,
        commitment_id=item.commitment_id,
        public_reference=item.public_reference,
        total_minor=item.total_minor,
        currency=item.currency,
        total_boxes=item.total_boxes,
        total_pieces=item.total_pieces,
        quantities=unit_quantity_responses(item.quantities),
        next_action_label=item.next_action_label,
        next_action_href=item.next_action_href,
        occurred_at=item.occurred_at,
        read_at=item.read_at,
        is_read=item.is_read,
    )


@router.get(
    "/api/v1/activity-feed",
    operation_id="getActivityFeed",
    response_model=ActivityFeedResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["activity-feed"],
)
async def get_activity_feed(
    request: Request,
    response: Response,
    filters: Annotated[ActivityFeedQuery, Query()],
) -> ActivityFeedResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    page = await activity_feed_service(request).list(
        actor,
        status=ActivityFeedStatus(filters.status),
        events=ActivityFeedEvents(filters.events),
        offset=filters.offset,
        limit=filters.limit,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return ActivityFeedResponse(
        items=[activity_feed_item_response(item) for item in page.items],
        total=page.total,
        unread_count=page.unread_count,
        offset=page.offset,
        limit=page.limit,
    )


@router.post(
    "/api/v1/activity-feed/read",
    operation_id="markActivityFeedRead",
    response_model=ActivityFeedReadAllResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["activity-feed"],
)
async def mark_activity_feed_read(
    request: Request,
    response: Response,
    filters: Annotated[ActivityFeedReadAllQuery, Query()],
) -> ActivityFeedReadAllResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    updated = await activity_feed_service(request).mark_all_read(
        actor, events=ActivityFeedEvents(filters.events)
    )
    response.headers["Cache-Control"] = "private, no-store"
    return ActivityFeedReadAllResponse(updated=updated)


@router.patch(
    "/api/v1/activity-feed/{event_id}",
    operation_id="updateActivityFeedItem",
    response_model=ActivityFeedItemResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["activity-feed"],
)
async def update_activity_feed_item(
    event_id: UUID,
    request: Request,
    body: UpdateActivityFeedItemRequest,
    response: Response,
) -> ActivityFeedItemResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    item = await activity_feed_service(request).set_read_state(
        actor,
        event_id,
        read=body.read,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return activity_feed_item_response(item)
