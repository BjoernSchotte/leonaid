"""Identity queries, administration and navigation contracts."""

from __future__ import annotations

import base64
import binascii
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from leonaid.application.errors import (
    ApplicationError,
    AuthenticationRequired,
    Conflict,
    PermissionDenied,
    ResourceNotFound,
)
from leonaid.application.policies import require_system_admin
from leonaid.domain.identity import (
    AccountStatus,
    ActionRole,
    GlobalRole,
    IdentityPrincipal,
    UserAccount,
    can_manage_action_roles,
)
from leonaid.domain.sessions import UserSession
from leonaid.platform.navigation import NavigationItem
from leonaid.platform.base_paths import ADMIN_BASE, PWA_BASE


class AccountStatusReason(StrEnum):
    """Why an account was suspended or archived.

    A fixed choice, not free text: the audit log keeps it for good, and it
    must not collect remarks about a person.
    """

    OWN_REQUEST = "own_request"
    LEFT_CLUB = "left_club"
    DEVICE_LOST = "device_lost"
    MISUSE_SUSPECTED = "misuse_suspected"
    OTHER = "other"


class MemberHistoryOrigin(StrEnum):
    """How a change came about, if not through the member administration."""

    INVITATION = "invitation"
    ACTION_CREATED = "action_created"
    ACTION_ADMINS = "action_admins"


class PreferredSurface(StrEnum):
    """The app a member chose as start area (specs/multi-domain §6.7)."""

    WEB = "web"
    PWA = "pwa"


@dataclass(frozen=True, slots=True)
class AuthenticatedIdentity:
    principal: IdentityPrincipal
    session: UserSession
    preferred_surface: PreferredSurface | None = None


class IdentityRepository(Protocol):
    async def set_preferred_surface(
        self,
        user_id: UUID,
        surface: PreferredSurface | None,
    ) -> None: ...

    async def principal_for_session(
        self,
        token_digest: str,
        *,
        now: datetime,
    ) -> AuthenticatedIdentity | None: ...

    async def transition_account_status(
        self,
        user_id: UUID,
        target: AccountStatus,
        *,
        actor_user_id: UUID,
        expected_revision: int,
        idempotency_key: str,
        request_hash: str,
        request_id: str,
        reason: AccountStatusReason | None = None,
    ) -> AccountStatusChange | None: ...

    async def member_history(
        self, user_id: UUID, *, limit: int
    ) -> tuple[MemberHistoryEntry, ...]: ...

    async def grant_global_role(
        self,
        user_id: UUID,
        role: GlobalRole,
        *,
        enabled: bool,
        actor_user_id: UUID,
        expected_revision: int,
        idempotency_key: str,
        request_hash: str,
        request_id: str,
    ) -> RoleAssignmentChange | None: ...

    async def grant_action_membership(
        self,
        user_id: UUID,
        action_id: UUID,
        role: ActionRole,
        *,
        enabled: bool,
        actor: IdentityPrincipal,
        expected_revision: int,
        idempotency_key: str,
        request_hash: str,
        actor_user_id: UUID,
        request_id: str,
    ) -> RoleAssignmentChange | None: ...

    async def member_directory_snapshot(
        self,
        *,
        visible_action_ids: tuple[UUID, ...] | None,
        include_global_roles: bool,
        now: datetime,
    ) -> MemberDirectorySnapshot: ...


@dataclass(frozen=True, slots=True)
class IdentityMembershipView:
    action_id: UUID
    action_name: str
    role: ActionRole
    role_label: str


@dataclass(frozen=True, slots=True)
class DonationActionView:
    """An action that takes donations and whose finances the member reads."""

    action_id: UUID
    action_name: str


@dataclass(frozen=True, slots=True)
class InvoiceActionView:
    """An action whose invoices the member reads: every action for a system
    admin or a global finance role."""

    action_id: UUID
    action_name: str


@dataclass(frozen=True, slots=True)
class ManagedActionView:
    """An action the member manages: every action for a system admin."""

    action_id: UUID
    action_name: str


@dataclass(frozen=True, slots=True)
class CurrentIdentity:
    user_id: UUID
    display_name: str
    email: str
    global_roles: tuple[GlobalRole, ...]
    action_memberships: tuple[IdentityMembershipView, ...]
    role_labels: tuple[str, ...]
    navigation: tuple[NavigationItem, ...]
    session_expires_at: datetime
    session_last_seen_at: datetime
    fresh_login_at: datetime
    fresh_until: datetime
    # The actions of the "Spenden" page: with the capability, readable.
    donation_actions: tuple[DonationActionView, ...] = ()
    # The actions the admin pages manage (orders, acquisition, delivery):
    # every non-archived action for a system admin, else charity-admin ones.
    managed_actions: tuple[ManagedActionView, ...] = ()
    # The actions of the "Rechnungen" page: same rule as may_read_invoices.
    invoice_actions: tuple[InvoiceActionView, ...] = ()
    # Where this member starts after login or on `/` of the admin host.
    landing_path: str = PWA_BASE
    preferred_surface: PreferredSurface | None = None


@dataclass(frozen=True, slots=True)
class MemberDirectoryMembership:
    action_id: UUID
    action_name: str
    role: ActionRole
    role_label: str


@dataclass(frozen=True, slots=True)
class MemberDirectoryMember:
    user_id: UUID
    display_name: str
    email: str
    status: AccountStatus
    status_label: str
    revision: int
    global_roles: tuple[GlobalRole, ...]
    global_role_labels: tuple[str, ...]
    action_memberships: tuple[MemberDirectoryMembership, ...]
    last_login_at: datetime | None
    active_session_count: int


@dataclass(frozen=True, slots=True)
class MemberDirectoryAction:
    action_id: UUID
    action_name: str
    available_roles: tuple[ActionRole, ...]
    # The server keeps the last charity admin of this action (409
    # last_charity_admin_role_forbidden): draft, scheduled and active.
    lead_required: bool


@dataclass(frozen=True, slots=True)
class MemberDirectorySnapshot:
    members: tuple[MemberDirectoryMember, ...]
    actions: tuple[MemberDirectoryAction, ...]


@dataclass(frozen=True, slots=True)
class MemberDirectoryQuery:
    search: str = ""
    status: AccountStatus | None = None
    action_id: UUID | None = None
    cursor: str | None = None
    limit: int = 6

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= 100:
            raise ValueError("Das Mitgliederlimit muss zwischen 1 und 100 liegen.")
        if len(self.search) > 160:
            raise ValueError("Die Mitgliedersuche darf höchstens 160 Zeichen haben.")


@dataclass(frozen=True, slots=True)
class MemberDirectoryPage:
    items: tuple[MemberDirectoryMember, ...]
    actions: tuple[MemberDirectoryAction, ...]
    total: int
    next_cursor: str | None
    partial: bool


@dataclass(frozen=True, slots=True)
class MemberHistoryEntry:
    """One audited change of an account, read for its history."""

    id: UUID
    event_type: str
    occurred_at: datetime
    # None: done from the server's command line, or the account is gone.
    actor_display_name: str | None
    action_name: str | None = None
    role: str | None = None
    previous_status: AccountStatus | None = None
    new_status: AccountStatus | None = None
    reason: AccountStatusReason | None = None
    via: MemberHistoryOrigin | None = None


@dataclass(frozen=True, slots=True)
class AccountStatusChange:
    account: UserAccount
    previous_status: AccountStatus
    revoked_session_count: int
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class RoleAssignmentChange:
    user_id: UUID
    revision: int
    role: GlobalRole | ActionRole
    enabled: bool
    action_id: UUID | None = None
    action_name: str | None = None
    replayed: bool = False


ROLE_LABELS: dict[GlobalRole | ActionRole, str] = {
    GlobalRole.SYSTEM_ADMIN: "System-Admin",
    GlobalRole.FINANCE_READER: "Finanzen (Lesen)",
    GlobalRole.FINANCE_MANAGER: "Finanzen",
    GlobalRole.PRIVACY_OFFICER: "Datenschutz",
    ActionRole.CHARITY_ADMIN: "Charity-Admin",
    ActionRole.ACQUIRER: "Akquisiteur",
    ActionRole.FINANCE_READER: "Finanzen",
    ActionRole.DRIVER: "Ausfahrer",
}

MEMBER_HISTORY_LIMIT = 50


def role_label(value: str, *, in_action: bool) -> str:
    """The label of a stored role; both kinds have a ``finance_reader``."""

    try:
        return ROLE_LABELS[ActionRole(value) if in_action else GlobalRole(value)]
    except ValueError:
        # A role an older version knew.
        return value


STATUS_LABELS: dict[AccountStatus, str] = {
    AccountStatus.INVITED: "Eingeladen",
    AccountStatus.ACTIVE: "Aktiv",
    AccountStatus.SUSPENDED: "Gesperrt",
    AccountStatus.ARCHIVED: "Archiviert",
}


def member_directory_sort_key(
    member: MemberDirectoryMember,
) -> tuple[str, str, str]:
    return (
        member.display_name.casefold(),
        member.email.casefold(),
        str(member.user_id),
    )


def member_matches_directory_query(
    member: MemberDirectoryMember,
    query: MemberDirectoryQuery,
) -> bool:
    search_terms = tuple(term for term in query.search.casefold().split() if term)
    searchable = f"{member.display_name} {member.email}".casefold()
    if any(term not in searchable for term in search_terms):
        return False
    if query.status is not None and member.status is not query.status:
        return False
    if query.action_id is not None and all(
        membership.action_id != query.action_id
        for membership in member.action_memberships
    ):
        return False
    return True


def encode_member_cursor(user_id: UUID) -> str:
    return base64.urlsafe_b64encode(user_id.bytes).decode("ascii").rstrip("=")


def decode_member_cursor(value: str) -> UUID:
    try:
        padded = value + ("=" * (-len(value) % 4))
        raw = base64.b64decode(padded, altchars=b"-_", validate=True)
        if len(raw) != 16:
            raise ValueError
        return UUID(bytes=raw)
    except (binascii.Error, ValueError) as error:
        raise ApplicationError(
            "member_cursor_invalid",
            "Die Mitgliederseite ist nicht mehr gültig. Bitte die Suche neu starten.",
        ) from error


def member_directory_scope(actor: IdentityPrincipal) -> tuple[UUID, ...] | None:
    """Actions whose members the actor may read; ``None`` means every member."""

    if actor.is_system_admin:
        return None
    action_ids = tuple(
        dict.fromkeys(
            membership.action_id
            for membership in actor.action_memberships
            if membership.role is ActionRole.CHARITY_ADMIN
        )
    )
    if not action_ids:
        raise PermissionDenied(
            "member_directory_forbidden",
            "Nur Charity- oder System-Admins dürfen Mitglieder einsehen.",
        )
    return action_ids


def paginate_member_directory(
    members: tuple[MemberDirectoryMember, ...],
    query: MemberDirectoryQuery,
) -> tuple[tuple[MemberDirectoryMember, ...], int, str | None]:
    filtered = tuple(
        sorted(
            (
                member
                for member in members
                if member_matches_directory_query(member, query)
            ),
            key=member_directory_sort_key,
        )
    )
    start = 0
    if query.cursor is not None:
        cursor_user_id = decode_member_cursor(query.cursor)
        for index, member in enumerate(filtered):
            if member.user_id == cursor_user_id:
                start = index + 1
                break
        else:
            raise ApplicationError(
                "member_cursor_invalid",
                "Die Mitgliederseite ist nicht mehr gültig. Bitte die Suche neu starten.",
            )
    page = filtered[start : start + query.limit]
    has_more = start + len(page) < len(filtered)
    next_cursor = encode_member_cursor(page[-1].user_id) if page and has_more else None
    return page, len(filtered), next_cursor


def has_back_office(principal: IdentityPrincipal) -> bool:
    """Roles that open the admin web app beyond the module pages."""
    action_roles = {membership.role for membership in principal.action_memberships}
    return (
        principal.is_system_admin
        or GlobalRole.FINANCE_READER in principal.global_roles
        or GlobalRole.FINANCE_MANAGER in principal.global_roles
        or principal.may_use_privacy
        or ActionRole.CHARITY_ADMIN in action_roles
        or ActionRole.FINANCE_READER in action_roles
    )


def has_pwa_work(navigation: tuple[NavigationItem, ...]) -> bool:
    """Role work in the PWA (acquisition, delivery), not only module pages.

    Module items come in both surfaces for every member; a PWA item without
    a web item of the same key is role work (as in apps/public app-links).
    """
    web_keys = {item.key for item in navigation if item.surface == "web"}
    return any(
        item.surface == "pwa"
        and item.key != "overview-pwa"
        and item.key not in web_keys
        for item in navigation
    )


def web_landing_path(principal: IdentityPrincipal) -> str:
    action_roles = {membership.role for membership in principal.action_memberships}
    if principal.is_system_admin:
        return ADMIN_BASE + "system"
    if ActionRole.CHARITY_ADMIN in action_roles:
        return ADMIN_BASE
    if (
        GlobalRole.FINANCE_READER in principal.global_roles
        or GlobalRole.FINANCE_MANAGER in principal.global_roles
        or ActionRole.FINANCE_READER in action_roles
    ):
        return ADMIN_BASE + "invoices"
    if principal.may_use_privacy:
        return ADMIN_BASE + "privacy"
    return ADMIN_BASE


def landing_path(
    principal: IdentityPrincipal,
    navigation: tuple[NavigationItem, ...],
    preferred: PreferredSurface | None = None,
) -> str:
    """The one landing rule (Björn, 2026-11-03; specs/multi-domain §6.7).

    A chosen start area wins while the member has a role for it. Otherwise any
    acquirer role leads to the acquisition app, even next to other roles;
    then system admin, charity admin and finance roles lead to their admin
    page. Members without back-office roles start in the PWA, where their
    work (delivery, module pages) lives.
    """
    back_office = has_back_office(principal)
    pwa_work = has_pwa_work(navigation)
    if preferred is PreferredSurface.WEB and back_office:
        return web_landing_path(principal)
    if preferred is PreferredSurface.PWA and pwa_work:
        return PWA_BASE
    if any(
        membership.role is ActionRole.ACQUIRER
        for membership in principal.action_memberships
    ):
        return PWA_BASE
    if back_office:
        return web_landing_path(principal)
    return PWA_BASE


def navigation_for(
    principal: IdentityPrincipal,
    module_items: tuple[NavigationItem, ...] = (),
    *,
    delivery: bool = False,
    cms: bool = False,
    donations: bool = False,
) -> tuple[NavigationItem, ...]:
    """Core navigation plus registered module items, filtered by the server.

    ``cms`` is LEONAID_CMS_ENABLED: only an installation that runs the
    campaign site has the editor behind the microsite entry.

    Module items are already filtered by their module. They follow the PWA
    overview so the existing order of the identity response stays stable.
    """
    action_roles = {membership.role for membership in principal.action_memberships}
    has_web_access = (
        principal.is_system_admin
        or GlobalRole.FINANCE_READER in principal.global_roles
        or GlobalRole.FINANCE_MANAGER in principal.global_roles
        or ActionRole.CHARITY_ADMIN in action_roles
        or ActionRole.FINANCE_READER in action_roles
    )
    items: list[NavigationItem] = [
        NavigationItem("overview-pwa", "Übersicht", PWA_BASE, "pwa"),
        *module_items,
    ]
    if has_web_access:
        items.insert(
            0,
            NavigationItem("overview-web", "Übersicht", ADMIN_BASE, "web"),
        )
    if principal.is_system_admin:
        items.extend(
            (
                NavigationItem(
                    "actions", "Charity-Aktionen", ADMIN_BASE + "actions", "web"
                ),
                NavigationItem("members", "Mitglieder", ADMIN_BASE + "members", "web"),
                NavigationItem(
                    "legal",
                    "Organisation & Recht",
                    ADMIN_BASE + "legal",
                    "web",
                ),
                NavigationItem("privacy", "Datenschutz", ADMIN_BASE + "privacy", "web"),
                NavigationItem("system", "System", ADMIN_BASE + "system", "web"),
            )
        )
    elif principal.may_use_privacy:
        # The data protection officer gets the privacy area and nothing else
        # of the administration.
        items.append(
            NavigationItem("privacy", "Datenschutz", ADMIN_BASE + "privacy", "web")
        )
    # Core lets a system admin manage every action (may_manage_action), so
    # the action work areas are listed for both roles.
    if principal.is_system_admin or ActionRole.CHARITY_ADMIN in action_roles:
        items.extend(
            (
                NavigationItem(
                    "actions", "Charity-Aktionen", ADMIN_BASE + "actions", "web"
                ),
                NavigationItem(
                    "acquisition-web", "Akquise", ADMIN_BASE + "acquisition", "web"
                ),
                NavigationItem("orders", "Bestellungen", ADMIN_BASE + "orders", "web"),
                NavigationItem(
                    "invoices", "Rechnungen", ADMIN_BASE + "invoices", "web"
                ),
                NavigationItem("members", "Mitglieder", ADMIN_BASE + "members", "web"),
                NavigationItem("activities", "Neues", ADMIN_BASE + "activities", "web"),
            )
        )
    # The PWA acquisition board shows the charity admin's own action work; a
    # system admin without that role has none there.
    if ActionRole.CHARITY_ADMIN in action_roles:
        items.append(
            NavigationItem(
                "acquisition-pwa", "Akquise", PWA_BASE + "acquisition", "pwa"
            )
        )
    # Only where a managed action actually delivers (``delivery``: the
    # capability is on and delivery planning is enabled).
    if delivery and (
        principal.is_system_admin or ActionRole.CHARITY_ADMIN in action_roles
    ):
        items.append(
            NavigationItem("delivery", "Auslieferung", ADMIN_BASE + "delivery", "web")
        )
    # The finance manager releases and cancels from the order list
    # (may_manage_finances), so it gets "Bestellungen" without managing.
    if GlobalRole.FINANCE_MANAGER in principal.global_roles:
        items.append(
            NavigationItem("orders", "Bestellungen", ADMIN_BASE + "orders", "web")
        )
    if (
        GlobalRole.FINANCE_READER in principal.global_roles
        or GlobalRole.FINANCE_MANAGER in principal.global_roles
        or ActionRole.FINANCE_READER in action_roles
    ):
        items.append(
            NavigationItem("invoices", "Rechnungen", ADMIN_BASE + "invoices", "web")
        )
    # Only where an action the account manages or reads the finances of
    # takes donations (``donations``: the capability is on).
    if donations:
        items.append(
            NavigationItem("donations", "Spenden", ADMIN_BASE + "donations", "web")
        )
    if ActionRole.ACQUIRER in action_roles:
        items.extend(
            (
                NavigationItem(
                    "sponsors",
                    "Meine Sponsoren",
                    PWA_BASE + "sponsors",
                    "pwa",
                ),
                NavigationItem(
                    "commitment",
                    "Bestellung erfassen",
                    PWA_BASE + "commitments/new",
                    "pwa",
                ),
                NavigationItem(
                    "activities",
                    "Neues",
                    PWA_BASE + "activities",
                    "pwa",
                ),
            )
        )
    if ActionRole.DRIVER in action_roles:
        items.append(
            NavigationItem("delivery", "Auslieferung", PWA_BASE + "delivery", "pwa")
        )

    if cms and (principal.is_system_admin or ActionRole.CHARITY_ADMIN in action_roles):
        items.append(
            NavigationItem(
                "microsite",
                "Microsite bearbeiten",
                "/_emdash/admin/content/campaign_pages",
                "web",
            )
        )

    seen: set[tuple[str, str]] = set()
    unique: list[NavigationItem] = []
    for item in items:
        identity = (item.surface, item.key)
        if identity not in seen:
            seen.add(identity)
            unique.append(item)
    return tuple(unique)


class IdentityQueryService:
    def __init__(
        self,
        repository: IdentityRepository,
        *,
        fresh_login_window: timedelta = timedelta(minutes=15),
        module_navigation: Callable[[IdentityPrincipal], tuple[NavigationItem, ...]]
        | None = None,
        delivery_navigation: Callable[[IdentityPrincipal], Awaitable[bool]]
        | None = None,
        donation_actions: Callable[
            [IdentityPrincipal], Awaitable[tuple[tuple[UUID, str], ...]]
        ]
        | None = None,
        managed_actions: Callable[
            [IdentityPrincipal], Awaitable[tuple[tuple[UUID, str], ...]]
        ]
        | None = None,
        invoice_actions: Callable[
            [IdentityPrincipal], Awaitable[tuple[tuple[UUID, str], ...]]
        ]
        | None = None,
        cms_enabled: bool = False,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if fresh_login_window <= timedelta(0):
            raise ValueError("Das Fresh-Login-Fenster muss positiv sein.")
        self._repository = repository
        self._cms_enabled = cms_enabled
        self._module_navigation = module_navigation
        self._delivery_navigation = delivery_navigation
        self._donation_actions = donation_actions
        self._managed_actions = managed_actions
        self._invoice_actions = invoice_actions
        self._fresh_login_window = fresh_login_window
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    async def authenticate_session(
        self,
        session_token: str | None,
    ) -> AuthenticatedIdentity:
        if session_token is None or not session_token.strip():
            raise AuthenticationRequired(
                "authentication_required",
                "Bitte anmelden, um LeonAid zu verwenden.",
            )
        digest = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
        identity = await self._repository.principal_for_session(
            digest,
            now=self._clock(),
        )
        if identity is None:
            raise AuthenticationRequired(
                "session_invalid",
                "Die Sitzung ist nicht mehr gültig. Bitte erneut anmelden.",
            )
        return identity

    async def authenticate(self, session_token: str | None) -> IdentityPrincipal:
        return (await self.authenticate_session(session_token)).principal

    async def authenticate_fresh(
        self,
        session_token: str | None,
    ) -> IdentityPrincipal:
        return (await self.authenticate_fresh_session(session_token)).principal

    async def authenticate_fresh_session(
        self,
        session_token: str | None,
    ) -> AuthenticatedIdentity:
        now = self._clock()
        identity = await self.authenticate_session(session_token)
        if not identity.session.fresh_at(now, self._fresh_login_window):
            raise AuthenticationRequired(
                "fresh_login_required",
                "Für diese Änderung muss die Anmeldung erneut bestätigt werden.",
            )
        return identity

    async def authenticate_with_freshness(
        self,
        session_token: str | None,
    ) -> tuple[IdentityPrincipal, bool]:
        """The principal and whether its login is fresh, for commands that
        need a fresh login only in some cases (decided inside their
        transaction)."""
        now = self._clock()
        identity = await self.authenticate_session(session_token)
        return (
            identity.principal,
            identity.session.fresh_at(now, self._fresh_login_window),
        )

    async def fresh_until(self, session_token: str | None) -> datetime:
        identity = await self.authenticate_fresh_session(session_token)
        return identity.session.fresh_login_at + self._fresh_login_window

    async def current_identity(self, session_token: str | None) -> CurrentIdentity:
        return await self._identity_view(await self.authenticate_session(session_token))

    async def _identity_view(self, identity: AuthenticatedIdentity) -> CurrentIdentity:
        principal = identity.principal
        memberships = tuple(
            IdentityMembershipView(
                action_id=membership.action_id,
                action_name=membership.action_name,
                role=membership.role,
                role_label=ROLE_LABELS[membership.role],
            )
            for membership in principal.action_memberships
        )
        all_roles: set[GlobalRole | ActionRole] = set(principal.global_roles)
        all_roles.update(item.role for item in principal.action_memberships)
        donation_actions = tuple(
            DonationActionView(action_id=action_id, action_name=action_name)
            for action_id, action_name in (
                await self._donation_actions(principal)
                if self._donation_actions is not None
                else ()
            )
        )
        managed_actions = tuple(
            ManagedActionView(action_id=action_id, action_name=action_name)
            for action_id, action_name in (
                await self._managed_actions(principal)
                if self._managed_actions is not None
                else ()
            )
        )
        invoice_actions = tuple(
            InvoiceActionView(action_id=action_id, action_name=action_name)
            for action_id, action_name in (
                await self._invoice_actions(principal)
                if self._invoice_actions is not None
                else ()
            )
        )
        navigation = navigation_for(
            principal,
            self._module_navigation(principal)
            if self._module_navigation is not None
            else (),
            delivery=(
                await self._delivery_navigation(principal)
                if self._delivery_navigation is not None
                else False
            ),
            cms=self._cms_enabled,
            donations=bool(donation_actions),
        )
        return CurrentIdentity(
            user_id=principal.account.id,
            display_name=principal.account.display_name,
            email=principal.account.email,
            global_roles=tuple(sorted(principal.global_roles, key=str)),
            action_memberships=memberships,
            role_labels=tuple(ROLE_LABELS[role] for role in sorted(all_roles, key=str)),
            navigation=navigation,
            donation_actions=donation_actions,
            managed_actions=managed_actions,
            invoice_actions=invoice_actions,
            session_expires_at=identity.session.expires_at,
            session_last_seen_at=identity.session.last_seen_at,
            fresh_login_at=identity.session.fresh_login_at,
            fresh_until=identity.session.fresh_login_at + self._fresh_login_window,
            landing_path=landing_path(
                principal, navigation, identity.preferred_surface
            ),
            preferred_surface=identity.preferred_surface,
        )

    async def set_preferred_surface(
        self,
        session_token: str | None,
        surface: PreferredSurface | None,
    ) -> CurrentIdentity:
        """Store the start area; only one the member has a role for.

        Loads the session and the navigation once; the stored choice only
        changes the landing path of that view.
        """
        identity = await self.authenticate_session(session_token)
        current = await self._identity_view(identity)
        if surface is not None:
            available = (
                has_back_office(identity.principal)
                if surface is PreferredSurface.WEB
                else has_pwa_work(current.navigation)
            )
            if not available:
                raise Conflict(
                    "preferred_surface_unavailable",
                    "Dieser Bereich steht für Ihre Rollen nicht zur Verfügung.",
                )
        await self._repository.set_preferred_surface(current.user_id, surface)
        return replace(
            current,
            landing_path=landing_path(identity.principal, current.navigation, surface),
            preferred_surface=surface,
        )

    async def list_members(
        self,
        actor: IdentityPrincipal,
        query: MemberDirectoryQuery,
    ) -> MemberDirectoryPage:
        visible_action_ids = member_directory_scope(actor)
        if (
            visible_action_ids is not None
            and query.action_id is not None
            and query.action_id not in visible_action_ids
        ):
            raise PermissionDenied(
                "member_action_scope_forbidden",
                "Mitglieder dürfen nur in selbst verwalteten Aktionen eingesehen werden.",
            )
        snapshot = await self._repository.member_directory_snapshot(
            visible_action_ids=visible_action_ids,
            include_global_roles=actor.is_system_admin,
            now=self._clock(),
        )
        items, total, next_cursor = paginate_member_directory(
            snapshot.members,
            query,
        )
        return MemberDirectoryPage(
            items=items,
            actions=snapshot.actions,
            total=total,
            next_cursor=next_cursor,
            partial=visible_action_ids is not None,
        )

    async def get_member(
        self,
        actor: IdentityPrincipal,
        user_id: UUID,
    ) -> MemberDirectoryMember:
        visible_action_ids = member_directory_scope(actor)
        snapshot = await self._repository.member_directory_snapshot(
            visible_action_ids=visible_action_ids,
            include_global_roles=actor.is_system_admin,
            now=self._clock(),
        )
        for member in snapshot.members:
            if member.user_id == user_id:
                return member
        raise ResourceNotFound(
            "member_not_found",
            "Das Mitglied wurde nicht gefunden.",
        )

    async def member_history(
        self,
        actor: IdentityPrincipal,
        user_id: UUID,
    ) -> tuple[MemberHistoryEntry, ...]:
        """The latest account and role changes, newest first."""

        require_system_admin(actor)
        # Answers 404 for an unknown account instead of an empty history.
        await self.get_member(actor, user_id)
        return await self._repository.member_history(
            user_id, limit=MEMBER_HISTORY_LIMIT
        )


class IdentityAdministrationService:
    def __init__(
        self,
        repository: IdentityRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def require_system_admin(actor: IdentityPrincipal) -> None:
        require_system_admin(actor)

    @staticmethod
    def _validate_role_command(
        *,
        expected_revision: int,
        idempotency_key: str,
    ) -> None:
        if expected_revision < 1:
            raise ApplicationError(
                "account_revision_invalid",
                "Die erwartete Kontorevision muss positiv sein.",
            )
        if not 8 <= len(idempotency_key) <= 160 or any(
            character.isspace() for character in idempotency_key
        ):
            raise ApplicationError(
                "role_assignment_idempotency_key_invalid",
                "Die Vorgangs-ID muss zwischen 8 und 160 Zeichen lang sein "
                "und darf keine Leerzeichen enthalten.",
            )

    async def change_status(
        self,
        actor: IdentityPrincipal,
        target_user_id: UUID,
        target: AccountStatus,
        *,
        expected_revision: int,
        idempotency_key: str,
        request_id: str,
        reason: AccountStatusReason | None = None,
    ) -> AccountStatusChange:
        self.require_system_admin(actor)
        if reason is not None and target is AccountStatus.ACTIVE:
            raise ApplicationError(
                "account_status_reason_invalid",
                "Ein Grund gehört nur zum Sperren oder Archivieren.",
            )
        if actor.account.id == target_user_id and target in {
            AccountStatus.SUSPENDED,
            AccountStatus.ARCHIVED,
        }:
            raise Conflict(
                "account_self_status_change_forbidden",
                "Der eigene Zugang kann nicht gesperrt oder archiviert werden.",
            )
        if expected_revision < 1:
            raise ApplicationError(
                "account_revision_invalid",
                "Die erwartete Kontorevision muss positiv sein.",
            )
        if not 8 <= len(idempotency_key) <= 160 or any(
            character.isspace() for character in idempotency_key
        ):
            raise ApplicationError(
                "account_status_idempotency_key_invalid",
                "Die Vorgangs-ID muss zwischen 8 und 160 Zeichen lang sein "
                "und darf keine Leerzeichen enthalten.",
            )
        request_hash = hashlib.sha256(
            (
                f"{actor.account.id}:{target_user_id}:{target.value}:"
                f"{expected_revision}" + (f":{reason.value}" if reason else "")
            ).encode("utf-8")
        ).hexdigest()
        changed = await self._repository.transition_account_status(
            target_user_id,
            target,
            actor_user_id=actor.account.id,
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            request_id=request_id,
            reason=reason,
        )
        if changed is None:
            raise ResourceNotFound(
                "user_not_found",
                "Das Benutzerkonto wurde nicht gefunden.",
            )
        return changed

    async def add_global_role(
        self,
        actor: IdentityPrincipal,
        target_user_id: UUID,
        role: GlobalRole,
        *,
        enabled: bool,
        expected_revision: int,
        idempotency_key: str,
        request_id: str,
    ) -> RoleAssignmentChange:
        self.require_system_admin(actor)
        self._validate_role_command(
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
        )
        request_hash = hashlib.sha256(
            (
                f"{actor.account.id}:{target_user_id}:global:{role.value}:"
                f"{enabled}:{expected_revision}"
            ).encode("utf-8")
        ).hexdigest()
        result = await self._repository.grant_global_role(
            target_user_id,
            role,
            enabled=enabled,
            actor_user_id=actor.account.id,
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            request_id=request_id,
        )
        if result is None:
            raise ResourceNotFound(
                "user_not_found",
                "Das Benutzerkonto wurde nicht gefunden.",
            )
        return result

    async def add_action_membership(
        self,
        actor: IdentityPrincipal,
        target_user_id: UUID,
        action_id: UUID,
        role: ActionRole,
        *,
        enabled: bool,
        expected_revision: int,
        idempotency_key: str,
        request_id: str,
    ) -> RoleAssignmentChange:
        if not can_manage_action_roles(actor, action_id):
            raise PermissionDenied(
                "role_action_scope_forbidden",
                "Rollen dürfen nur in selbst verwalteten Aktionen geändert werden.",
            )
        self._validate_role_command(
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
        )
        request_hash = hashlib.sha256(
            (
                f"{actor.account.id}:{target_user_id}:{action_id}:{role.value}:"
                f"{enabled}:{expected_revision}"
            ).encode("utf-8")
        ).hexdigest()
        result = await self._repository.grant_action_membership(
            target_user_id,
            action_id,
            role,
            enabled=enabled,
            actor=actor,
            actor_user_id=actor.account.id,
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            request_id=request_id,
        )
        if result is None:
            raise ResourceNotFound(
                "user_or_action_not_found",
                "Mitglied oder Charity-Aktion wurde nicht gefunden.",
            )
        return result
