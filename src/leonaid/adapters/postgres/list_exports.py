"""asyncpg reads and the audit record of the admin list exports."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from leonaid.application.list_exports import (
    EXPORT_EVENT_TYPE,
    ExportFormat,
    ExportList,
)


class AsyncpgListExportRepository:
    def __init__(self, pool: asyncpg.Pool[Any]) -> None:
        self._pool = pool

    async def action_slug(self, action_id: UUID) -> str | None:
        value = await self._pool.fetchval(
            "SELECT archive_slug FROM charity_action WHERE id = $1", action_id
        )
        return str(value) if value is not None else None

    async def delivers(self, action_id: UUID) -> bool:
        return bool(
            await self._pool.fetchval(
                "SELECT enabled FROM action_delivery_configuration"
                " WHERE action_id = $1",
                action_id,
            )
        )

    async def order_numbers(
        self, action_id: UUID, commitment_ids: Sequence[UUID]
    ) -> Mapping[UUID, str]:
        if not commitment_ids:
            return {}
        rows = await self._pool.fetch(
            """
            SELECT id, public_reference
            FROM commitment
            WHERE action_id = $1 AND id = ANY($2::uuid[])
            """,
            action_id,
            list(set(commitment_ids)),
        )
        return {row["id"]: str(row["public_reference"]) for row in rows}

    async def record_export(
        self,
        *,
        action_id: UUID,
        actor_user_id: UUID,
        request_id: str,
        export_list: ExportList,
        export_format: ExportFormat,
        rows: int,
        occurred_at: datetime,
    ) -> None:
        await self._pool.execute(
            """
            INSERT INTO audit_event (
                id, action_id, actor_user_id, event_type, entity_type,
                entity_id, request_id, payload, occurred_at
            )
            VALUES ($1, $2, $3, $4, 'charity_action', $2, $5, $6::jsonb, $7)
            """,
            uuid4(),
            action_id,
            actor_user_id,
            EXPORT_EVENT_TYPE,
            request_id,
            json.dumps(
                {
                    "list": export_list.value,
                    "format": export_format.value,
                    "rows": rows,
                },
                separators=(",", ":"),
            ),
            occurred_at,
        )
