"""Administration of versioned legal and privacy configuration."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from leonaid.application.errors import Conflict, ResourceNotFound
from leonaid.application.policies import require_system_admin
from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.girocode import iban_checksum_valid
from leonaid.domain.identity import IdentityPrincipal
from leonaid.domain.legal_configuration import (
    EVIDENCE_ID,
    LATER_OPTIONAL_FIELDS,
    LATER_OPTIONAL_NESTED_FIELDS,
    LegalConfigurationDraft,
    LegalConfigurationState,
    LegalConfigurationVersion,
)

BERLIN = ZoneInfo("Europe/Berlin")


class LegalConfigurationRepository(Protocol):
    async def state(self) -> LegalConfigurationState: ...

    async def active_configuration(self) -> LegalConfigurationVersion | None: ...

    async def save_draft(
        self,
        *,
        configuration: LegalConfigurationDraft,
        actor_user_id: UUID,
        expected_revision: int,
        request_id: str,
        occurred_at: datetime,
    ) -> LegalConfigurationState: ...

    async def approve(
        self,
        *,
        version_id: UUID,
        actor_user_id: UUID,
        evidence_id: str,
        expected_revision: int,
        request_id: str,
        occurred_at: datetime,
    ) -> LegalConfigurationState: ...

    async def activate(
        self,
        *,
        version_id: UUID,
        actor_user_id: UUID,
        expected_revision: int,
        request_id: str,
        occurred_at: datetime,
    ) -> LegalConfigurationState: ...


def generated_evidence_id(version: int, occurred_at: datetime) -> str:
    """The approval evidence id the server records when the client sends none."""
    return f"EVID-LEG-{version:03d}-{occurred_at.astimezone(BERLIN):%Y%m%d}"


class LegalConfigurationService:
    def __init__(
        self,
        repository: LegalConfigurationRepository,
        *,
        production: bool,
    ) -> None:
        self._repository = repository
        self._production = production

    @property
    def production(self) -> bool:
        return self._production

    async def state(
        self,
        actor: IdentityPrincipal,
    ) -> LegalConfigurationState:
        require_system_admin(actor)
        return await self._repository.state()

    async def active_configuration(self) -> LegalConfigurationVersion | None:
        """Return the active baseline for server-side fachliche consumers."""
        return await self._repository.active_configuration()

    async def save_draft(
        self,
        actor: IdentityPrincipal,
        *,
        configuration: LegalConfigurationDraft,
        expected_revision: int,
        request_id: str,
        omitted_fields: frozenset[str] = frozenset(),
    ) -> LegalConfigurationState:
        """Save a new draft version.

        `omitted_fields` names request fields the client did not send. For
        fields added after the first contract an omission means "keep the
        previous version's value" (an admin app from before the update), not
        "clear it"; the previous version is the open draft, else the active one.
        Nested ones are named ``issuer.logo``, ``donations.logo`` and
        ``donations.legal_name_addition`` there.
        """
        require_system_admin(actor)
        if expected_revision < 1:
            raise Conflict(
                "legal_configuration_revision_invalid",
                "Bitte laden Sie die Konfiguration neu und versuchen Sie es erneut.",
            )
        carried = omitted_fields & LATER_OPTIONAL_FIELDS
        nested = omitted_fields & LATER_OPTIONAL_NESTED_FIELDS
        if carried or nested:
            state = await self._repository.state()
            previous = state.draft or state.active
            if previous is not None:
                configuration = replace(
                    configuration,
                    **{
                        name: getattr(previous.configuration, name)
                        for name in sorted(carried)
                    },
                )
                configuration = _carry_nested(
                    configuration, previous.configuration, nested
                )
        _require_iban_checksums(configuration)
        return await self._repository.save_draft(
            configuration=configuration,
            actor_user_id=actor.account.id,
            expected_revision=expected_revision,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )

    async def approve(
        self,
        actor: IdentityPrincipal,
        *,
        version_id: UUID,
        evidence_id: str | None,
        expected_revision: int,
        request_id: str,
    ) -> LegalConfigurationState:
        """Approve the open draft.

        Any system admin may approve, including the draft's author (owner
        decision 2026-12-28, ADR-0018); the audit events name the actor of
        each step. Without an evidence id the server records
        `EVID-LEG-<version>-<YYYYMMDD>`.
        """
        require_system_admin(actor)
        if evidence_id is not None and EVIDENCE_ID.fullmatch(evidence_id) is None:
            raise Conflict(
                "legal_approval_evidence_invalid",
                "Die Evidence-ID der Freigabe ist ungültig.",
            )
        state = await self._repository.state()
        if state.draft is None or state.draft.id != version_id:
            raise ResourceNotFound(
                "legal_configuration_draft_not_found",
                "Der freizugebende Entwurf ist nicht mehr aktuell.",
            )
        occurred_at = datetime.now(timezone.utc)
        return await self._repository.approve(
            version_id=version_id,
            actor_user_id=actor.account.id,
            evidence_id=evidence_id
            or generated_evidence_id(state.draft.version, occurred_at),
            expected_revision=expected_revision,
            request_id=request_id,
            occurred_at=occurred_at,
        )

    async def activate(
        self,
        actor: IdentityPrincipal,
        *,
        version_id: UUID,
        expected_revision: int,
        request_id: str,
    ) -> LegalConfigurationState:
        require_system_admin(actor)
        state = await self._repository.state()
        if state.draft is None or state.draft.id != version_id:
            raise ResourceNotFound(
                "legal_configuration_draft_not_found",
                "Der zu aktivierende Entwurf ist nicht mehr aktuell.",
            )
        if state.draft_approval is None:
            raise Conflict(
                "legal_configuration_approval_required",
                "Der Entwurf muss vor der Aktivierung geprüft und freigegeben werden.",
            )
        # Only a scope LeonAid cannot serve blocks; missing legal parts are
        # warnings in the draft (activation_warnings, E-060).
        if state.draft.configuration.activation_blockers(production=self._production):
            raise Conflict(
                "legal_configuration_activation_blocked",
                "Für diesen Betrieb ist eine E-Rechnung erforderlich. "
                "Der ERP-light-Pilot wird nicht still erweitert.",
            )
        return await self._repository.activate(
            version_id=version_id,
            actor_user_id=actor.account.id,
            expected_revision=expected_revision,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )


def _carry_nested(
    configuration: LegalConfigurationDraft,
    previous: LegalConfigurationDraft,
    omitted: frozenset[str],
) -> LegalConfigurationDraft:
    """Keeps the previous nested values a client did not send (an admin app
    from before the field existed): the logos and the receiving body's
    "Zusatz zur Bezeichnung". An explicit null removes the value."""

    if "issuer.logo" in omitted:
        configuration = replace(
            configuration,
            issuer=replace(configuration.issuer, logo=previous.issuer.logo),
        )
    if configuration.donations is not None and previous.donations is not None:
        carried = {
            name: getattr(previous.donations, name)
            for name in ("logo", "legal_name_addition")
            if f"donations.{name}" in omitted
        }
        if carried:
            configuration = replace(
                configuration,
                donations=replace(configuration.donations, **carried),
            )
    return configuration


def _require_iban_checksums(configuration: LegalConfigurationDraft) -> None:
    """A new version names only IBANs with a valid check digit: invoices and
    the GiroCode of every pledge print them (ISO 13616). Stored versions are
    not checked again; they are evidence of what was in force."""

    if not iban_checksum_valid(configuration.iban):
        raise DomainInvariantError(
            "legal_iban_checksum_invalid",
            "Die IBAN des Rechnungskontos ist ungültig: Die Prüfziffer stimmt "
            "nicht. Bitte vergleichen Sie sie mit dem Kontoauszug.",
        )
    donations = configuration.donations
    if donations is not None and not iban_checksum_valid(donations.iban):
        raise DomainInvariantError(
            "donation_body_iban_checksum_invalid",
            "Die IBAN des Spendenkontos ist ungültig: Die Prüfziffer stimmt "
            "nicht. Bitte vergleichen Sie sie mit dem Kontoauszug.",
        )
