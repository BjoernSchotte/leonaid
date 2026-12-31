"""PostgreSQL identity repository with atomic audit events."""

from __future__ import annotations

import json
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from leonaid.application.errors import Conflict
from leonaid.application.identity import (
    AccountStatusChange,
    AccountStatusReason,
    ROLE_LABELS,
    STATUS_LABELS,
    AuthenticatedIdentity,
    MemberDirectoryAction,
    MemberDirectoryMember,
    MemberDirectoryMembership,
    MemberDirectorySnapshot,
    MemberHistoryEntry,
    MemberHistoryOrigin,
    RoleAssignmentChange,
    PreferredSurface,
)
from leonaid.domain.actions import CharityActionStatus
from leonaid.domain.identity import (
    OPEN_ACTION_STATUSES,
    AccessRemoval,
    AccountStatus,
    ActionMembership,
    ActionRole,
    AdminCoverage,
    AdminInvariant,
    GlobalRole,
    IdentityPrincipal,
    UserAccount,
    admin_invariant_violation,
    charity_admin_required,
)
from leonaid.domain.sessions import UserSession

#: One advisory lock for every command that can change who is an active
#: system admin or an active lead: account status, global roles, action
#: memberships and an action's responsible admins. One key means one lock
#: order, so these commands serialize and each check sees the other's result.
ADMIN_ACCESS_LOCK = "identity.admin_access"


async def lock_admin_access(connection: asyncpg.Connection[Any]) -> datetime:
    """Take the admin-access lock and return the command's time.

    Call first in the transaction and use the returned time for every check
    and every write of the command (``active_from``, ``active_until``,
    revisions, audit). It is read from the database clock once the lock is
    held, so it is later than the time of every command that committed
    before: the commands' times follow their commit order. A time taken
    before the lock did not (lead race of 2026-11-05: a removal that queued
    first but stamped earlier saw a lead another removal had already ended).
    """

    await connection.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
        ADMIN_ACCESS_LOCK,
    )
    locked_at: datetime = await connection.fetchval("SELECT clock_timestamp()")
    return locked_at


async def audit_lead_membership(
    connection: asyncpg.Connection[Any],
    *,
    action_id: UUID,
    user_id: UUID,
    enabled: bool,
    via: MemberHistoryOrigin,
    actor_user_id: UUID,
    request_id: str,
    occurred_at: datetime,
) -> None:
    """Record a charity admin role that a command of the action gave or took.

    The action's own event names only the resulting admins; the account's
    history needs one event per person, as for a role changed directly.
    """

    await connection.execute(
        """
        INSERT INTO audit_event (
            id, action_id, actor_user_id, event_type, entity_type,
            entity_id, request_id, payload, occurred_at
        )
        SELECT $1, $2, $3, $4, 'action_membership', id, $5, $6::jsonb, $7
        FROM action_membership
        WHERE action_id = $2 AND user_id = $8 AND role = 'charity_admin'
        """,
        uuid4(),
        action_id,
        actor_user_id,
        (
            "identity.action_membership.granted"
            if enabled
            else "identity.action_membership.revoked"
        ),
        request_id,
        json.dumps(
            {
                "userId": str(user_id),
                "role": ActionRole.CHARITY_ADMIN.value,
                "enabled": enabled,
                "via": via.value,
            },
            separators=(",", ":"),
            sort_keys=True,
        ),
        occurred_at,
        user_id,
    )


def _stored[T: StrEnum](kind: type[T], value: str | None) -> T | None:
    """A stored value; None for one that only a newer version knows."""

    try:
        return kind(value) if value else None
    except ValueError:
        return None


async def load_admin_coverage(
    connection: asyncpg.Connection[Any],
    *,
    user_id: UUID,
    now: datetime,
    action_id: UUID | None = None,
) -> AdminCoverage:
    """Active system admins, and the active leads of the open actions where
    ``user_id`` currently leads (only ``action_id`` when given). Call under
    :func:`lock_admin_access`.

    ``now`` is the time :func:`lock_admin_access` returned, so every role a
    committed command granted has started and every role it ended has
    ended. A role counts while it has started and has no end
    (``active_until IS NULL``).

    Assumption: no writer schedules a future ``active_from`` or
    ``active_until``; grants and ends are always written with the command's
    own locked time, and invitation accept (outside the lock) writes its
    start with the database clock too. A feature that plans start or end dates must revisit
    this guard, :func:`actor_still_manages` and ``currently_enabled``."""

    system_admins = frozenset(
        row["user_id"]
        for row in await connection.fetch(
            """
            SELECT role.user_id
            FROM user_global_role AS role
            JOIN user_account AS account ON account.id = role.user_id
            WHERE role.role = 'system_admin'
              AND account.status = 'active'
            """
        )
    )
    rows = await connection.fetch(
        """
        SELECT membership.action_id, membership.user_id
        FROM action_membership AS membership
        JOIN user_account AS account ON account.id = membership.user_id
        JOIN charity_action AS action ON action.id = membership.action_id
        WHERE membership.role = 'charity_admin'
          AND account.status = 'active'
          AND membership.active_from <= $2
          AND membership.active_until IS NULL
          AND action.status = ANY($3::text[])
          AND ($4::uuid IS NULL OR membership.action_id = $4)
          AND membership.action_id IN (
            SELECT own.action_id
            FROM action_membership AS own
            WHERE own.user_id = $1
              AND own.role = 'charity_admin'
              AND own.active_from <= $2
              AND own.active_until IS NULL
          )
        """,
        user_id,
        now,
        sorted(status.value for status in OPEN_ACTION_STATUSES),
        action_id,
    )
    leads: dict[UUID, set[UUID]] = {}
    for row in rows:
        leads.setdefault(row["action_id"], set()).add(row["user_id"])
    return AdminCoverage(
        system_admins=system_admins,
        open_action_leads={key: frozenset(value) for key, value in leads.items()},
    )


async def guard_admin_access(
    connection: asyncpg.Connection[Any],
    removal: AccessRemoval,
    *,
    now: datetime,
    action_id: UUID | None = None,
    codes: dict[AdminInvariant, tuple[str, str]],
) -> None:
    """Refuse a removal that leaves no active system admin or an open action
    without an active lead. ``codes`` maps the broken invariant to the
    command's stable error code and message."""

    coverage = await load_admin_coverage(
        connection, user_id=removal.user_id, now=now, action_id=action_id
    )
    violation = admin_invariant_violation(coverage, removal)
    if violation is not None:
        code, message = codes[violation]
        raise Conflict(code, message)


async def actor_still_manages(
    connection: asyncpg.Connection[Any],
    actor_user_id: UUID,
    *,
    now: datetime,
    action_id: UUID | None = None,
) -> bool:
    """Whether the actor is still an active system admin, or (with
    ``action_id``) an active lead of that action. The request was authorized
    before the lock; this re-reads it under :func:`lock_admin_access`."""

    return bool(
        await connection.fetchval(
            """
            SELECT EXISTS (
                SELECT 1
                FROM user_account AS account
                WHERE account.id = $1
                  AND account.status = 'active'
                  AND (
                    EXISTS (
                        SELECT 1 FROM user_global_role AS role
                        WHERE role.user_id = account.id
                          AND role.role = 'system_admin'
                    )
                    OR (
                        $2::uuid IS NOT NULL
                        AND EXISTS (
                            SELECT 1 FROM action_membership AS membership
                            WHERE membership.user_id = account.id
                              AND membership.action_id = $2
                              AND membership.role = 'charity_admin'
                              AND membership.active_from <= $3
                              -- Ended by a committed command, whatever its
                              -- stamp (see load_admin_coverage).
                              AND membership.active_until IS NULL
                        )
                    )
                  )
            )
            """,
            actor_user_id,
            action_id,
            now,
        )
    )


_ADMIN_SCOPE_CHANGED = (
    "admin_scope_changed",
    "Ihre Verwaltungsrolle wurde zwischenzeitlich geändert. Bitte laden Sie "
    "den aktuellen Stand.",
)


_LAST_SYSTEM_ADMIN_ROLE = (
    "last_system_admin_role_forbidden",
    "Die Rolle des letzten aktiven System-Admins kann nicht entfernt werden.",
)
_LAST_CHARITY_ADMIN_ROLE = (
    "last_charity_admin_role_forbidden",
    "Die letzte aktive Charity-Admin-Rolle einer offenen Aktion kann nicht "
    "entfernt werden. Bestimmen Sie zuerst eine weitere aktive Aktionsleitung.",
)
_STATUS_CODES: dict[AccountStatus, dict[AdminInvariant, tuple[str, str]]] = {
    AccountStatus.SUSPENDED: {
        AdminInvariant.LAST_SYSTEM_ADMIN: (
            "last_system_admin_suspension_forbidden",
            "Der letzte aktive System-Admin kann nicht gesperrt werden.",
        ),
        AdminInvariant.LAST_CHARITY_ADMIN: (
            "last_charity_admin_suspension_forbidden",
            "Der letzte aktive Charity-Admin einer offenen Aktion kann "
            "nicht gesperrt werden. Bestimmen Sie zuerst eine weitere aktive "
            "Aktionsleitung.",
        ),
    },
    AccountStatus.ARCHIVED: {
        AdminInvariant.LAST_SYSTEM_ADMIN: (
            "last_system_admin_archival_forbidden",
            "Der letzte aktive System-Admin kann nicht archiviert werden.",
        ),
        AdminInvariant.LAST_CHARITY_ADMIN: (
            "last_charity_admin_archival_forbidden",
            "Der letzte aktive Charity-Admin einer offenen Aktion kann "
            "nicht archiviert werden. Bestimmen Sie zuerst eine weitere aktive "
            "Aktionsleitung.",
        ),
    },
}


def account_from_record(row: asyncpg.Record) -> UserAccount:
    return UserAccount(
        id=row["id"],
        email=str(row["email"]),
        display_name=str(row["display_name"]),
        status=AccountStatus(str(row["status"])),
        email_verified_at=row["email_verified_at"],
        revision=int(row["revision"]),
    )


def replayed_status_change(value: Any) -> AccountStatusChange:
    try:
        if isinstance(value, str):
            value = json.loads(value)
        account_value = value["account"]
        verified_at = account_value.get("emailVerifiedAt")
        return AccountStatusChange(
            account=UserAccount(
                id=UUID(str(account_value["id"])),
                email=str(account_value["email"]),
                display_name=str(account_value["displayName"]),
                status=AccountStatus(str(account_value["status"])),
                email_verified_at=(
                    datetime.fromisoformat(str(verified_at))
                    if verified_at is not None
                    else None
                ),
                revision=int(account_value["revision"]),
            ),
            previous_status=AccountStatus(str(value["previousStatus"])),
            revoked_session_count=int(value["revokedSessionCount"]),
            replayed=True,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError(
            "Der Beleg der Kontostatusänderung ist unvollständig."
        ) from error


def status_change_receipt(change: AccountStatusChange) -> dict[str, Any]:
    account = change.account
    return {
        "account": {
            "id": str(account.id),
            "email": account.email,
            "displayName": account.display_name,
            "status": account.status.value,
            "emailVerifiedAt": (
                account.email_verified_at.isoformat()
                if account.email_verified_at is not None
                else None
            ),
            "revision": account.revision,
        },
        "previousStatus": change.previous_status.value,
        "revokedSessionCount": change.revoked_session_count,
    }


def replayed_role_assignment(value: Any) -> RoleAssignmentChange:
    try:
        if isinstance(value, str):
            value = json.loads(value)
        scope = str(value["scope"])
        role: GlobalRole | ActionRole = (
            GlobalRole(str(value["role"]))
            if scope == "global"
            else ActionRole(str(value["role"]))
        )
        return RoleAssignmentChange(
            user_id=UUID(str(value["userId"])),
            revision=int(value["revision"]),
            role=role,
            enabled=bool(value["enabled"]),
            action_id=(
                UUID(str(value["actionId"]))
                if value.get("actionId") is not None
                else None
            ),
            action_name=(
                str(value["actionName"])
                if value.get("actionName") is not None
                else None
            ),
            replayed=True,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("Der Beleg der Rollenänderung ist unvollständig.") from error


def role_assignment_receipt(change: RoleAssignmentChange) -> dict[str, Any]:
    return {
        "userId": str(change.user_id),
        "revision": change.revision,
        "scope": "global" if isinstance(change.role, GlobalRole) else "action",
        "role": change.role.value,
        "enabled": change.enabled,
        "actionId": str(change.action_id) if change.action_id is not None else None,
        "actionName": change.action_name,
    }


def _finance_scope(principal: IdentityPrincipal) -> tuple[bool, list[UUID] | None]:
    """Whose finances the principal reads, as ``(any, action_ids)``.

    ``action_ids`` is ``None`` for every action (system admin, global finance
    roles) and else the charity-admin and finance-reader memberships; ``any``
    is false when there is nothing to read. The rule of
    ``may_read_invoices``.
    """
    if not principal.account.can_authenticate:
        return False, []
    if (
        principal.is_system_admin
        or GlobalRole.FINANCE_READER in principal.global_roles
        or GlobalRole.FINANCE_MANAGER in principal.global_roles
    ):
        return True, None
    own = [
        membership.action_id
        for membership in principal.action_memberships
        if membership.role in (ActionRole.CHARITY_ADMIN, ActionRole.FINANCE_READER)
    ]
    return bool(own), own


class AsyncpgIdentityRepository:
    def __init__(self, pool: asyncpg.Pool[Any]) -> None:
        self._pool = pool

    async def manages_delivery(self, principal: IdentityPrincipal) -> bool:
        """Whether the principal manages an action with delivery planning on.

        Gates the "Auslieferung" navigation entry: the action carries the
        ``delivery`` capability, its delivery configuration is enabled and
        it is not archived. System admins manage every action; charity
        admins their own.
        """
        managed = (
            None
            if principal.is_system_admin
            else [
                membership.action_id
                for membership in principal.action_memberships
                if membership.role is ActionRole.CHARITY_ADMIN
            ]
        )
        if managed is not None and not managed:
            return False
        async with self._pool.acquire() as connection:
            return bool(
                await connection.fetchval(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM action_delivery_configuration AS configuration
                        JOIN charity_action_capability AS capability
                          ON capability.action_id = configuration.action_id
                         AND capability.capability = 'delivery'
                        JOIN charity_action AS action
                          ON action.id = configuration.action_id
                        WHERE configuration.enabled
                          AND action.status <> 'archived'
                          AND ($1::uuid[] IS NULL
                               OR configuration.action_id = ANY($1::uuid[]))
                    )
                    """,
                    managed,
                )
            )

    async def managed_actions(
        self, principal: IdentityPrincipal
    ) -> tuple[tuple[UUID, str], ...]:
        """The actions the principal manages, newest first: id and name.

        Same rule as ``may_manage_action``: a system admin manages every
        action, a charity admin their own. Archived actions are left out.
        Fills the action pickers of the admin pages and the campaign switcher.
        """
        if not principal.account.can_authenticate:
            return ()
        own = [
            membership.action_id
            for membership in principal.action_memberships
            if membership.role is ActionRole.CHARITY_ADMIN
        ]
        if not principal.is_system_admin and not own:
            return ()
        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT action.id, action.name
                FROM charity_action AS action
                WHERE action.status <> 'archived'
                  AND ($1::uuid[] IS NULL OR action.id = ANY($1::uuid[]))
                ORDER BY action.starts_on DESC, action.name, action.id
                """,
                None if principal.is_system_admin else own,
            )
        return tuple((row["id"], str(row["name"])) for row in rows)

    async def invoice_actions(
        self, principal: IdentityPrincipal
    ) -> tuple[tuple[UUID, str], ...]:
        """The actions whose invoices the principal reads, newest first: id
        and name.

        Same rule as ``may_read_invoices``: system admins and the global
        finance roles read every action, charity admins and finance readers
        their own. Fills the action picker of "Rechnungen", so a global
        finance role without any action membership still reaches the
        invoices it may read and book. Archived actions stay in: their
        invoices remain readable and payable.
        """
        readable, scope = _finance_scope(principal)
        if not readable:
            return ()
        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT action.id, action.name
                FROM charity_action AS action
                WHERE ($1::uuid[] IS NULL OR action.id = ANY($1::uuid[]))
                ORDER BY action.starts_on DESC, action.name, action.id
                """,
                scope,
            )
        return tuple((row["id"], str(row["name"])) for row in rows)

    async def donation_actions(
        self, principal: IdentityPrincipal
    ) -> tuple[tuple[UUID, str], ...]:
        """The actions with the ``donations`` capability whose finances the
        principal reads or manages, newest first: id and name.

        Gates the "Spenden" navigation entry and fills its action picker.
        The rule is the one of the "Rechnungen" entry: system admins and the
        global finance roles see every action, charity admins and finance
        readers their own. Archived actions are left out.
        """
        readable, scope = _finance_scope(principal)
        if not readable:
            return ()
        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT action.id, action.name
                FROM charity_action_capability AS capability
                JOIN charity_action AS action
                  ON action.id = capability.action_id
                WHERE capability.capability = 'donations'
                  AND action.status <> 'archived'
                  AND ($1::uuid[] IS NULL
                       OR capability.action_id = ANY($1::uuid[]))
                ORDER BY action.starts_on DESC, action.name, action.id
                """,
                scope,
            )
        return tuple((row["id"], str(row["name"])) for row in rows)

    async def principal_for_session(
        self,
        token_digest: str,
        *,
        now: datetime,
    ) -> AuthenticatedIdentity | None:
        async with self._pool.acquire() as connection:
            account_row = await connection.fetchrow(
                """
                SELECT
                    account.id,
                    account.email,
                    account.display_name,
                    account.status,
                    account.email_verified_at,
                    account.revision,
                    account.preferred_surface,
                    session.id AS session_id,
                    session.created_at AS session_created_at,
                    session.expires_at AS session_expires_at,
                    session.last_seen_at AS session_last_seen_at,
                    session.fresh_login_at AS session_fresh_login_at,
                    session.revoked_at AS session_revoked_at
                FROM user_session AS session
                JOIN user_account AS account ON account.id = session.user_id
                WHERE session.token_digest = $1
                  AND session.revoked_at IS NULL
                  AND session.expires_at > $2
                  AND account.status = 'active'
                """,
                token_digest,
                now,
            )
            if account_row is None:
                return None
            user_id = account_row["id"]
            role_rows = await connection.fetch(
                """
                SELECT role
                FROM user_global_role
                WHERE user_id = $1
                ORDER BY role
                """,
                user_id,
            )
            membership_rows = await connection.fetch(
                """
                SELECT
                    membership.id,
                    membership.action_id,
                    action.name AS action_name,
                    membership.user_id,
                    membership.role,
                    membership.active_from,
                    membership.active_until,
                    membership.delegate_user_id
                FROM action_membership AS membership
                JOIN charity_action AS action ON action.id = membership.action_id
                WHERE membership.user_id = $1
                  AND membership.active_from <= $2
                  AND (
                    membership.active_until IS NULL
                    OR membership.active_until > $2
                  )
                ORDER BY action.starts_on DESC, action.name, membership.role
                """,
                user_id,
                now,
            )
            await connection.execute(
                """
                UPDATE user_session
                SET last_seen_at = $2,
                    updated_at = $2
                WHERE token_digest = $1
                  AND last_seen_at < $2
                """,
                token_digest,
                now,
            )
        account = account_from_record(account_row)
        principal = IdentityPrincipal(
            account=account,
            global_roles=frozenset(GlobalRole(str(row["role"])) for row in role_rows),
            action_memberships=tuple(
                ActionMembership(
                    id=row["id"],
                    action_id=row["action_id"],
                    action_name=str(row["action_name"]),
                    user_id=row["user_id"],
                    role=ActionRole(str(row["role"])),
                    active_from=row["active_from"],
                    active_until=row["active_until"],
                    delegate_user_id=row["delegate_user_id"],
                )
                for row in membership_rows
            ),
        )
        return AuthenticatedIdentity(
            principal=principal,
            session=UserSession(
                id=account_row["session_id"],
                user_id=account.id,
                created_at=account_row["session_created_at"],
                expires_at=account_row["session_expires_at"],
                last_seen_at=max(account_row["session_last_seen_at"], now),
                fresh_login_at=account_row["session_fresh_login_at"],
                revoked_at=account_row["session_revoked_at"],
            ),
            preferred_surface=(
                PreferredSurface(account_row["preferred_surface"])
                if account_row["preferred_surface"] is not None
                else None
            ),
        )

    async def set_preferred_surface(
        self,
        user_id: UUID,
        surface: PreferredSurface | None,
    ) -> None:
        """A personal setting: no revision, no audit entry."""
        async with self._pool.acquire() as connection:
            await connection.execute(
                "UPDATE user_account SET preferred_surface = $2 WHERE id = $1",
                user_id,
                surface.value if surface is not None else None,
            )

    async def member_directory_snapshot(
        self,
        *,
        visible_action_ids: tuple[UUID, ...] | None,
        include_global_roles: bool,
        now: datetime,
    ) -> MemberDirectorySnapshot:
        visible_ids = None if visible_action_ids is None else list(visible_action_ids)
        async with self._pool.acquire() as connection:
            async with connection.transaction(
                isolation="repeatable_read",
                readonly=True,
            ):
                account_rows = await connection.fetch(
                    """
                    SELECT
                        account.id,
                        account.email,
                        account.display_name,
                        account.status,
                        account.email_verified_at,
                        account.revision
                    FROM user_account AS account
                    WHERE $1::uuid[] IS NULL
                       OR EXISTS (
                            SELECT 1
                            FROM action_membership AS membership
                            WHERE membership.user_id = account.id
                              AND membership.action_id = ANY($1::uuid[])
                              AND membership.active_from <= $2
                              AND (
                                membership.active_until IS NULL
                                OR membership.active_until > $2
                              )
                       )
                    ORDER BY lower(account.display_name), account.id
                    """,
                    visible_ids,
                    now,
                )
                user_ids = [row["id"] for row in account_rows]
                role_rows = (
                    await connection.fetch(
                        """
                        SELECT user_id, role
                        FROM user_global_role
                        WHERE user_id = ANY($1::uuid[])
                        ORDER BY user_id, role
                        """,
                        user_ids,
                    )
                    if include_global_roles and user_ids
                    else []
                )
                membership_rows = (
                    await connection.fetch(
                        """
                        SELECT
                            membership.user_id,
                            membership.action_id,
                            action.name AS action_name,
                            membership.role
                        FROM action_membership AS membership
                        JOIN charity_action AS action
                          ON action.id = membership.action_id
                        WHERE membership.user_id = ANY($1::uuid[])
                          AND membership.active_from <= $2
                          AND (
                            membership.active_until IS NULL
                            OR membership.active_until > $2
                          )
                          AND (
                            $3::uuid[] IS NULL
                            OR membership.action_id = ANY($3::uuid[])
                          )
                        ORDER BY
                            membership.user_id,
                            action.starts_on DESC,
                            action.name,
                            membership.role
                        """,
                        user_ids,
                        now,
                        visible_ids,
                    )
                    if user_ids
                    else []
                )
                session_rows = (
                    await connection.fetch(
                        """
                        SELECT
                            user_id,
                            max(created_at) AS last_login_at,
                            count(*) FILTER (
                                WHERE revoked_at IS NULL
                                  AND expires_at > $2
                            ) AS active_session_count
                        FROM user_session
                        WHERE user_id = ANY($1::uuid[])
                        GROUP BY user_id
                        """,
                        user_ids,
                        now,
                    )
                    if user_ids
                    else []
                )
                if visible_ids is None:
                    action_rows = await connection.fetch(
                        """
                        SELECT
                            action.id,
                            action.name,
                            action.status,
                            EXISTS (
                                SELECT 1
                                FROM charity_action_capability AS capability
                                WHERE capability.action_id = action.id
                                  AND capability.capability = 'delivery'
                            ) AS has_delivery
                        FROM charity_action AS action
                        ORDER BY action.starts_on DESC, action.name, action.id
                        """
                    )
                else:
                    action_rows = await connection.fetch(
                        """
                        SELECT
                            action.id,
                            action.name,
                            action.status,
                            EXISTS (
                                SELECT 1
                                FROM charity_action_capability AS capability
                                WHERE capability.action_id = action.id
                                  AND capability.capability = 'delivery'
                            ) AS has_delivery
                        FROM charity_action AS action
                        WHERE action.id = ANY($1::uuid[])
                        ORDER BY action.starts_on DESC, action.name, action.id
                        """,
                        visible_ids,
                    )

        roles_by_user: dict[UUID, list[GlobalRole]] = {}
        for row in role_rows:
            roles_by_user.setdefault(row["user_id"], []).append(
                GlobalRole(str(row["role"]))
            )
        memberships_by_user: dict[UUID, list[MemberDirectoryMembership]] = {}
        for row in membership_rows:
            role = ActionRole(str(row["role"]))
            memberships_by_user.setdefault(row["user_id"], []).append(
                MemberDirectoryMembership(
                    action_id=row["action_id"],
                    action_name=str(row["action_name"]),
                    role=role,
                    role_label=ROLE_LABELS[role],
                )
            )
        sessions_by_user = {
            row["user_id"]: (
                row["last_login_at"],
                int(row["active_session_count"]),
            )
            for row in session_rows
        }
        members: list[MemberDirectoryMember] = []
        for row in account_rows:
            account = account_from_record(row)
            roles = tuple(roles_by_user.get(account.id, ()))
            last_login_at, active_session_count = sessions_by_user.get(
                account.id,
                (None, 0),
            )
            members.append(
                MemberDirectoryMember(
                    user_id=account.id,
                    display_name=account.display_name,
                    email=account.email,
                    status=account.status,
                    status_label=STATUS_LABELS[account.status],
                    revision=account.revision,
                    global_roles=roles,
                    global_role_labels=tuple(ROLE_LABELS[role] for role in roles),
                    action_memberships=tuple(memberships_by_user.get(account.id, ())),
                    last_login_at=last_login_at,
                    active_session_count=active_session_count,
                )
            )
        return MemberDirectorySnapshot(
            members=tuple(members),
            actions=tuple(
                MemberDirectoryAction(
                    action_id=row["id"],
                    action_name=str(row["name"]),
                    available_roles=(
                        ActionRole.CHARITY_ADMIN,
                        ActionRole.ACQUIRER,
                        ActionRole.FINANCE_READER,
                        *((ActionRole.DRIVER,) if bool(row["has_delivery"]) else ()),
                    ),
                    lead_required=charity_admin_required(
                        CharityActionStatus(str(row["status"]))
                    ),
                )
                for row in action_rows
            ),
        )

    async def member_history(
        self, user_id: UUID, *, limit: int
    ) -> tuple[MemberHistoryEntry, ...]:
        """Read the account's history from the audit log.

        Sign-ins, sessions and failed attempts are left out: they are no
        change of the account.
        """

        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT
                    event.id,
                    event.event_type,
                    event.occurred_at,
                    event.payload,
                    event.actor_user_id,
                    actor.display_name AS actor_display_name,
                    action.name AS action_name
                FROM audit_event AS event
                LEFT JOIN user_account AS actor ON actor.id = event.actor_user_id
                LEFT JOIN charity_action AS action ON action.id = event.action_id
                WHERE (
                    event.entity_type IN ('user_account', 'user_global_role')
                    AND event.entity_id = $1
                    AND event.event_type IN (
                        'identity.account.created',
                        'identity.account.status_changed',
                        'identity.global_role.granted',
                        'identity.global_role.revoked'
                    )
                ) OR (
                    event.entity_type = 'action_membership'
                    AND event.payload ->> 'userId' = $1::text
                    AND event.event_type IN (
                        'identity.action_membership.granted',
                        'identity.action_membership.revoked'
                    )
                ) OR (
                    event.entity_type = 'email_change_request'
                    AND event.entity_id IN (
                        SELECT id FROM email_change_request WHERE user_id = $1
                    )
                    AND event.event_type IN (
                        'identity.email_change.requested',
                        'identity.email_change.confirmed'
                    )
                )
                ORDER BY event.occurred_at DESC, event.id DESC
                LIMIT $2
                """,
                user_id,
                limit,
            )
        entries: list[MemberHistoryEntry] = []
        for row in rows:
            raw = row["payload"]
            payload = json.loads(raw) if isinstance(raw, str) else raw
            previous = payload.get("previousStatus")
            new = payload.get("newStatus")
            reason = payload.get("reason")
            role = payload.get("role")
            via = payload.get("via")
            if (
                not via
                and row["event_type"] == "identity.action_membership.granted"
                and row["actor_user_id"] == user_id
                and "revision" not in payload
            ):
                # Written before accepted invitations named themselves.
                via = MemberHistoryOrigin.INVITATION.value
            entries.append(
                MemberHistoryEntry(
                    id=row["id"],
                    event_type=str(row["event_type"]),
                    occurred_at=row["occurred_at"],
                    actor_display_name=row["actor_display_name"],
                    action_name=row["action_name"],
                    role=str(role) if role else None,
                    previous_status=AccountStatus(previous) if previous else None,
                    new_status=AccountStatus(new) if new else None,
                    reason=_stored(AccountStatusReason, reason),
                    via=_stored(MemberHistoryOrigin, via),
                )
            )
        return tuple(entries)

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
    ) -> AccountStatusChange | None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                # The command's time is taken once the lock is held.
                occurred_at = await lock_admin_access(connection)
                inserted = await connection.fetchval(
                    """
                    INSERT INTO command_receipt (
                        idempotency_key, command_type, request_hash
                    )
                    VALUES ($1, 'identity.account.status.change', $2)
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING true
                    """,
                    idempotency_key,
                    request_hash,
                )
                if not inserted:
                    receipt = await connection.fetchrow(
                        """
                        SELECT command_type, request_hash, result
                        FROM command_receipt
                        WHERE idempotency_key = $1
                        FOR UPDATE
                        """,
                        idempotency_key,
                    )
                    if receipt is None:
                        raise RuntimeError(
                            "Der Beleg der Kontostatusänderung ist verschwunden."
                        )
                    if (
                        str(receipt["command_type"]) != "identity.account.status.change"
                        or str(receipt["request_hash"]) != request_hash
                    ):
                        raise Conflict(
                            "idempotency_conflict",
                            "Diese Vorgangs-ID wurde bereits für eine andere "
                            "Statusänderung verwendet.",
                        )
                    if receipt["result"] is None:
                        raise Conflict(
                            "idempotency_incomplete",
                            "Die vorherige Statusänderung ist noch nicht "
                            "abgeschlossen. Bitte erneut versuchen.",
                        )
                    return replayed_status_change(receipt["result"])
                if not await actor_still_manages(
                    connection, actor_user_id, now=occurred_at
                ):
                    raise Conflict(*_ADMIN_SCOPE_CHANGED)
                row = await connection.fetchrow(
                    """
                    SELECT
                        id, email, display_name, status, email_verified_at,
                        revision
                    FROM user_account
                    WHERE id = $1
                    FOR NO KEY UPDATE
                    """,
                    user_id,
                )
                if row is None:
                    await connection.execute(
                        """
                        DELETE FROM command_receipt
                        WHERE idempotency_key = $1
                          AND command_type = 'identity.account.status.change'
                          AND result IS NULL
                        """,
                        idempotency_key,
                    )
                    return None
                current = account_from_record(row)
                if current.revision != expected_revision:
                    raise Conflict(
                        "account_revision_conflict",
                        "Der Zugang wurde zwischenzeitlich geändert. "
                        "Bitte den aktuellen Stand laden.",
                    )
                if current.status is AccountStatus.INVITED:
                    raise Conflict(
                        "account_invitation_activation_forbidden",
                        "Ein eingeladener Zugang wird ausschließlich durch "
                        "Annahme der Einladung aktiviert.",
                    )
                changed = current.transition_to(target)
                if changed.status is current.status:
                    raise Conflict(
                        "account_status_unchanged",
                        "Der Zugang besitzt diesen Status bereits.",
                    )
                # Only an active account covers anything; suspending or
                # archiving it must keep every invariant.
                if current.status is AccountStatus.ACTIVE and target in _STATUS_CODES:
                    await guard_admin_access(
                        connection,
                        AccessRemoval.deactivation(user_id),
                        now=occurred_at,
                        codes=_STATUS_CODES[target],
                    )
                revision = await connection.fetchval(
                    """
                    UPDATE user_account
                    SET status = $2,
                        revision = revision + 1,
                        updated_at = $3
                    WHERE id = $1
                      AND revision = $4
                    RETURNING revision
                    """,
                    user_id,
                    target.value,
                    occurred_at,
                    expected_revision,
                )
                if revision is None:
                    raise Conflict(
                        "account_revision_conflict",
                        "Der Zugang wurde zwischenzeitlich geändert. "
                        "Bitte den aktuellen Stand laden.",
                    )
                if int(revision) != changed.revision:
                    raise RuntimeError(
                        "PostgreSQL lieferte eine unerwartete Kontorevision."
                    )
                revoked_session_count = 0
                if target in {AccountStatus.SUSPENDED, AccountStatus.ARCHIVED}:
                    revoked_session_count = int(
                        await connection.fetchval(
                            """
                            WITH revoked AS (
                                UPDATE user_session
                                SET revoked_at = COALESCE(revoked_at, $2),
                                    updated_at = $2
                                WHERE user_id = $1
                                  AND revoked_at IS NULL
                                RETURNING 1
                            )
                            SELECT count(*) FROM revoked
                            """,
                            user_id,
                            occurred_at,
                        )
                    )
                result = AccountStatusChange(
                    account=changed,
                    previous_status=current.status,
                    revoked_session_count=revoked_session_count,
                )
                await self._audit(
                    connection,
                    action_id=None,
                    actor_user_id=actor_user_id,
                    event_type="identity.account.status_changed",
                    entity_type="user_account",
                    entity_id=user_id,
                    request_id=request_id,
                    payload={
                        "previousStatus": current.status.value,
                        "newStatus": target.value,
                        "previousRevision": current.revision,
                        "revision": changed.revision,
                        "revokedSessionCount": revoked_session_count,
                        "idempotencyKey": idempotency_key,
                        **({"reason": reason.value} if reason else {}),
                    },
                    occurred_at=occurred_at,
                )
                receipt_status = await connection.execute(
                    """
                    UPDATE command_receipt
                    SET result = $2::jsonb,
                        completed_at = $3
                    WHERE idempotency_key = $1
                      AND command_type = 'identity.account.status.change'
                      AND result IS NULL
                    """,
                    idempotency_key,
                    json.dumps(
                        status_change_receipt(result),
                        separators=(",", ":"),
                    ),
                    occurred_at,
                )
                if receipt_status != "UPDATE 1":
                    raise RuntimeError(
                        "Der Beleg der Kontostatusänderung konnte nicht "
                        "abgeschlossen werden."
                    )
                return result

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
    ) -> RoleAssignmentChange | None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                # The command's time is taken once the lock is held.
                occurred_at = await lock_admin_access(connection)
                replayed = await self._begin_role_command(
                    connection,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                )
                if replayed is not None:
                    return replayed
                if not await actor_still_manages(
                    connection, actor_user_id, now=occurred_at
                ):
                    raise Conflict(*_ADMIN_SCOPE_CHANGED)
                account = await connection.fetchrow(
                    """
                    SELECT revision
                    FROM user_account
                    WHERE id = $1
                    FOR NO KEY UPDATE
                    """,
                    user_id,
                )
                if account is None:
                    await self._discard_role_command(connection, idempotency_key)
                    return None
                if int(account["revision"]) != expected_revision:
                    raise Conflict(
                        "account_revision_conflict",
                        "Die Rollen wurden zwischenzeitlich geändert. "
                        "Bitte den aktuellen Stand laden.",
                    )
                currently_enabled = bool(
                    await connection.fetchval(
                        """
                        SELECT EXISTS (
                            SELECT 1
                            FROM user_global_role
                            WHERE user_id = $1 AND role = $2
                        )
                        """,
                        user_id,
                        role.value,
                    )
                )
                if currently_enabled == enabled:
                    raise Conflict(
                        "role_assignment_unchanged",
                        "Diese Rolle besitzt bereits den gewünschten Stand.",
                    )
                if not enabled and role is GlobalRole.SYSTEM_ADMIN:
                    await guard_admin_access(
                        connection,
                        AccessRemoval.system_admin_role(user_id),
                        now=occurred_at,
                        codes={
                            AdminInvariant.LAST_SYSTEM_ADMIN: _LAST_SYSTEM_ADMIN_ROLE,
                            AdminInvariant.LAST_CHARITY_ADMIN: _LAST_CHARITY_ADMIN_ROLE,
                        },
                    )
                if enabled:
                    await connection.execute(
                        """
                        INSERT INTO user_global_role (user_id, role, granted_at)
                        VALUES ($1, $2, $3)
                        """,
                        user_id,
                        role.value,
                        occurred_at,
                    )
                else:
                    await connection.execute(
                        """
                        DELETE FROM user_global_role
                        WHERE user_id = $1 AND role = $2
                        """,
                        user_id,
                        role.value,
                    )
                revision = await self._advance_account_revision(
                    connection,
                    user_id=user_id,
                    expected_revision=expected_revision,
                    occurred_at=occurred_at,
                )
                result = RoleAssignmentChange(
                    user_id=user_id,
                    revision=revision,
                    role=role,
                    enabled=enabled,
                )
                await self._audit(
                    connection,
                    action_id=None,
                    actor_user_id=actor_user_id,
                    event_type=(
                        "identity.global_role.granted"
                        if enabled
                        else "identity.global_role.revoked"
                    ),
                    entity_type="user_global_role",
                    entity_id=user_id,
                    request_id=request_id,
                    payload={
                        "role": role.value,
                        "enabled": enabled,
                        "previousRevision": expected_revision,
                        "revision": revision,
                        "idempotencyKey": idempotency_key,
                    },
                    occurred_at=occurred_at,
                )
                await self._complete_role_command(
                    connection,
                    idempotency_key=idempotency_key,
                    result=result,
                    occurred_at=occurred_at,
                )
                return result

    async def grant_action_membership(
        self,
        user_id: UUID,
        action_id: UUID,
        role: ActionRole,
        *,
        enabled: bool,
        actor: IdentityPrincipal,
        actor_user_id: UUID,
        expected_revision: int,
        idempotency_key: str,
        request_hash: str,
        request_id: str,
    ) -> RoleAssignmentChange | None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                # The command's time is taken once the lock is held.
                occurred_at = await lock_admin_access(connection)
                replayed = await self._begin_role_command(
                    connection,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                )
                if replayed is not None:
                    return replayed
                account = await connection.fetchrow(
                    """
                    SELECT revision
                    FROM user_account
                    WHERE id = $1
                    FOR NO KEY UPDATE
                    """,
                    user_id,
                )
                action = await connection.fetchrow(
                    """
                    SELECT id, name, status
                    FROM charity_action
                    WHERE id = $1
                    FOR NO KEY UPDATE
                    """,
                    action_id,
                )
                if account is None or action is None:
                    await self._discard_role_command(connection, idempotency_key)
                    return None
                if int(account["revision"]) != expected_revision:
                    raise Conflict(
                        "account_revision_conflict",
                        "Die Rollen wurden zwischenzeitlich geändert. "
                        "Bitte den aktuellen Stand laden.",
                    )
                if not await actor_still_manages(
                    connection, actor_user_id, now=occurred_at, action_id=action_id
                ):
                    raise Conflict(
                        "role_action_scope_changed",
                        "Ihre Verwaltungsrolle wurde zwischenzeitlich "
                        "geändert. Bitte laden Sie den aktuellen Stand.",
                    )
                if role is ActionRole.DRIVER and not bool(
                    await connection.fetchval(
                        """
                        SELECT EXISTS (
                            SELECT 1
                            FROM charity_action_capability
                            WHERE action_id = $1 AND capability = 'delivery'
                        )
                        """,
                        action_id,
                    )
                ):
                    raise Conflict(
                        "driver_role_capability_missing",
                        "Die Rolle Ausfahrer ist nur für Aktionen mit "
                        "Auslieferung verfügbar.",
                    )
                current = await connection.fetchrow(
                    """
                    SELECT id, active_from, active_until
                    FROM action_membership
                    WHERE action_id = $1 AND user_id = $2 AND role = $3
                    FOR NO KEY UPDATE
                    """,
                    action_id,
                    user_id,
                    role.value,
                )
                # The same rule as the guard (see load_admin_coverage).
                currently_enabled = (
                    current is not None
                    and current["active_from"] <= occurred_at
                    and current["active_until"] is None
                )
                if currently_enabled == enabled:
                    raise Conflict(
                        "role_assignment_unchanged",
                        "Diese Rolle besitzt bereits den gewünschten Stand.",
                    )
                if not enabled and role is ActionRole.CHARITY_ADMIN:
                    await guard_admin_access(
                        connection,
                        AccessRemoval.lead_role(user_id, action_id),
                        now=occurred_at,
                        action_id=action_id,
                        codes={
                            AdminInvariant.LAST_SYSTEM_ADMIN: _LAST_SYSTEM_ADMIN_ROLE,
                            AdminInvariant.LAST_CHARITY_ADMIN: _LAST_CHARITY_ADMIN_ROLE,
                        },
                    )
                membership_id: UUID
                if enabled and current is None:
                    membership_id = uuid4()
                    await connection.execute(
                        """
                        INSERT INTO action_membership (
                            id, action_id, user_id, role, active_from,
                            active_until, created_at, updated_at
                        )
                        VALUES ($1, $2, $3, $4, $5, NULL, $5, $5)
                        """,
                        membership_id,
                        action_id,
                        user_id,
                        role.value,
                        occurred_at,
                    )
                elif enabled:
                    membership_id = current["id"]
                    await connection.execute(
                        """
                        UPDATE action_membership
                        SET active_from = $2,
                            active_until = NULL,
                            updated_at = $2
                        WHERE id = $1
                        """,
                        membership_id,
                        occurred_at,
                    )
                else:
                    membership_id = current["id"]
                    await connection.execute(
                        """
                        UPDATE action_membership
                        -- Never before the start (ck_action_membership_period),
                        -- also if another clock wrote that start.
                        SET active_until = GREATEST(
                                $2, active_from + interval '1 microsecond'
                            ),
                            updated_at = $2
                        WHERE id = $1
                        """,
                        membership_id,
                        occurred_at,
                    )
                revision = await self._advance_account_revision(
                    connection,
                    user_id=user_id,
                    expected_revision=expected_revision,
                    occurred_at=occurred_at,
                )
                result = RoleAssignmentChange(
                    user_id=user_id,
                    revision=revision,
                    role=role,
                    enabled=enabled,
                    action_id=action_id,
                    action_name=str(action["name"]),
                )
                await self._audit(
                    connection,
                    action_id=action_id,
                    actor_user_id=actor_user_id,
                    event_type=(
                        "identity.action_membership.granted"
                        if enabled
                        else "identity.action_membership.revoked"
                    ),
                    entity_type="action_membership",
                    entity_id=membership_id,
                    request_id=request_id,
                    payload={
                        "userId": str(user_id),
                        "role": role.value,
                        "enabled": enabled,
                        "previousRevision": expected_revision,
                        "revision": revision,
                        "idempotencyKey": idempotency_key,
                    },
                    occurred_at=occurred_at,
                )
                await self._complete_role_command(
                    connection,
                    idempotency_key=idempotency_key,
                    result=result,
                    occurred_at=occurred_at,
                )
                return result

    @staticmethod
    async def _begin_role_command(
        connection: asyncpg.Connection[Any],
        *,
        idempotency_key: str,
        request_hash: str,
    ) -> RoleAssignmentChange | None:
        inserted = await connection.fetchval(
            """
            INSERT INTO command_receipt (
                idempotency_key, command_type, request_hash
            )
            VALUES ($1, 'identity.role.assignment.change', $2)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING true
            """,
            idempotency_key,
            request_hash,
        )
        if inserted:
            return None
        receipt = await connection.fetchrow(
            """
            SELECT command_type, request_hash, result
            FROM command_receipt
            WHERE idempotency_key = $1
            FOR UPDATE
            """,
            idempotency_key,
        )
        if receipt is None:
            raise RuntimeError("Der Beleg der Rollenänderung ist verschwunden.")
        if (
            str(receipt["command_type"]) != "identity.role.assignment.change"
            or str(receipt["request_hash"]) != request_hash
        ):
            raise Conflict(
                "idempotency_conflict",
                "Diese Vorgangs-ID wurde bereits für eine andere "
                "Rollenänderung verwendet.",
            )
        if receipt["result"] is None:
            raise Conflict(
                "idempotency_incomplete",
                "Die vorherige Rollenänderung ist noch nicht abgeschlossen.",
            )
        return replayed_role_assignment(receipt["result"])

    @staticmethod
    async def _discard_role_command(
        connection: asyncpg.Connection[Any],
        idempotency_key: str,
    ) -> None:
        await connection.execute(
            """
            DELETE FROM command_receipt
            WHERE idempotency_key = $1
              AND command_type = 'identity.role.assignment.change'
              AND result IS NULL
            """,
            idempotency_key,
        )

    @staticmethod
    async def _advance_account_revision(
        connection: asyncpg.Connection[Any],
        *,
        user_id: UUID,
        expected_revision: int,
        occurred_at: datetime,
    ) -> int:
        revision = await connection.fetchval(
            """
            UPDATE user_account
            SET revision = revision + 1,
                updated_at = $3
            WHERE id = $1 AND revision = $2
            RETURNING revision
            """,
            user_id,
            expected_revision,
            occurred_at,
        )
        if revision is None:
            raise Conflict(
                "account_revision_conflict",
                "Die Rollen wurden zwischenzeitlich geändert. "
                "Bitte den aktuellen Stand laden.",
            )
        return int(revision)

    @staticmethod
    async def _complete_role_command(
        connection: asyncpg.Connection[Any],
        *,
        idempotency_key: str,
        result: RoleAssignmentChange,
        occurred_at: datetime,
    ) -> None:
        status = await connection.execute(
            """
            UPDATE command_receipt
            SET result = $2::jsonb,
                completed_at = $3
            WHERE idempotency_key = $1
              AND command_type = 'identity.role.assignment.change'
              AND result IS NULL
            """,
            idempotency_key,
            json.dumps(role_assignment_receipt(result), separators=(",", ":")),
            occurred_at,
        )
        if status != "UPDATE 1":
            raise RuntimeError(
                "Der Beleg der Rollenänderung konnte nicht abgeschlossen werden."
            )

    @staticmethod
    async def _audit(
        connection: asyncpg.Connection[Any],
        *,
        action_id: UUID | None,
        actor_user_id: UUID,
        event_type: str,
        entity_type: str,
        entity_id: UUID,
        request_id: str,
        payload: dict[str, str | int | bool | None],
        occurred_at: datetime,
    ) -> None:
        await connection.execute(
            """
            INSERT INTO audit_event (
                id,
                action_id,
                actor_user_id,
                event_type,
                entity_type,
                entity_id,
                request_id,
                payload,
                occurred_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9)
            """,
            uuid4(),
            action_id,
            actor_user_id,
            event_type,
            entity_type,
            entity_id,
            request_id,
            json.dumps(payload, separators=(",", ":"), sort_keys=True),
            occurred_at,
        )
