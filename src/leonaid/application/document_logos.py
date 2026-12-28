"""Upload and preview of the logos the legal configuration names.

A logo is stored once, content-addressed, before any draft refers to it.
Only a saved, approved and activated legal configuration version puts it on
documents: uploading changes nothing that is printed.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID

from leonaid.application.errors import ResourceNotFound
from leonaid.application.policies import require_system_admin
from leonaid.domain.document_logos import SHA256, CleanedLogo, DocumentLogo, clean_logo
from leonaid.domain.identity import IdentityPrincipal


class DocumentLogoRepository(Protocol):
    async def store(
        self,
        *,
        cleaned: CleanedLogo,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> DocumentLogo: ...

    async def logo(self, sha256: str) -> tuple[DocumentLogo, bytes] | None: ...


class DocumentLogoService:
    def __init__(self, repository: DocumentLogoRepository) -> None:
        self._repository = repository

    async def upload(
        self,
        actor: IdentityPrincipal,
        content: bytes,
        *,
        request_id: str,
    ) -> DocumentLogo:
        """Checks, cleans and stores an uploaded logo (system admins, as for
        the legal draft). The same picture uploaded twice is one logo."""

        require_system_admin(actor)
        cleaned = clean_logo(content)
        return await self._repository.store(
            cleaned=cleaned,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )

    async def download(
        self, actor: IdentityPrincipal, sha256: str
    ) -> tuple[DocumentLogo, bytes]:
        require_system_admin(actor)
        found = (
            await self._repository.logo(sha256)
            if SHA256.fullmatch(sha256) is not None
            else None
        )
        if found is None:
            raise ResourceNotFound(
                "document_logo_not_found", "Das Logo wurde nicht gefunden."
            )
        return found
