"""PostgreSQL recipient projection for the member activity feed."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from leonaid.application.activity_feed import (
    ActivityEventType,
    ActivityFeedEvents,
    ActivityFeedStatus,
    StoredActivityFeedItem,
)


def _payload(value: object) -> dict[str, object]:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise RuntimeError("ActivityEvent besitzt kein gültiges JSON-Payload.")
    return {str(key): item for key, item in value.items()}


# $1 is always the recipient.
_ITEM_COLUMNS = """
    event.id,
    event.action_id,
    action.name AS action_name,
    event.event_type,
    event.twenty_company_id,
    event.twenty_person_id,
    event.payload,
    event.occurred_at,
    recipient.read_at,
    assignment.id AS assignment_id,
    actor.display_name AS actor_display_name,
    COALESCE(
        commitment.customer_snapshot ->> 'displayName',
        party.display_name
    ) AS party_display_name
"""
_ITEM_JOINS = """
    JOIN charity_action AS action
      ON action.id = event.action_id
    LEFT JOIN acquisition_assignment AS assignment
      ON assignment.action_id = event.action_id
     AND assignment.acquirer_user_id = recipient.user_id
     AND assignment.status <> 'handed_over'
     AND assignment.twenty_company_id
         IS NOT DISTINCT FROM event.twenty_company_id
     AND assignment.twenty_person_id
         IS NOT DISTINCT FROM event.twenty_person_id
    LEFT JOIN user_account AS actor
      ON actor.id = (event.payload ->> 'actorUserId')::uuid
    LEFT JOIN commitment
      ON commitment.id = (event.payload ->> 'commitmentId')::uuid
    LEFT JOIN sponsor_search_entry AS party
      ON party.twenty_id
         = COALESCE(event.twenty_company_id, event.twenty_person_id)
     AND party.party_kind = CASE
         WHEN event.twenty_company_id IS NOT NULL THEN 'company'
         ELSE 'person'
     END
"""


def _visible(evaluated_at: str) -> str:
    """The recipient may still see the event, which names one party.

    Being a recipient is not enough: after a handover the former acquirer has
    no right to the sponsor any more. Own records stay visible.
    """

    return f"""
        num_nonnulls(event.twenty_company_id, event.twenty_person_id) = 1
        AND EXISTS (
            SELECT 1
            FROM action_membership AS membership
            WHERE membership.action_id = event.action_id
              AND membership.user_id = recipient.user_id
              AND (
                membership.role = 'charity_admin'
                OR (
                    membership.role = 'acquirer'
                    AND (
                        event.payload ->> 'actorUserId' = recipient.user_id::text
                        OR EXISTS (
                            SELECT 1
                            FROM acquisition_assignment AS own
                            WHERE own.action_id = event.action_id
                              AND own.acquirer_user_id = recipient.user_id
                              AND own.status <> 'handed_over'
                              AND own.twenty_company_id
                                  IS NOT DISTINCT FROM event.twenty_company_id
                              AND own.twenty_person_id
                                  IS NOT DISTINCT FROM event.twenty_person_id
                        )
                    )
                )
              )
              AND membership.active_from <= {evaluated_at}
              AND (
                membership.active_until IS NULL
                OR membership.active_until > {evaluated_at}
              )
        )
    """


_ALL_TYPES = [item.value for item in ActivityEventType]


class AsyncpgActivityFeedRepository:
    def __init__(self, pool: asyncpg.Pool[Any]) -> None:
        self._pool = pool

    async def list_for_recipient(
        self,
        *,
        recipient_user_id: UUID,
        status: ActivityFeedStatus,
        events: ActivityFeedEvents,
        offset: int,
        limit: int,
        evaluated_at: datetime,
    ) -> tuple[tuple[StoredActivityFeedItem, ...], int, int]:
        shown = [item.value for item in events.shown]
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                counts = await connection.fetchrow(
                    f"""
                    SELECT
                        count(*) FILTER (
                            WHERE event.event_type = ANY($3::text[])
                        ) AS total,
                        count(*) FILTER (
                            WHERE recipient.read_at IS NULL
                        ) AS unread_count
                    FROM activity_event AS event
                    JOIN activity_event_recipient AS recipient
                      ON recipient.activity_event_id = event.id
                    WHERE recipient.user_id = $1
                      AND event.event_type = ANY($4::text[])
                      AND {_visible("$2")}
                    """,
                    recipient_user_id,
                    evaluated_at,
                    shown,
                    [item.value for item in events.counted],
                )
                rows = await connection.fetch(
                    f"""
                    SELECT {_ITEM_COLUMNS}
                    FROM activity_event AS event
                    JOIN activity_event_recipient AS recipient
                      ON recipient.activity_event_id = event.id
                    {_ITEM_JOINS}
                    WHERE recipient.user_id = $1
                      AND event.event_type = ANY($6::text[])
                      AND {_visible("$3")}
                      AND ($2 = 'all' OR recipient.read_at IS NULL)
                    ORDER BY event.occurred_at DESC, event.id DESC
                    OFFSET $4
                    LIMIT $5
                    """,
                    recipient_user_id,
                    status.value,
                    evaluated_at,
                    offset,
                    limit,
                    shown,
                )
        return (
            tuple(self._stored(row) for row in rows),
            int(counts["total"]) if counts is not None else 0,
            int(counts["unread_count"]) if counts is not None else 0,
        )

    async def set_read_state(
        self,
        *,
        event_id: UUID,
        recipient_user_id: UUID,
        read_at: datetime | None,
        evaluated_at: datetime,
    ) -> StoredActivityFeedItem | None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                updated = await connection.fetchval(
                    f"""
                    UPDATE activity_event_recipient AS recipient
                    SET read_at = $3
                    FROM activity_event AS event
                    WHERE recipient.activity_event_id = $2
                      AND recipient.user_id = $1
                      AND event.id = recipient.activity_event_id
                      AND event.event_type = ANY($5::text[])
                      AND {_visible("$4")}
                    RETURNING true
                    """,
                    recipient_user_id,
                    event_id,
                    read_at,
                    evaluated_at,
                    _ALL_TYPES,
                )
                if not updated:
                    return None
                row = await connection.fetchrow(
                    f"""
                    SELECT {_ITEM_COLUMNS}
                    FROM activity_event AS event
                    JOIN activity_event_recipient AS recipient
                      ON recipient.activity_event_id = event.id
                     AND recipient.user_id = $1
                    {_ITEM_JOINS}
                    WHERE event.id = $2
                    """,
                    recipient_user_id,
                    event_id,
                )
        return self._stored(row) if row is not None else None

    async def mark_all_read(
        self,
        *,
        recipient_user_id: UUID,
        events: ActivityFeedEvents,
        read_at: datetime,
        evaluated_at: datetime,
    ) -> int:
        # The same visibility as the list.
        async with self._pool.acquire() as connection:
            result = await connection.execute(
                f"""
                UPDATE activity_event_recipient AS recipient
                SET read_at = $2
                FROM activity_event AS event
                WHERE recipient.user_id = $1
                  AND recipient.read_at IS NULL
                  AND event.id = recipient.activity_event_id
                  AND event.event_type = ANY($4::text[])
                  AND {_visible("$3")}
                """,
                recipient_user_id,
                read_at,
                evaluated_at,
                [item.value for item in events.counted],
            )
        return int(result.split()[-1])

    @staticmethod
    def _stored(row: asyncpg.Record) -> StoredActivityFeedItem:
        company_id = row["twenty_company_id"]
        person_id = row["twenty_person_id"]
        if (company_id is None) == (person_id is None):
            raise RuntimeError(
                "ActivityEvent muss genau eine Twenty-Partei referenzieren."
            )
        return StoredActivityFeedItem(
            id=row["id"],
            action_id=row["action_id"],
            action_name=str(row["action_name"]),
            event_type=str(row["event_type"]),
            party_kind="company" if company_id is not None else "person",
            party_id=company_id if company_id is not None else person_id,
            payload=_payload(row["payload"]),
            assignment_id=row["assignment_id"],
            occurred_at=row["occurred_at"],
            read_at=row["read_at"],
            party_display_name=row["party_display_name"],
            actor_display_name=row["actor_display_name"],
        )
