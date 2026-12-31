"""CharityAction application service and persistence port."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Protocol, Sequence
from uuid import UUID, uuid4

from leonaid.application.errors import Conflict, PermissionDenied, ResourceNotFound
from leonaid.application.policies import (
    concealed_resource,
    require_action_creator,
    require_action_manager,
)
from leonaid.domain.action_templates import (
    ActionConfiguration,
    ActionTemplate,
    ActionTemplateKey,
    ConfiguredOffering,
    ConfiguredOrderForm,
    OfferingStatus,
    OfferingUnit,
    TemplateOffering,
)
from leonaid.domain.actions import (
    ActionManagementState,
    ActionCapability,
    ActionGoal,
    Beneficiary,
    CharityAction,
    CharityActionStatus,
    FINISHED_ACTION_STATUSES,
    PublicationWindow,
    PublicActionAlias,
)
from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.identity import ActionRole, IdentityPrincipal


@dataclass(frozen=True, slots=True)
class ActionSummary:
    """One row of the "Aktionen verwalten" list."""

    id: UUID
    name: str
    status: CharityActionStatus
    starts_on: date
    ends_on: date
    # The template's display name ("Krapfentaxi", "Leere Charity-Aktion");
    # None only for actions without a template snapshot.
    template_name: str | None
    # Display names of the active charity admins (the action's leads).
    lead_names: tuple[str, ...]
    goal: ActionGoal


@dataclass(frozen=True, slots=True)
class BeneficiaryDraft:
    organization_name: str
    public_description: str


@dataclass(frozen=True, slots=True)
class OfferingDraft:
    """One offering of the action as the manager edits it (E-068).

    `id` names an existing offering; None adds one. `active` false keeps an
    offering for its orders but takes it off the order forms. The period
    is the order deadline: outside it the forms do not offer it.
    """

    id: UUID | None
    code: str
    name: str
    unit: OfferingUnit
    pieces_per_unit: int | None
    unit_price_minor: int
    currency: str
    active: bool
    available_from: datetime | None
    available_until: datetime | None
    donation_share_minor: int | None = None


@dataclass(frozen=True, slots=True)
class CreateActionDraft:
    carrier_name: str
    name: str
    purpose: str
    starts_on: date
    ends_on: date
    archive_slug: str
    capabilities: tuple[ActionCapability, ...]
    beneficiaries: tuple[BeneficiaryDraft, ...]
    goal: ActionGoal


@dataclass(frozen=True, slots=True)
class CreateActionFromTemplateDraft:
    template_key: ActionTemplateKey
    template_version: int | None
    carrier_name: str
    name: str
    purpose: str
    starts_on: date
    ends_on: date
    archive_slug: str
    beneficiaries: tuple[BeneficiaryDraft, ...]
    goal: ActionGoal


@dataclass(frozen=True, slots=True)
class CopyActionDraft:
    name: str
    starts_on: date
    ends_on: date
    archive_slug: str


@dataclass(frozen=True, slots=True)
class UpdateActionDetailsDraft:
    carrier_name: str
    name: str
    purpose: str
    starts_on: date
    ends_on: date


class PublicActionRouteKind(StrEnum):
    ALIAS = "alias"
    ARCHIVE = "archive"
    CAMPAIGN = "campaign"


class PublicActionAvailability(StrEnum):
    PUBLISHED = "published"
    INACTIVE = "inactive"
    ARCHIVE = "archive"


@dataclass(frozen=True, slots=True)
class PublicActionRoute:
    route_kind: PublicActionRouteKind
    route_value: str
    route_path: str
    canonical_path: str
    availability: PublicActionAvailability
    submissions_allowed: bool
    action: CharityAction | None
    offerings: tuple[ConfiguredOffering, ...] = ()
    order_form: ConfiguredOrderForm | None = None
    order_alias: str | None = None
    redirect_path: str | None = None

    def __post_init__(self) -> None:
        if self.availability is PublicActionAvailability.INACTIVE:
            if (
                self.action is not None
                or self.offerings
                or self.order_form is not None
                or self.submissions_allowed
                or self.order_alias is not None
                or self.redirect_path is not None
            ):
                raise ValueError("Eine inaktive Route darf keine Aktion freigeben.")
            return
        if self.action is None:
            raise ValueError("Eine öffentliche Aktionsroute benötigt eine Aktion.")
        if self.redirect_path is not None and (
            self.route_kind is not PublicActionRouteKind.ALIAS
            or self.availability is not PublicActionAvailability.PUBLISHED
            or self.submissions_allowed
            or self.redirect_path != f"/campaigns/{self.action.archive_slug}/"
            or self.canonical_path != self.redirect_path
        ):
            raise ValueError("Ungültige öffentliche Kampagnenweiterleitung.")
        if self.submissions_allowed and (
            self.route_kind
            not in {PublicActionRouteKind.ALIAS, PublicActionRouteKind.CAMPAIGN}
            or self.availability is not PublicActionAvailability.PUBLISHED
            or self.order_form is None
            or not self.offerings
        ):
            raise ValueError("Der Schreibstatus der öffentlichen Route ist ungültig.")
        if self.order_form is not None and not self.submissions_allowed:
            raise ValueError("Ein öffentliches Formular muss beschreibbar sein.")
        if (
            self.route_kind is PublicActionRouteKind.CAMPAIGN
            and self.submissions_allowed
        ):
            if self.order_alias is None:
                raise ValueError("Eine Kampagnenbestellung benötigt den Core-Alias.")
            PublicActionAlias(self.order_alias)


class CharityActionRepository(Protocol):
    async def get(self, action_id: UUID) -> CharityAction | None: ...

    async def list_summaries(
        self,
        action_ids: frozenset[UUID] | None,
    ) -> tuple[ActionSummary, ...]:
        """Summaries of these actions, or of every action for ``None``."""
        ...

    async def create(
        self,
        action: CharityAction,
        *,
        responsible_admin_user_id: UUID,
        request_id: str,
        configuration: ActionConfiguration | None = None,
    ) -> CharityAction: ...

    async def list_latest_templates(self) -> tuple[ActionTemplate, ...]: ...

    async def get_template(
        self,
        template_key: ActionTemplateKey,
        template_version: int | None = None,
    ) -> ActionTemplate | None: ...

    async def get_configuration(
        self,
        action_id: UUID,
    ) -> ActionConfiguration | None: ...

    async def set_order_form_donation(
        self,
        action_id: UUID,
        *,
        allow_donation: bool,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> None: ...

    async def set_order_form_status(
        self,
        action_id: UUID,
        *,
        status: OfferingStatus,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> None: ...

    async def set_order_form_options(
        self,
        action_id: UUID,
        *,
        newsletter_consent_text: str | None,
        photo_consent_text: str | None,
        withdrawal_notice: str | None,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> None: ...

    async def replace_offerings(
        self,
        action: CharityAction,
        offerings: tuple[ConfiguredOffering, ...],
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction: ...

    async def get_management(
        self,
        action_id: UUID,
    ) -> ActionManagementState | None: ...

    async def get_alias_target(
        self,
        public_alias: PublicActionAlias,
    ) -> UUID | None: ...

    async def get_by_public_alias(
        self,
        public_alias: PublicActionAlias,
    ) -> tuple[CharityAction, ActionConfiguration | None] | None: ...

    async def get_by_alias_route(
        self,
        public_alias: PublicActionAlias,
    ) -> tuple[CharityAction, ActionConfiguration | None, bool, bool] | None: ...

    async def get_by_archive_slug(
        self,
        archive_slug: str,
    ) -> tuple[CharityAction, ActionConfiguration | None] | None: ...

    async def list_publication_candidates(
        self,
        evaluated_at: datetime,
    ) -> Sequence[PublicationCandidate]: ...

    async def update_details(
        self,
        action: CharityAction,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction: ...

    async def replace_publication(
        self,
        action: CharityAction,
        *,
        public_alias: PublicActionAlias | None,
        allowed_previous_target_id: UUID | None,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> ActionManagementState: ...

    async def replace_responsible_administrators(
        self,
        action: CharityAction,
        *,
        responsible_user_ids: frozenset[UUID],
        actor_user_id: UUID,
        request_id: str,
    ) -> ActionManagementState: ...

    async def update_goal(
        self,
        action: CharityAction,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction: ...

    async def replace_capabilities(
        self,
        action: CharityAction,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction: ...

    async def replace_beneficiaries(
        self,
        action: CharityAction,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction: ...

    async def transition(
        self,
        action: CharityAction,
        *,
        previous_status: CharityActionStatus,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction: ...


@dataclass(frozen=True, slots=True)
class PublicationCandidate:
    """An action inside its publication window with its public entry points."""

    action: CharityAction
    primary_alias: str | None
    campaign_page: bool


@dataclass(frozen=True, slots=True)
class PublicCampaignListing:
    """One active campaign on the public home page (specs/multi-domain §6.5)."""

    action: CharityAction
    canonical_path: str


def public_listing_path(candidate: PublicationCandidate) -> str:
    """The page that shows the running campaign on the public host.

    A published CMS campaign page wins, then the primary alias page with its
    order form, else the permanent archive page. Stage 2 returns campaign
    host URLs from the site bindings instead (§7.7.3).
    """
    slug = candidate.action.archive_slug
    if candidate.campaign_page:
        return f"/campaigns/{slug}/"
    if candidate.primary_alias is not None:
        return f"/{candidate.primary_alias}"
    return f"/archive/{slug}"


class CharityActionService:
    def __init__(self, repository: CharityActionRepository) -> None:
        self._repository = repository

    async def create(
        self,
        actor: IdentityPrincipal,
        draft: CreateActionDraft,
        *,
        request_id: str,
    ) -> CharityAction:
        require_action_creator(actor)
        action_id = uuid4()
        action = CharityAction(
            id=action_id,
            carrier_name=self._required_text(draft.carrier_name),
            name=self._required_text(draft.name),
            purpose=self._required_text(draft.purpose),
            status=CharityActionStatus.DRAFT,
            starts_on=draft.starts_on,
            ends_on=draft.ends_on,
            archive_slug=draft.archive_slug.strip(),
            capabilities=self._capabilities(draft.capabilities),
            beneficiaries=self._beneficiaries(action_id, draft.beneficiaries),
            goal=draft.goal,
        )
        blank_template = await self._required_template(ActionTemplateKey.BLANK, 1)
        return await self._repository.create(
            action,
            responsible_admin_user_id=actor.account.id,
            request_id=request_id,
            configuration=blank_template.configure(
                action.id,
                capabilities=action.capabilities,
            ),
        )

    async def list_templates(
        self,
        actor: IdentityPrincipal,
    ) -> tuple[ActionTemplate, ...]:
        require_action_creator(actor)
        return await self._repository.list_latest_templates()

    async def create_from_template(
        self,
        actor: IdentityPrincipal,
        draft: CreateActionFromTemplateDraft,
        *,
        request_id: str,
    ) -> tuple[CharityAction, ActionConfiguration]:
        require_action_creator(actor)
        template = await self._required_template(
            draft.template_key,
            draft.template_version,
        )
        action_id = uuid4()
        action = CharityAction(
            id=action_id,
            carrier_name=self._required_text(draft.carrier_name),
            name=self._required_text(draft.name),
            purpose=self._required_text(draft.purpose),
            status=CharityActionStatus.DRAFT,
            starts_on=draft.starts_on,
            ends_on=draft.ends_on,
            archive_slug=draft.archive_slug.strip(),
            capabilities=template.capabilities,
            beneficiaries=self._beneficiaries(action_id, draft.beneficiaries),
            goal=draft.goal,
            presentation_theme=template.presentation_theme,
        )
        configuration = template.configure(action.id)
        created = await self._repository.create(
            action,
            responsible_admin_user_id=actor.account.id,
            request_id=request_id,
            configuration=configuration,
        )
        return created, configuration

    async def get_configuration(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
    ) -> tuple[CharityAction, ActionConfiguration]:
        action = await self._managed_action(actor, action_id)
        configuration = await self._repository.get_configuration(action_id)
        if configuration is None:
            raise concealed_resource()
        return action, configuration

    async def copy(
        self,
        actor: IdentityPrincipal,
        source_action_id: UUID,
        draft: CopyActionDraft,
        *,
        request_id: str,
    ) -> tuple[CharityAction, ActionConfiguration]:
        source = await self._managed_action(actor, source_action_id)
        source_configuration = await self._repository.get_configuration(
            source_action_id
        )
        if source_configuration is None:
            raise Conflict(
                "action_copy_configuration_missing",
                "Diese ältere Aktion besitzt noch keinen kopierbaren Template-Snapshot.",
            )
        action_id = uuid4()
        action = CharityAction(
            id=action_id,
            carrier_name=source.carrier_name,
            name=self._required_text(draft.name),
            purpose=source.purpose,
            status=CharityActionStatus.DRAFT,
            starts_on=draft.starts_on,
            ends_on=draft.ends_on,
            archive_slug=draft.archive_slug.strip(),
            capabilities=source.capabilities,
            beneficiaries=self._beneficiaries(
                action_id,
                tuple(
                    BeneficiaryDraft(
                        organization_name=item.organization_name,
                        public_description=item.public_description,
                    )
                    for item in source.beneficiaries
                ),
            ),
            goal=ActionGoal(
                goal_value=source.goal.goal_value,
                actual_value=Decimal("0"),
                unit=source.goal.unit,
                currency=source.goal.currency,
            ),
            presentation_theme=source.presentation_theme,
        )
        configuration = source_configuration.copy_for(
            action.id,
            source_action_id=source_action_id,
            capabilities=source.capabilities,
        )
        created = await self._repository.create(
            action,
            responsible_admin_user_id=actor.account.id,
            request_id=request_id,
            configuration=configuration,
        )
        return created, configuration

    async def get(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
    ) -> CharityAction:
        return await self._managed_action(actor, action_id)

    async def list_managed(
        self,
        actor: IdentityPrincipal,
    ) -> tuple[ActionSummary, ...]:
        """The actions the actor manages: all for system admins, else the
        actions where the actor is a charity admin."""

        if not actor.account.can_authenticate:
            raise PermissionDenied(
                "action_management_required",
                "Nur wer Aktionen verwaltet, sieht diese Liste.",
            )
        if actor.is_system_admin:
            return await self._repository.list_summaries(None)
        managed = frozenset(
            membership.action_id
            for membership in actor.action_memberships
            if membership.role is ActionRole.CHARITY_ADMIN
        )
        if not managed:
            return ()
        return await self._repository.list_summaries(managed)

    async def resolve_public_alias(
        self,
        public_alias: str,
        *,
        evaluated_at: datetime | None = None,
    ) -> PublicActionRoute:
        return await self._resolve_alias(
            public_alias, evaluated_at=evaluated_at, render_primary_redirect=True
        )

    async def _resolve_alias(
        self,
        public_alias: str,
        *,
        evaluated_at: datetime | None,
        render_primary_redirect: bool,
    ) -> PublicActionRoute:
        alias = PublicActionAlias(public_alias.strip())
        snapshot = await self._repository.get_by_alias_route(alias)
        now = evaluated_at or datetime.now(timezone.utc)
        route_path = f"/{alias.value}"
        if snapshot is None or not snapshot[0].is_published_at(now):
            return PublicActionRoute(
                route_kind=PublicActionRouteKind.ALIAS,
                route_value=alias.value,
                route_path=route_path,
                canonical_path=route_path,
                availability=PublicActionAvailability.INACTIVE,
                submissions_allowed=False,
                action=None,
            )
        action, configuration, is_primary, campaign_redirect = snapshot
        if not is_primary or (campaign_redirect and render_primary_redirect):
            target = f"/campaigns/{action.archive_slug}/"
            return PublicActionRoute(
                route_kind=PublicActionRouteKind.ALIAS,
                route_value=alias.value,
                route_path=route_path,
                canonical_path=target,
                redirect_path=target,
                availability=PublicActionAvailability.PUBLISHED,
                submissions_allowed=False,
                action=action,
            )
        offerings = self._public_offerings(
            configuration,
            evaluated_at=now,
            require_current_availability=True,
        )
        order_form = (
            configuration.order_form
            if configuration is not None
            and configuration.order_form is not None
            and configuration.order_form.status is OfferingStatus.ACTIVE
            and offerings
            else None
        )
        return PublicActionRoute(
            route_kind=PublicActionRouteKind.ALIAS,
            route_value=alias.value,
            route_path=route_path,
            canonical_path=f"/archive/{action.archive_slug}",
            availability=PublicActionAvailability.PUBLISHED,
            submissions_allowed=order_form is not None,
            action=action,
            offerings=offerings,
            order_form=order_form,
        )

    async def list_active_public_campaigns(
        self,
        *,
        evaluated_at: datetime | None = None,
    ) -> list[PublicCampaignListing]:
        """Active, published actions; newest publication start first."""
        now = evaluated_at or datetime.now(timezone.utc)
        candidates = [
            candidate
            for candidate in await self._repository.list_publication_candidates(now)
            if candidate.action.is_published_at(now)
        ]
        # Newest publication start first; equal starts by name A→Z.
        candidates.sort(
            key=lambda candidate: (
                -(
                    candidate.action.publication_window.starts_at
                    if candidate.action.publication_window is not None
                    else now
                ).timestamp(),
                candidate.action.name.casefold(),
            )
        )
        return [
            PublicCampaignListing(
                action=candidate.action,
                canonical_path=public_listing_path(candidate),
            )
            for candidate in candidates
        ]

    async def resolve_public_campaign(
        self,
        archive_slug: str,
        *,
        evaluated_at: datetime | None = None,
    ) -> PublicActionRoute:
        """Resolve an active microsite without inheriting archive disclosure.

        Existing order tokens and submissions remain bound to order_alias,
        never the stable campaign URL slug.
        Archive presentation is a separate policy and is not enabled here.
        """
        slug = archive_slug.strip()
        snapshot = await self._repository.get_by_archive_slug(slug)
        if snapshot is None:
            raise ResourceNotFound(
                "public_action_not_found",
                "Diese öffentliche Aktionsseite wurde nicht gefunden.",
            )
        action, configuration = snapshot
        now = evaluated_at or datetime.now(timezone.utc)
        path = f"/campaigns/{action.archive_slug}/"
        inactive = PublicActionRoute(
            route_kind=PublicActionRouteKind.CAMPAIGN,
            route_value=action.archive_slug,
            route_path=path,
            canonical_path=path,
            availability=PublicActionAvailability.INACTIVE,
            submissions_allowed=False,
            action=None,
        )
        if not action.is_published_at(now):
            return inactive
        management = await self._repository.get_management(action.id)
        if management is None or not management.action.is_published_at(now):
            return inactive
        published = replace(
            inactive,
            availability=PublicActionAvailability.PUBLISHED,
            action=management.action,
            offerings=self._public_offerings(
                configuration, evaluated_at=now, require_current_availability=True
            ),
        )
        if management.public_alias is None:
            return published
        # Re-resolve the current alias with a fresh publication check. A moved
        # alias must never substitute another year's action at this stable URL.
        current = await self._resolve_alias(
            management.public_alias.value,
            evaluated_at=now,
            render_primary_redirect=False,
        )
        if current.action is None or current.action.id != action.id:
            return inactive
        return replace(
            current,
            route_kind=PublicActionRouteKind.CAMPAIGN,
            route_value=action.archive_slug,
            route_path=path,
            canonical_path=path,
            order_alias=management.public_alias.value
            if current.submissions_allowed
            else None,
        )

    async def resolve_public_archive(
        self,
        archive_slug: str,
    ) -> PublicActionRoute:
        normalized_slug = archive_slug.strip()
        if not normalized_slug:
            raise ResourceNotFound(
                "public_action_not_found",
                "Diese öffentliche Aktionsseite wurde nicht gefunden.",
            )
        snapshot = await self._repository.get_by_archive_slug(normalized_slug)
        if snapshot is None:
            raise ResourceNotFound(
                "public_action_not_found",
                "Diese öffentliche Aktionsseite wurde nicht gefunden.",
            )
        action, configuration = snapshot
        now = datetime.now(timezone.utc)
        # Only an edition that is public now or has been public shows here:
        # a draft or scheduled action has no public page under any path.
        if action.status not in FINISHED_ACTION_STATUSES and not (
            action.is_published_at(now)
        ):
            raise ResourceNotFound(
                "public_action_not_found",
                "Diese öffentliche Aktionsseite wurde nicht gefunden.",
            )
        path = f"/archive/{action.archive_slug}"
        return PublicActionRoute(
            route_kind=PublicActionRouteKind.ARCHIVE,
            route_value=action.archive_slug,
            route_path=path,
            canonical_path=path,
            availability=PublicActionAvailability.ARCHIVE,
            submissions_allowed=False,
            action=action,
            offerings=self._public_offerings(
                configuration,
                evaluated_at=now,
                require_current_availability=False,
            ),
        )

    @staticmethod
    def _public_offerings(
        configuration: ActionConfiguration | None,
        *,
        evaluated_at: datetime,
        require_current_availability: bool,
    ) -> tuple[ConfiguredOffering, ...]:
        if configuration is None:
            return ()
        return tuple(
            item
            for item in configuration.offerings
            if item.definition.status is OfferingStatus.ACTIVE
            and (not require_current_availability or item.available_at(evaluated_at))
        )

    async def get_management(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
    ) -> ActionManagementState:
        try:
            require_action_manager(actor, action_id)
        except PermissionDenied:
            raise concealed_resource() from None
        state = await self._repository.get_management(action_id)
        if state is None:
            raise concealed_resource()
        return state

    async def set_details(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        draft: UpdateActionDetailsDraft,
        *,
        expected_revision: int,
        request_id: str,
    ) -> CharityAction:
        current = await self._managed_action(actor, action_id)
        changed = current.with_details(
            carrier_name=self._required_text(draft.carrier_name),
            name=self._required_text(draft.name),
            purpose=self._required_text(draft.purpose),
            starts_on=draft.starts_on,
            ends_on=draft.ends_on,
        )
        if self._same_details(current, changed):
            return current
        self._require_revision(current, expected_revision)
        return await self._repository.update_details(
            changed,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )

    async def set_publication(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        *,
        publication_starts_at: datetime | None,
        publication_ends_at: datetime | None,
        public_alias: str | None,
        expected_revision: int,
        request_id: str,
    ) -> ActionManagementState:
        current = await self.get_management(actor, action_id)
        window = self._publication_window(
            publication_starts_at,
            publication_ends_at,
        )
        normalized_alias = (
            PublicActionAlias(public_alias.strip())
            if public_alias is not None
            else None
        )
        if normalized_alias is not None and window is None:
            raise DomainInvariantError(
                "action_public_alias_window_required",
                "Ein öffentlicher Alias benötigt ein vollständiges Publikationsfenster.",
            )
        changed = current.action.with_publication_window(window)
        if (
            changed.publication_window == current.action.publication_window
            and normalized_alias == current.public_alias
        ):
            return current
        self._require_revision(current.action, expected_revision)
        allowed_previous_target_id: UUID | None = None
        if normalized_alias is not None:
            target = await self._repository.get_alias_target(normalized_alias)
            if target is not None and target != action_id:
                try:
                    require_action_manager(actor, target)
                except PermissionDenied:
                    raise Conflict(
                        "action_public_alias_unavailable",
                        "Dieser öffentliche Alias ist nicht verfügbar.",
                    ) from None
                allowed_previous_target_id = target
        return await self._repository.replace_publication(
            changed,
            public_alias=normalized_alias,
            allowed_previous_target_id=allowed_previous_target_id,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )

    async def set_responsible_administrators(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        responsible_user_ids: Sequence[UUID],
        *,
        expected_revision: int,
        request_id: str,
    ) -> ActionManagementState:
        current = await self.get_management(actor, action_id)
        # The leads of an archived action stay as they were, like its data.
        current.action.require_mutable()
        selected = frozenset(responsible_user_ids)
        if not selected:
            raise DomainInvariantError(
                "action_responsible_administrator_required",
                "Eine Charity-Aktion benötigt mindestens einen verantwortlichen Admin.",
            )
        if len(selected) != len(responsible_user_ids):
            raise DomainInvariantError(
                "action_responsible_administrator_duplicate",
                "Ein verantwortlicher Admin darf nur einmal ausgewählt werden.",
            )
        existing = frozenset(
            item.user_id
            for item in current.administrator_options
            if item.is_responsible
        )
        if selected == existing:
            return current
        self._require_revision(current.action, expected_revision)
        return await self._repository.replace_responsible_administrators(
            current.action,
            responsible_user_ids=selected,
            actor_user_id=actor.account.id,
            request_id=request_id,
        )

    async def set_goal(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        goal: ActionGoal,
        *,
        expected_revision: int,
        request_id: str,
    ) -> CharityAction:
        current = await self._managed_action(actor, action_id)
        action = current.with_goal(goal)
        if action.goal == current.goal:
            return current
        self._require_revision(current, expected_revision)
        return await self._repository.update_goal(
            action,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )

    async def set_capabilities(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        capabilities: Sequence[ActionCapability],
        *,
        expected_revision: int,
        request_id: str,
    ) -> CharityAction:
        current = await self._managed_action(actor, action_id)
        selected = self._capabilities(capabilities)
        if selected == current.capabilities:
            return current
        self._require_revision(current, expected_revision)
        configuration = await self._repository.get_configuration(action_id)
        if configuration is not None:
            configuration.require_compatible_capabilities(selected)
        action = current.with_capabilities(selected)
        return await self._repository.replace_capabilities(
            action,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )

    async def set_order_form_donation(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        *,
        allow_donation: bool,
        request_id: str,
    ) -> tuple[CharityAction, ActionConfiguration]:
        """Switches the optional extra donation of the action's order form.

        Unlike the capabilities this is no part of what an action is: a
        manager may switch it while the action runs. Switching it on needs
        the `donations` capability.
        """

        action = await self._managed_action(actor, action_id)
        configuration = await self._repository.get_configuration(action_id)
        if configuration is None or configuration.order_form is None:
            raise Conflict(
                "order_form_missing",
                "Diese Charity-Aktion besitzt kein Bestellformular.",
            )
        if allow_donation and ActionCapability.DONATIONS not in action.capabilities:
            raise Conflict(
                "order_form_donation_capability_missing",
                "Die Zusatzspende im Bestellformular benötigt die Funktion "
                "Spenden dieser Aktion.",
            )
        if configuration.order_form.configuration.allow_donation != allow_donation:
            await self._repository.set_order_form_donation(
                action_id,
                allow_donation=allow_donation,
                actor_user_id=actor.account.id,
                request_id=request_id,
                occurred_at=datetime.now(timezone.utc),
            )
            configuration = await self._repository.get_configuration(action_id)
            assert configuration is not None
        return action, configuration

    async def set_order_form_options(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        *,
        newsletter_consent_text: str | None,
        photo_consent_text: str | None,
        withdrawal_notice: str | None,
        request_id: str,
    ) -> tuple[CharityAction, ActionConfiguration]:
        """Sets the optional consents and the withdrawal notice of the form.

        Like the donation switch, a manager may change them while the
        action runs. Each order records the wording its buyer agreed to.
        """

        action = await self._managed_action(actor, action_id)
        configuration = await self._repository.get_configuration(action_id)
        if configuration is None or configuration.order_form is None:
            raise Conflict(
                "order_form_missing",
                "Diese Charity-Aktion besitzt kein Bestellformular.",
            )
        current = configuration.order_form.configuration
        wanted = replace(
            current,
            newsletter_consent_text=newsletter_consent_text,
            photo_consent_text=photo_consent_text,
            withdrawal_notice=withdrawal_notice,
        )
        if wanted != current:
            await self._repository.set_order_form_options(
                action_id,
                newsletter_consent_text=wanted.newsletter_consent_text,
                photo_consent_text=wanted.photo_consent_text,
                withdrawal_notice=wanted.withdrawal_notice,
                actor_user_id=actor.account.id,
                request_id=request_id,
                occurred_at=datetime.now(timezone.utc),
            )
            configuration = await self._repository.get_configuration(action_id)
            assert configuration is not None
        return action, configuration

    async def set_order_form_active(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        *,
        active: bool,
        request_id: str,
    ) -> tuple[CharityAction, ActionConfiguration]:
        """Opens or closes the action's public order form.

        A new action's form starts as a draft. Opening it makes the form
        public on the action and campaign pages, as long as the action is
        published, offers something and the legal configuration is active;
        closing it stops new public orders at once. Orders taken by members
        do not depend on it.
        """

        action = await self._managed_action(actor, action_id)
        configuration = await self._repository.get_configuration(action_id)
        if configuration is None or configuration.order_form is None:
            raise Conflict(
                "order_form_missing",
                "Diese Charity-Aktion besitzt kein Bestellformular.",
            )
        if active and action.status is CharityActionStatus.ARCHIVED:
            raise Conflict(
                "order_form_action_archived",
                "Eine archivierte Aktion nimmt keine Bestellungen mehr an.",
            )
        target = OfferingStatus.ACTIVE if active else OfferingStatus.INACTIVE
        current = configuration.order_form.status
        if (current is OfferingStatus.ACTIVE) != active:
            await self._repository.set_order_form_status(
                action_id,
                status=target,
                actor_user_id=actor.account.id,
                request_id=request_id,
                occurred_at=datetime.now(timezone.utc),
            )
            configuration = await self._repository.get_configuration(action_id)
            assert configuration is not None
        return action, configuration

    async def replace_offerings(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        drafts: Sequence[OfferingDraft],
        *,
        expected_revision: int,
        request_id: str,
    ) -> tuple[CharityAction, ActionConfiguration]:
        """Replaces what the action offers: names, sizes, prices, deadlines.

        Orders keep the price and size they were taken with (the lines hold
        a snapshot), so a change applies to new orders only. An offering
        that orders contain cannot be removed, only switched inactive.
        """

        action = await self._managed_action(actor, action_id)
        if action.status is CharityActionStatus.ARCHIVED:
            raise Conflict(
                "offerings_action_archived",
                "Die Angebote einer archivierten Aktion bleiben unverändert.",
            )
        self._require_revision(action, expected_revision)
        configuration = await self._repository.get_configuration(action_id)
        if configuration is None:
            raise Conflict(
                "action_configuration_missing",
                "Diese Charity-Aktion besitzt keine Angebotskonfiguration.",
            )
        current = {item.id: item for item in configuration.offerings}
        ids = [draft.id for draft in drafts if draft.id is not None]
        if len(ids) != len(set(ids)) or any(item not in current for item in ids):
            raise DomainInvariantError(
                "offering_unknown",
                "Ein Angebot gehört nicht zu dieser Aktion. Bitte laden Sie die Seite neu.",
            )
        offerings: list[ConfiguredOffering] = []
        for draft in drafts:
            stored = current.get(draft.id) if draft.id is not None else None
            units = (
                stored.allowed_quantity_units
                if stored is not None and draft.unit is stored.definition.unit
                else frozenset({draft.unit})
            )
            offerings.append(
                ConfiguredOffering(
                    id=draft.id or uuid4(),
                    action_id=action_id,
                    definition=TemplateOffering(
                        code=draft.code.strip(),
                        name=draft.name.strip(),
                        status=(
                            OfferingStatus.ACTIVE
                            if draft.active
                            else OfferingStatus.INACTIVE
                        ),
                        unit=draft.unit,
                        pieces_per_unit=draft.pieces_per_unit,
                        unit_price_minor=draft.unit_price_minor,
                        currency=draft.currency,
                        donation_share_minor=draft.donation_share_minor,
                    ),
                    allowed_quantity_units=units,
                    available_from=draft.available_from,
                    available_until=draft.available_until,
                )
            )
        if len({item.definition.currency for item in offerings}) > 1:
            raise DomainInvariantError(
                "offering_currency_mixed",
                "Alle Angebote einer Aktion verwenden dieselbe Währung.",
            )
        replaced = configuration.with_offerings(tuple(offerings), action.capabilities)
        if set(replaced.offerings) == set(configuration.offerings):
            return action, configuration
        changed = await self._repository.replace_offerings(
            action,
            replaced.offerings,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )
        stored_configuration = await self._repository.get_configuration(action_id)
        assert stored_configuration is not None
        return changed, stored_configuration

    async def set_beneficiaries(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        beneficiaries: Sequence[BeneficiaryDraft],
        *,
        expected_revision: int,
        request_id: str,
    ) -> CharityAction:
        current = await self._managed_action(actor, action_id)
        if self._same_beneficiaries(current, beneficiaries):
            return current
        self._require_revision(current, expected_revision)
        action = current.with_beneficiaries(
            self._beneficiaries(action_id, beneficiaries)
        )
        return await self._repository.replace_beneficiaries(
            action,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )

    async def transition(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
        target: CharityActionStatus,
        *,
        expected_revision: int,
        request_id: str,
    ) -> CharityAction:
        current = await self._managed_action(actor, action_id)
        changed = current.transition_to(target)
        if changed is current:
            return current
        self._require_revision(current, expected_revision)
        return await self._repository.transition(
            changed,
            previous_status=current.status,
            actor_user_id=actor.account.id,
            request_id=request_id,
            occurred_at=datetime.now(timezone.utc),
        )

    async def _managed_action(
        self,
        actor: IdentityPrincipal,
        action_id: UUID,
    ) -> CharityAction:
        try:
            require_action_manager(actor, action_id)
        except PermissionDenied:
            raise concealed_resource() from None
        action = await self._repository.get(action_id)
        if action is None:
            raise concealed_resource()
        return action

    async def _required_template(
        self,
        template_key: ActionTemplateKey,
        template_version: int | None,
    ) -> ActionTemplate:
        template = await self._repository.get_template(
            template_key,
            template_version,
        )
        if template is None:
            raise concealed_resource()
        return template

    @staticmethod
    def _publication_window(
        starts_at: datetime | None,
        ends_at: datetime | None,
    ) -> PublicationWindow | None:
        if starts_at is None and ends_at is None:
            return None
        if starts_at is None or ends_at is None:
            raise DomainInvariantError(
                "action_publication_window_incomplete",
                "Publikationsbeginn und Publikationsende müssen gemeinsam gepflegt werden.",
            )
        return PublicationWindow(starts_at=starts_at, ends_at=ends_at)

    @staticmethod
    def _require_revision(action: CharityAction, expected_revision: int) -> None:
        if expected_revision != action.revision:
            raise Conflict(
                "action_revision_conflict",
                "Die Charity-Aktion wurde zwischenzeitlich geändert. "
                "Bitte den aktuellen Stand laden und die Eingaben erneut prüfen.",
            )

    @staticmethod
    def _same_details(first: CharityAction, second: CharityAction) -> bool:
        return (
            first.carrier_name,
            first.name,
            first.purpose,
            first.starts_on,
            first.ends_on,
        ) == (
            second.carrier_name,
            second.name,
            second.purpose,
            second.starts_on,
            second.ends_on,
        )

    @staticmethod
    def _same_beneficiaries(
        action: CharityAction,
        drafts: Sequence[BeneficiaryDraft],
    ) -> bool:
        return tuple(
            (item.organization_name, item.public_description)
            for item in action.beneficiaries
        ) == tuple(
            (
                CharityActionService._required_text(item.organization_name),
                CharityActionService._required_text(item.public_description),
            )
            for item in drafts
        )

    @staticmethod
    def _capabilities(
        values: Sequence[ActionCapability],
    ) -> frozenset[ActionCapability]:
        result = frozenset(values)
        if len(result) != len(values):
            raise DomainInvariantError(
                "action_capability_duplicate",
                "Eine Capability darf nur einmal aktiviert werden.",
            )
        return result

    @staticmethod
    def _beneficiaries(
        action_id: UUID,
        values: Sequence[BeneficiaryDraft],
    ) -> tuple[Beneficiary, ...]:
        return tuple(
            Beneficiary(
                id=uuid4(),
                action_id=action_id,
                organization_name=CharityActionService._required_text(
                    value.organization_name
                ),
                public_description=CharityActionService._required_text(
                    value.public_description
                ),
                sort_order=index,
            )
            for index, value in enumerate(values)
        )

    @staticmethod
    def _required_text(value: str) -> str:
        return " ".join(value.split())
