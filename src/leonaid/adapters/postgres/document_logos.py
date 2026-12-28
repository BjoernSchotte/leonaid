"""Logos in private object storage, registered in ``document_logo``.

The object key is the SHA-256 of the cleaned file: one picture is stored
once, however often it is uploaded, and a key never changes its content.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import asyncpg

from leonaid.application.errors import Conflict, DependencyUnavailable
from leonaid.application.object_storage import (
    ObjectLocation,
    ObjectStorage,
    ObjectStorageError,
    ObjectWrite,
)
from leonaid.domain.document_logos import CleanedLogo, DocumentLogo


def logo_entity_id(sha256: str) -> UUID:
    """The audit entity of a logo: stable, derived from its checksum."""

    return uuid5(NAMESPACE_URL, f"urn:leonaid:document-logo:{sha256}")


def logo_key(logo: DocumentLogo) -> str:
    return f"legal/logos/{logo.sha256}.{logo.extension}"


def _logo(row: asyncpg.Record) -> DocumentLogo:
    return DocumentLogo(
        sha256=str(row["sha256"]),
        media_type=str(row["media_type"]),
        width=int(row["width"]),
        height=int(row["height"]),
        size_bytes=int(row["size_bytes"]),
    )


async def require_registered_logos(
    connection: asyncpg.Connection[Any], logos: Iterable[DocumentLogo | None]
) -> None:
    """Every logo a draft names was uploaded, with exactly these data."""

    for logo in logos:
        if logo is None:
            continue
        row = await connection.fetchrow(
            "SELECT * FROM document_logo WHERE sha256 = $1", logo.sha256
        )
        if row is None or _logo(row) != logo:
            raise Conflict(
                "legal_logo_unknown",
                "Ein Logo des Entwurfs ist nicht hochgeladen worden. Bitte "
                "laden Sie es erneut hoch.",
            )


async def issuer_logo_of_version(
    connection: asyncpg.Connection[Any], version_id: UUID
) -> DocumentLogo | None:
    """The club's logo of a legal configuration version."""

    row = await connection.fetchrow(
        """
        SELECT logo.*
        FROM legal_configuration_version AS version
        JOIN document_logo AS logo ON logo.sha256 = version.issuer_logo_sha256
        WHERE version.id = $1
        """,
        version_id,
    )
    return _logo(row) if row is not None else None


class AsyncpgDocumentLogoRepository:
    def __init__(self, pool: asyncpg.Pool[Any], storage: ObjectStorage) -> None:
        self._pool = pool
        self._storage = storage

    async def store(
        self,
        *,
        cleaned: CleanedLogo,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> DocumentLogo:
        logo = cleaned.logo
        async with self._pool.acquire() as connection:
            row = await connection.fetchrow(
                "SELECT * FROM document_logo WHERE sha256 = $1", logo.sha256
            )
            if row is not None:
                return _logo(row)
        try:
            await self._storage.ensure_private_versioned_bucket()
            stored = await self._storage.put_immutable(
                ObjectWrite(
                    location=ObjectLocation(
                        bucket=self._storage.bucket, key=logo_key(logo)
                    ),
                    content=cleaned.content,
                    media_type=logo.media_type,
                    sha256=logo.sha256,
                    metadata={"purpose": "document-logo"},
                )
            )
            retrieved = await self._storage.get(stored.location)
        except ObjectStorageError as error:
            raise DependencyUnavailable(
                "document_logo_storage_unavailable",
                "Das Logo konnte nicht sicher gespeichert werden. Bitte erneut "
                "hochladen.",
            ) from error
        if retrieved.content != cleaned.content:
            raise DependencyUnavailable(
                "document_logo_integrity_failed",
                "Das gespeicherte Logo ist nicht byteidentisch lesbar.",
            )
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                inserted = await connection.fetchval(
                    """
                    INSERT INTO document_logo (
                        sha256, media_type, width, height, size_bytes,
                        storage_bucket, object_key, storage_version_id,
                        uploaded_by_user_id, uploaded_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                    ON CONFLICT (sha256) DO NOTHING
                    RETURNING true
                    """,
                    logo.sha256,
                    logo.media_type,
                    logo.width,
                    logo.height,
                    logo.size_bytes,
                    stored.location.bucket,
                    stored.location.key,
                    stored.location.version_id,
                    actor_user_id,
                    occurred_at,
                )
                if inserted:
                    await connection.execute(
                        """
                        INSERT INTO audit_event (
                            id, action_id, actor_user_id, event_type,
                            entity_type, entity_id, request_id, payload,
                            occurred_at
                        )
                        VALUES ($1, NULL, $2, 'document_logo_uploaded',
                                'document_logo', $3, $4, $5::jsonb, $6)
                        """,
                        uuid4(),
                        actor_user_id,
                        logo_entity_id(logo.sha256),
                        request_id,
                        json.dumps(logo.payload(), separators=(",", ":")),
                        occurred_at,
                    )
        return logo

    async def logo(self, sha256: str) -> tuple[DocumentLogo, bytes] | None:
        async with self._pool.acquire() as connection:
            row = await connection.fetchrow(
                "SELECT * FROM document_logo WHERE sha256 = $1", sha256
            )
        if row is None:
            return None
        logo = _logo(row)
        return logo, await self._content(row, logo)

    async def logo_contents(
        self, logos: Iterable[DocumentLogo | None]
    ) -> dict[str, bytes]:
        """``DocumentLogoContents``: the files a snapshot names, checked."""

        wanted = {logo.sha256: logo for logo in logos if logo is not None}
        if not wanted:
            return {}
        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                "SELECT * FROM document_logo WHERE sha256 = ANY($1::text[])",
                sorted(wanted),
            )
        found = {str(row["sha256"]): row for row in rows}
        contents: dict[str, bytes] = {}
        for sha256, logo in sorted(wanted.items()):
            row = found.get(sha256)
            if row is None or _logo(row) != logo:
                raise RuntimeError(
                    "Ein Logo des Dokuments ist nicht registriert; das Dokument "
                    "wird nicht ohne sein Logo erzeugt."
                )
            contents[sha256] = await self._content(row, logo)
        return contents

    async def _content(self, row: asyncpg.Record, logo: DocumentLogo) -> bytes:
        retrieved = await self._storage.get(
            ObjectLocation(
                bucket=str(row["storage_bucket"]),
                key=str(row["object_key"]),
                version_id=str(row["storage_version_id"]),
            )
        )
        if (
            retrieved.stored.sha256 != logo.sha256
            or retrieved.stored.size_bytes != logo.size_bytes
        ):
            raise RuntimeError("Das gespeicherte Logo verletzt seine Prüfsumme.")
        return retrieved.content
