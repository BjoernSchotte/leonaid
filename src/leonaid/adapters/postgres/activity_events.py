"""Writes member-made events of an action into the activity feed ("Neues")."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from leonaid.application.activity_feed import ActivityEventType
from leonaid.domain.commitments import Commitment


def order_event_payload(order: Commitment) -> dict[str, object]:
    """What the feed shows of an order; the buyer's name is not part of it."""

    return {
        "commitmentId": str(order.id),
        "publicReference": order.public_reference,
        "totalMinor": order.total.amount_minor,
        "currency": order.total.currency,
        "totalBoxes": order.total_boxes,
        "totalPieces": order.total_pieces,
        "quantities": [item.payload() for item in order.quantities],
    }


async def record_member_event(
    connection: asyncpg.Connection[Any],
    *,
    action_id: UUID,
    event_type: ActivityEventType,
    company_id: UUID | None,
    person_id: UUID | None,
    actor_user_id: UUID,
    payload: Mapping[str, object],
    occurred_at: datetime,
) -> None:
    """Store the event for everyone who works with this party in the action.

    Recipients are the action's charity admins, the acquirers the party is
    assigned to and the actor, for whom it is already read. The payload must
    not hold names or notes: the feed looks names up when it is read, so an
    erased person does not live on here.
    """

    event_id = uuid4()
    await connection.execute(
        """
        INSERT INTO activity_event (
            id, action_id, event_type, twenty_company_id, twenty_person_id,
            payload, occurred_at
        ) VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7)
        """,
        event_id,
        action_id,
        event_type.value,
        company_id,
        person_id,
        json.dumps(
            {**payload, "actorUserId": str(actor_user_id)},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        occurred_at,
    )
    await connection.execute(
        """
        INSERT INTO activity_event_recipient (activity_event_id, user_id, read_at)
        SELECT DISTINCT $1::uuid, membership.user_id,
            CASE WHEN membership.user_id = $5 THEN $6::timestamptz END
        FROM action_membership AS membership
        JOIN user_account AS account
          ON account.id = membership.user_id
         AND account.status = 'active'
        WHERE membership.action_id = $2
          AND membership.role IN ('acquirer', 'charity_admin')
          AND membership.active_from <= $6
          AND (membership.active_until IS NULL OR membership.active_until > $6)
          AND (
            membership.role = 'charity_admin'
            OR membership.user_id = $5
            OR EXISTS (
                SELECT 1
                FROM acquisition_assignment AS assignment
                WHERE assignment.action_id = $2
                  AND assignment.acquirer_user_id = membership.user_id
                  AND assignment.status <> 'handed_over'
                  AND assignment.twenty_company_id IS NOT DISTINCT FROM $3
                  AND assignment.twenty_person_id IS NOT DISTINCT FROM $4
            )
          )
        """,
        event_id,
        action_id,
        company_id,
        person_id,
        actor_user_id,
        occurred_at,
    )


async def hand_over_feed_entries(
    connection: asyncpg.Connection[Any],
    *,
    action_id: UUID,
    company_id: UUID | None,
    person_id: UUID | None,
    source_user_id: UUID,
    target_user_id: UUID,
) -> None:
    """Pass the sponsor's feed entries on with the sponsor.

    The former acquirer no longer sees them. An unread public order may have
    no other recipient, so without this it would be in nobody's feed.
    """

    await connection.execute(
        """
        INSERT INTO activity_event_recipient (activity_event_id, user_id, read_at)
        SELECT event.id, $5, recipient.read_at
        FROM activity_event AS event
        JOIN activity_event_recipient AS recipient
          ON recipient.activity_event_id = event.id
         AND recipient.user_id = $4
        WHERE event.action_id = $1
          AND event.twenty_company_id IS NOT DISTINCT FROM $2
          AND event.twenty_person_id IS NOT DISTINCT FROM $3
        ON CONFLICT DO NOTHING
        """,
        action_id,
        company_id,
        person_id,
        source_user_id,
        target_user_id,
    )
