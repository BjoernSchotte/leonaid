"""Neutral CharityAction aggregate and lifecycle rules."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from leonaid.domain.errors import DomainInvariantError

ACTION_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PRESENTATION_THEME_MAX_LENGTH = 64
RESERVED_PUBLIC_ALIASES = frozenset(
    {
        "_health",
        "_actions",
        "_astro",
        "_campaign-assets",
        "_emdash",
        "_image",
        "_server-islands",
        "admin",
        "api",
        "app",
        "archive",
        "campaigns",
        "crm",
        "email-change",
        "fresh-login",
        "health",
        "invite",
        "login",
        "mail",
        "mailing",
    }
)


class CharityActionStatus(StrEnum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"


# Editions that ran: their public page stays as a record (archive route).
FINISHED_ACTION_STATUSES: frozenset[CharityActionStatus] = frozenset(
    {CharityActionStatus.COMPLETED, CharityActionStatus.ARCHIVED}
)


ALLOWED_ACTION_TRANSITIONS: dict[
    CharityActionStatus,
    frozenset[CharityActionStatus],
] = {
    CharityActionStatus.DRAFT: frozenset({CharityActionStatus.SCHEDULED}),
    CharityActionStatus.SCHEDULED: frozenset(
        {CharityActionStatus.DRAFT, CharityActionStatus.ACTIVE}
    ),
    CharityActionStatus.ACTIVE: frozenset({CharityActionStatus.COMPLETED}),
    CharityActionStatus.COMPLETED: frozenset({CharityActionStatus.ARCHIVED}),
    CharityActionStatus.ARCHIVED: frozenset(),
}


class ActionCapability(StrEnum):
    ACQUISITION = "acquisition"
    OFFERINGS = "offerings"
    ORDERING = "ordering"
    INVOICING = "invoicing"
    # Physical hand-over of ordered goods: delivery windows, delivery
    # recipients and the driver role. Requires ORDERING.
    DELIVERY = "delivery"
    # Money given without anything in return, with its own documents
    # (ADR-0016). Depends on no other capability.
    DONATIONS = "donations"


def capability_dependency_problem(
    capabilities: frozenset[ActionCapability],
) -> DomainInvariantError | None:
    """Return the first violated capability dependency, if any."""
    if (
        ActionCapability.ORDERING in capabilities
        and ActionCapability.OFFERINGS not in capabilities
    ):
        return DomainInvariantError(
            "action_capability_dependency_invalid",
            "Bestellungen benötigen die Capability Angebote.",
        )
    if (
        ActionCapability.DELIVERY in capabilities
        and ActionCapability.ORDERING not in capabilities
    ):
        return DomainInvariantError(
            "action_capability_dependency_invalid",
            "Auslieferung benötigt die Capability Bestellungen.",
        )
    return None


@dataclass(frozen=True, slots=True)
class PublicationWindow:
    starts_at: datetime
    ends_at: datetime

    def __post_init__(self) -> None:
        if self.starts_at.utcoffset() is None or self.ends_at.utcoffset() is None:
            raise DomainInvariantError(
                "action_publication_timezone_required",
                "Das Publikationsfenster benötigt eine eindeutige Zeitzone.",
            )
        if self.starts_at > self.ends_at:
            raise DomainInvariantError(
                "action_publication_period_invalid",
                "Der Publikationsbeginn darf nicht nach dem Publikationsende liegen.",
            )


@dataclass(frozen=True, slots=True)
class PublicActionAlias:
    value: str

    def __post_init__(self) -> None:
        if not ACTION_SLUG.fullmatch(self.value):
            raise DomainInvariantError(
                "action_public_alias_invalid",
                "Der öffentliche Alias muss ein URL-tauglicher Slug sein.",
            )
        if self.value in RESERVED_PUBLIC_ALIASES:
            raise DomainInvariantError(
                "action_public_alias_reserved",
                "Dieser öffentliche Alias ist für LeonAid reserviert.",
            )


@dataclass(frozen=True, slots=True)
class AdministratorOption:
    user_id: UUID
    display_name: str
    email: str
    is_available: bool
    is_responsible: bool

    def __post_init__(self) -> None:
        if not self.display_name.strip() or not self.email.strip():
            raise DomainInvariantError(
                "action_administrator_identity_incomplete",
                "Ein verantwortliches Mitglied benötigt Name und Login-E-Mail.",
            )


@dataclass(frozen=True, slots=True)
class ActionGoal:
    goal_value: Decimal | None
    actual_value: Decimal
    unit: str | None
    currency: str | None = None

    def __post_init__(self) -> None:
        if self.goal_value is not None and self.goal_value < 0:
            raise DomainInvariantError(
                "action_goal_negative",
                "Der Zielwert darf nicht negativ sein.",
            )
        if self.actual_value < 0:
            raise DomainInvariantError(
                "action_actual_negative",
                "Der Ist-Wert darf nicht negativ sein.",
            )
        if (self.goal_value is None) != (self.unit is None):
            raise DomainInvariantError(
                "action_goal_unit_incomplete",
                "Zielwert und Einheit müssen gemeinsam gepflegt werden.",
            )
        if self.unit is not None and not self.unit.strip():
            raise DomainInvariantError(
                "action_goal_unit_empty",
                "Die Zieleinheit darf nicht leer sein.",
            )
        for value, code, label in (
            (self.goal_value, "action_goal_precision", "Zielwert"),
            (self.actual_value, "action_actual_precision", "Ist-Wert"),
        ):
            if value is None:
                continue
            exponent = value.as_tuple().exponent
            if isinstance(exponent, int) and exponent < -4:
                raise DomainInvariantError(
                    code,
                    f"Der {label} darf höchstens vier Nachkommastellen haben.",
                )
        if self.currency is not None and (
            len(self.currency) != 3 or not self.currency.isalpha()
        ):
            raise DomainInvariantError(
                "action_currency_invalid",
                "Die Währung muss aus drei Buchstaben bestehen.",
            )
        if self.currency is not None and self.currency != self.currency.upper():
            raise DomainInvariantError(
                "action_currency_invalid",
                "Die Währung muss großgeschrieben sein.",
            )


@dataclass(frozen=True, slots=True)
class Beneficiary:
    id: UUID
    action_id: UUID
    organization_name: str
    public_description: str
    sort_order: int

    def __post_init__(self) -> None:
        if not self.organization_name.strip():
            raise DomainInvariantError(
                "beneficiary_name_empty",
                "Der Name eines Begünstigten darf nicht leer sein.",
            )
        if not self.public_description.strip():
            raise DomainInvariantError(
                "beneficiary_description_empty",
                "Die öffentliche Beschreibung eines Begünstigten darf nicht leer sein.",
            )
        if self.sort_order < 0:
            raise DomainInvariantError(
                "beneficiary_sort_order_negative",
                "Die Reihenfolge eines Begünstigten darf nicht negativ sein.",
            )


@dataclass(frozen=True, slots=True)
class CharityAction:
    id: UUID
    carrier_name: str
    name: str
    purpose: str
    status: CharityActionStatus
    starts_on: date
    ends_on: date
    archive_slug: str
    capabilities: frozenset[ActionCapability]
    beneficiaries: tuple[Beneficiary, ...]
    goal: ActionGoal
    publication_window: PublicationWindow | None = None
    revision: int = 1
    # Public presentation theme key. Purely visual: the
    # public renderers resolve it in their theme registry and fall back to the
    # neutral LeonAid look for unknown or missing keys.
    presentation_theme: str | None = None

    def __post_init__(self) -> None:
        if self.presentation_theme is not None and (
            len(self.presentation_theme) > PRESENTATION_THEME_MAX_LENGTH
            or not ACTION_SLUG.fullmatch(self.presentation_theme)
        ):
            raise DomainInvariantError(
                "action_presentation_theme_invalid",
                "Das Erscheinungsbild muss ein URL-tauglicher Schlüssel sein.",
            )
        for value, code, message in (
            (
                self.carrier_name,
                "action_carrier_empty",
                "Der Trägername darf nicht leer sein.",
            ),
            (self.name, "action_name_empty", "Der Aktionsname darf nicht leer sein."),
            (
                self.purpose,
                "action_purpose_empty",
                "Der Aktionszweck darf nicht leer sein.",
            ),
            (
                self.archive_slug,
                "action_archive_slug_empty",
                "Der Archiv-Slug darf nicht leer sein.",
            ),
        ):
            if not value.strip():
                raise DomainInvariantError(code, message)
        if not ACTION_SLUG.fullmatch(self.archive_slug):
            raise DomainInvariantError(
                "action_archive_slug_invalid",
                "Der Archiv-Slug muss ein URL-tauglicher Slug sein.",
            )
        if self.starts_on > self.ends_on:
            raise DomainInvariantError(
                "action_period_invalid",
                "Der Aktionsbeginn darf nicht nach dem Aktionsende liegen.",
            )
        if self.revision <= 0:
            raise DomainInvariantError(
                "action_revision_invalid",
                "Die Aktionsrevision muss positiv sein.",
            )
        if not self.beneficiaries:
            raise DomainInvariantError(
                "action_beneficiary_required",
                "Eine Charity-Aktion benötigt mindestens einen Begünstigten.",
            )
        if any(item.action_id != self.id for item in self.beneficiaries):
            raise DomainInvariantError(
                "action_beneficiary_mismatch",
                "Alle Begünstigten müssen zur Charity-Aktion gehören.",
            )
        normalized_names = [
            " ".join(item.organization_name.split()).casefold()
            for item in self.beneficiaries
        ]
        if len(normalized_names) != len(set(normalized_names)):
            raise DomainInvariantError(
                "action_beneficiary_duplicate",
                "Begünstigte dürfen innerhalb einer Aktion nicht doppelt vorkommen.",
            )
        problem = capability_dependency_problem(self.capabilities)
        if problem is not None:
            raise problem

    def transition_to(self, target: CharityActionStatus) -> CharityAction:
        if target is self.status:
            return self
        if target not in ALLOWED_ACTION_TRANSITIONS[self.status]:
            raise DomainInvariantError(
                "action_status_transition_invalid",
                f"Der Aktionsstatus darf nicht von {self.status.value} "
                f"nach {target.value} wechseln.",
            )
        return replace(self, status=target)

    def with_details(
        self,
        *,
        carrier_name: str,
        name: str,
        purpose: str,
        starts_on: date,
        ends_on: date,
    ) -> CharityAction:
        self._require_mutable()
        return replace(
            self,
            carrier_name=carrier_name,
            name=name,
            purpose=purpose,
            starts_on=starts_on,
            ends_on=ends_on,
        )

    def with_publication_window(
        self,
        publication_window: PublicationWindow | None,
    ) -> CharityAction:
        self._require_mutable()
        return replace(self, publication_window=publication_window)

    def is_published_at(self, evaluated_at: datetime) -> bool:
        if evaluated_at.utcoffset() is None:
            raise DomainInvariantError(
                "action_publication_evaluation_timezone_required",
                "Die Publikationsprüfung benötigt eine eindeutige Zeitzone.",
            )
        window = self.publication_window
        return (
            self.status is CharityActionStatus.ACTIVE
            and window is not None
            and window.starts_at <= evaluated_at <= window.ends_at
        )

    def with_goal(self, goal: ActionGoal) -> CharityAction:
        self._require_mutable()
        return replace(self, goal=goal)

    def with_capabilities(
        self,
        capabilities: frozenset[ActionCapability],
    ) -> CharityAction:
        if self.status not in {
            CharityActionStatus.DRAFT,
            CharityActionStatus.SCHEDULED,
        }:
            raise DomainInvariantError(
                "action_capabilities_locked",
                "Capabilities können nur im Entwurf oder in der Planung geändert werden.",
            )
        return replace(self, capabilities=capabilities)

    def with_beneficiaries(
        self,
        beneficiaries: tuple[Beneficiary, ...],
    ) -> CharityAction:
        self._require_mutable()
        return replace(self, beneficiaries=beneficiaries)

    def next_revision(self) -> CharityAction:
        return replace(self, revision=self.revision + 1)

    def require_mutable(self) -> None:
        """Archived actions stay as they are; every change is refused."""

        self._require_mutable()

    def _require_mutable(self) -> None:
        if self.status is CharityActionStatus.ARCHIVED:
            raise DomainInvariantError(
                "action_archived_immutable",
                "Eine archivierte Charity-Aktion kann nicht mehr geändert werden.",
            )


@dataclass(frozen=True, slots=True)
class ActionManagementState:
    action: CharityAction
    public_alias: PublicActionAlias | None
    administrator_options: tuple[AdministratorOption, ...]

    def __post_init__(self) -> None:
        identifiers = [item.user_id for item in self.administrator_options]
        if len(identifiers) != len(set(identifiers)):
            raise DomainInvariantError(
                "action_administrator_duplicate",
                "Ein Mitglied darf in der Verantwortlichen-Auswahl nur einmal vorkommen.",
            )
        if not any(item.is_responsible for item in self.administrator_options):
            raise DomainInvariantError(
                "action_responsible_administrator_required",
                "Eine Charity-Aktion benötigt mindestens einen verantwortlichen Admin.",
            )
