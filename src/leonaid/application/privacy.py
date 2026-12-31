"""Privacy evidence, suppression and data-subject workflow orchestration."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID

from leonaid.application.errors import Conflict, ResourceNotFound
from leonaid.application.policies import require_privacy_access
from leonaid.domain.identity import IdentityPrincipal
from leonaid.domain.privacy import (
    PrivacyReference,
    ContactChannel,
    ConsentRecord,
    PrivacyErasureResult,
    PrivacyPurpose,
    PrivacySubjectReport,
    normalize_recipient,
)

OPEN_LEGAL_DECISIONS = (
    "Löschung im Twenty-CRM und Benachrichtigung von Empfängern operationalisieren.",
    "Automatisierten Fristablauf und nachweisbare Löschläufe operationalisieren.",
)


class PrivacySubjectContributor(Protocol):
    """Personal data a business module keeps, found and erased by e-mail.

    Both calls run on the privacy transaction's connection, so the report and
    the erasure see the same rows and commit together with the core erasure.
    ``anonymize`` runs before core anonymizes its own rows: the orders and
    consent records still carry the e-mail address then.
    """

    async def references(
        self, connection: object, normalized_email: str
    ) -> tuple[PrivacyReference, ...]: ...

    async def anonymize(
        self, connection: object, normalized_email: str, occurred_at: datetime
    ) -> int: ...


class PrivacyRepository(Protocol):
    async def subject_report(self, normalized_email: str) -> PrivacySubjectReport: ...

    async def revoke_consent(
        self,
        *,
        consent_id: UUID,
        actor_user_id: UUID,
        reason: str,
        request_id: str,
        occurred_at: datetime,
    ) -> ConsentRecord | None: ...

    async def revoke_photo_consent(
        self,
        *,
        commitment_id: UUID,
        actor_user_id: UUID,
        reason: str,
        request_id: str,
        occurred_at: datetime,
    ) -> bool: ...

    async def erase_subject(
        self,
        *,
        normalized_email: str,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
        open_decisions: tuple[str, ...],
    ) -> PrivacyErasureResult | None: ...

    async def suppressed_channels(
        self,
        recipients: tuple[tuple[str, ContactChannel], ...],
        *,
        purpose: PrivacyPurpose,
    ) -> frozenset[tuple[str, ContactChannel]]: ...


def _revocation_reason(value: str) -> str:
    reason = " ".join(value.split())
    if not reason or len(reason) > 500:
        raise Conflict(
            "privacy_revocation_reason_invalid",
            "Bitte geben Sie einen kurzen, nachvollziehbaren Sperrgrund an.",
        )
    return reason


class PrivacyService:
    def __init__(self, repository: PrivacyRepository) -> None:
        self._repository = repository

    async def lookup(
        self,
        actor: IdentityPrincipal,
        *,
        email: str,
    ) -> PrivacySubjectReport:
        require_privacy_access(actor)
        normalized = normalize_recipient(email, ContactChannel.EMAIL)
        return await self._repository.subject_report(normalized)

    async def export(
        self,
        actor: IdentityPrincipal,
        *,
        email: str,
    ) -> PrivacySubjectReport:
        require_privacy_access(actor)
        normalized = normalize_recipient(email, ContactChannel.EMAIL)
        report = await self._repository.subject_report(normalized)
        if not report.found:
            raise ResourceNotFound(
                "privacy_subject_not_found",
                "Zu dieser E-Mail-Adresse wurden keine LeonAid-Daten gefunden.",
            )
        return report

    async def revoke(
        self,
        actor: IdentityPrincipal,
        *,
        consent_id: UUID,
        reason: str,
        request_id: str,
    ) -> ConsentRecord:
        require_privacy_access(actor)
        normalized_reason = _revocation_reason(reason)
        consent = await self._repository.revoke_consent(
            consent_id=consent_id,
            actor_user_id=actor.account.id,
            reason=normalized_reason,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )
        if consent is None:
            raise ResourceNotFound(
                "privacy_consent_not_found",
                "Der Nachweis wurde nicht gefunden.",
            )
        return consent

    async def revoke_photo_consent(
        self,
        actor: IdentityPrincipal,
        *,
        commitment_id: UUID,
        reason: str,
        request_id: str,
    ) -> None:
        """Withdraw the buyer's consent to photos of this delivery."""

        require_privacy_access(actor)
        if not await self._repository.revoke_photo_consent(
            commitment_id=commitment_id,
            actor_user_id=actor.account.id,
            reason=_revocation_reason(reason),
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        ):
            raise ResourceNotFound(
                "privacy_consent_not_found",
                "Der Nachweis wurde nicht gefunden.",
            )

    async def erase(
        self,
        actor: IdentityPrincipal,
        *,
        email: str,
        confirmation: str,
        request_id: str,
    ) -> PrivacyErasureResult:
        require_privacy_access(actor)
        normalized = normalize_recipient(email, ContactChannel.EMAIL)
        if confirmation != normalized:
            raise Conflict(
                "privacy_erasure_confirmation_mismatch",
                "Bitte bestätigen Sie die Löschung mit der exakt eingegebenen "
                "E-Mail-Adresse.",
            )
        result = await self._repository.erase_subject(
            normalized_email=normalized,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
            open_decisions=OPEN_LEGAL_DECISIONS,
        )
        if result is None:
            raise ResourceNotFound(
                "privacy_subject_not_found",
                "Zu dieser E-Mail-Adresse wurden keine LeonAid-Daten gefunden.",
            )
        return result

    async def suppressed_channels(
        self,
        recipients: tuple[tuple[str, ContactChannel], ...],
        *,
        purpose: PrivacyPurpose = PrivacyPurpose.ACQUISITION,
    ) -> frozenset[tuple[str, ContactChannel]]:
        normalized = tuple(
            (normalize_recipient(value, channel), channel)
            for value, channel in recipients
            if value
        )
        if not normalized:
            return frozenset()
        return await self._repository.suppressed_channels(
            normalized,
            purpose=purpose,
        )
