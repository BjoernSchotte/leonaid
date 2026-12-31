"""PostgreSQL persistence for the neutral CharityAction aggregate."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from leonaid.application.actions import (
    ActionSummary,
    CharityActionRepository,
    PublicationCandidate,
)
from leonaid.application.errors import Conflict
from leonaid.domain.action_templates import (
    ActionConfiguration,
    ActionTemplate,
    ActionTemplateKey,
    ActionTemplateSnapshot,
    ConfiguredOffering,
    ConfiguredOrderForm,
    OfferingStatus,
    OfferingUnit,
    OrderFormConfiguration,
    TemplateOffering,
)
from leonaid.domain.actions import (
    ActionManagementState,
    ActionCapability,
    ActionGoal,
    AdministratorOption,
    Beneficiary,
    CharityAction,
    CharityActionStatus,
    PublicationWindow,
    PublicActionAlias,
)


from leonaid.adapters.postgres.invoice_profiles import ensure_invoice_profiles
from leonaid.application.identity import MemberHistoryOrigin
from leonaid.adapters.postgres.identity import (
    actor_still_manages,
    audit_lead_membership,
    lock_admin_access,
)
from leonaid.adapters.postgres.delivery import (
    has_delivery_capability,
    lock_configuration,
)


class AsyncpgCharityActionRepository(CharityActionRepository):
    def __init__(self, pool: asyncpg.Pool[Any]) -> None:
        self._pool = pool

    async def get(self, action_id: UUID) -> CharityAction | None:
        async with self._pool.acquire() as connection:
            return await self._get(connection, action_id)

    async def list_summaries(
        self,
        action_ids: frozenset[UUID] | None,
    ) -> tuple[ActionSummary, ...]:
        rows = await self._pool.fetch(
            """
            SELECT
                action.id, action.name, action.status,
                action.starts_on, action.ends_on,
                action.goal_value, action.actual_value, action.goal_unit,
                action.currency,
                snapshot.display_name AS template_name,
                coalesce(
                    array_agg(account.display_name ORDER BY account.display_name)
                        FILTER (WHERE account.id IS NOT NULL),
                    '{}'
                ) AS lead_names
            FROM charity_action AS action
            LEFT JOIN action_template_snapshot AS snapshot
              ON snapshot.action_id = action.id
            LEFT JOIN action_membership AS membership
              ON membership.action_id = action.id
             AND membership.role = 'charity_admin'
             AND membership.active_from <= now()
             AND (membership.active_until IS NULL
                  OR membership.active_until > now())
            LEFT JOIN user_account AS account
              ON account.id = membership.user_id
             AND account.status = 'active'
            WHERE $1::uuid[] IS NULL OR action.id = ANY($1::uuid[])
            GROUP BY action.id, snapshot.display_name
            ORDER BY action.starts_on DESC, action.name, action.id
            """,
            None if action_ids is None else list(action_ids),
        )
        return tuple(
            ActionSummary(
                id=row["id"],
                name=str(row["name"]),
                status=CharityActionStatus(str(row["status"])),
                starts_on=row["starts_on"],
                ends_on=row["ends_on"],
                template_name=(
                    str(row["template_name"])
                    if row["template_name"] is not None
                    else None
                ),
                lead_names=tuple(str(name) for name in row["lead_names"]),
                goal=ActionGoal(
                    goal_value=(
                        Decimal(row["goal_value"])
                        if row["goal_value"] is not None
                        else None
                    ),
                    actual_value=Decimal(row["actual_value"]),
                    unit=(
                        str(row["goal_unit"]) if row["goal_unit"] is not None else None
                    ),
                    currency=(
                        str(row["currency"]) if row["currency"] is not None else None
                    ),
                ),
            )
            for row in rows
        )

    async def create(
        self,
        action: CharityAction,
        *,
        responsible_admin_user_id: UUID,
        request_id: str,
        configuration: ActionConfiguration | None = None,
    ) -> CharityAction:
        try:
            async with self._pool.acquire() as connection:
                async with connection.transaction():
                    # The creator becomes the only lead: it must still be
                    # active, under the lock that suspension also takes.
                    # The command's time is taken once the lock is held.
                    occurred_at = await lock_admin_access(connection)
                    if not await connection.fetchval(
                        """
                        SELECT true FROM user_account
                        WHERE id = $1 AND status = 'active'
                        FOR SHARE
                        """,
                        responsible_admin_user_id,
                    ):
                        raise Conflict(
                            "action_responsible_administrator_unavailable",
                            "Mindestens ein ausgewähltes Mitglied ist nicht mehr verfügbar.",
                        )
                    await connection.execute(
                        """
                        INSERT INTO charity_action (
                            id, carrier_name, name, purpose, status,
                            starts_on, ends_on,
                            publication_starts_at, publication_ends_at,
                            archive_slug,
                            goal_value, actual_value, goal_unit, currency,
                            revision, created_at, updated_at,
                            presentation_theme
                        )
                        VALUES (
                            $1, $2, $3, $4, $5,
                            $6, $7,
                            $8, $9,
                            $10,
                            $11, $12, $13, $14,
                            $15, $16, $16,
                            $17
                        )
                        """,
                        action.id,
                        action.carrier_name,
                        action.name,
                        action.purpose,
                        action.status.value,
                        action.starts_on,
                        action.ends_on,
                        (
                            action.publication_window.starts_at
                            if action.publication_window is not None
                            else None
                        ),
                        (
                            action.publication_window.ends_at
                            if action.publication_window is not None
                            else None
                        ),
                        action.archive_slug,
                        action.goal.goal_value,
                        action.goal.actual_value,
                        action.goal.unit,
                        action.goal.currency,
                        action.revision,
                        occurred_at,
                        action.presentation_theme,
                    )
                    await self._insert_capabilities(connection, action)
                    if ActionCapability.INVOICING in action.capabilities:
                        await ensure_invoice_profiles(connection, action_id=action.id)
                    await self._insert_beneficiaries(connection, action, occurred_at)
                    if configuration is not None:
                        await self._insert_configuration(
                            connection,
                            configuration,
                            occurred_at,
                        )
                    await connection.execute(
                        "INSERT INTO action_delivery_configuration(action_id, enabled) VALUES ($1, $2)",
                        action.id,
                        ActionCapability.DELIVERY in action.capabilities,
                    )
                    # The switches for mails to buyers, all off.
                    await connection.execute(
                        "INSERT INTO action_buyer_mail_configuration(action_id) "
                        "VALUES ($1)",
                        action.id,
                    )
                    await connection.execute(
                        """
                        INSERT INTO action_membership (
                            id, action_id, user_id, role, active_from
                        )
                        VALUES ($1, $2, $3, 'charity_admin', $4)
                        """,
                        uuid4(),
                        action.id,
                        responsible_admin_user_id,
                        occurred_at,
                    )
                    await audit_lead_membership(
                        connection,
                        action_id=action.id,
                        user_id=responsible_admin_user_id,
                        enabled=True,
                        via=MemberHistoryOrigin.ACTION_CREATED,
                        actor_user_id=responsible_admin_user_id,
                        request_id=request_id,
                        occurred_at=occurred_at,
                    )
                    await self._audit(
                        connection,
                        action=action,
                        actor_user_id=responsible_admin_user_id,
                        event_type=(
                            "charity_action.copied"
                            if configuration is not None
                            and configuration.snapshot.copied_from_action_id is not None
                            else "charity_action.created"
                        ),
                        request_id=request_id,
                        payload={
                            "status": action.status.value,
                            "capabilities": self._capability_values(action),
                            "beneficiaryCount": len(action.beneficiaries),
                            "goal": self._goal_payload(action.goal),
                            "template": (
                                self._snapshot_reference(configuration)
                                if configuration is not None
                                else None
                            ),
                        },
                        occurred_at=occurred_at,
                    )
        except asyncpg.UniqueViolationError as error:
            raise Conflict(
                "action_archive_slug_conflict",
                "Dieser Archiv-Slug wird bereits von einer Charity-Aktion verwendet.",
            ) from error
        return action

    async def list_latest_templates(self) -> tuple[ActionTemplate, ...]:
        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT DISTINCT ON (template_key)
                    template_key, version
                FROM action_template_version
                WHERE is_available
                ORDER BY template_key, version DESC
                """
            )
            templates: list[ActionTemplate] = []
            for row in rows:
                template = await self._get_template(
                    connection,
                    ActionTemplateKey(str(row["template_key"])),
                    int(row["version"]),
                )
                if template is not None:
                    templates.append(template)
            return tuple(templates)

    async def get_template(
        self,
        template_key: ActionTemplateKey,
        template_version: int | None = None,
    ) -> ActionTemplate | None:
        async with self._pool.acquire() as connection:
            return await self._get_template(
                connection,
                template_key,
                template_version,
            )

    async def get_configuration(
        self,
        action_id: UUID,
    ) -> ActionConfiguration | None:
        async with self._pool.acquire() as connection:
            return await self._get_configuration(connection, action_id)

    async def get_management(
        self,
        action_id: UUID,
    ) -> ActionManagementState | None:
        async with self._pool.acquire() as connection:
            return await self._get_management(connection, action_id)

    async def get_alias_target(
        self,
        public_alias: PublicActionAlias,
    ) -> UUID | None:
        async with self._pool.acquire() as connection:
            target = await connection.fetchval(
                "SELECT action_id FROM public_action_alias WHERE alias = $1",
                public_alias.value,
            )
            return UUID(str(target)) if target is not None else None

    async def get_by_public_alias(
        self,
        public_alias: PublicActionAlias,
    ) -> tuple[CharityAction, ActionConfiguration | None] | None:
        snapshot = await self.get_by_alias_route(public_alias)
        if snapshot is None or not snapshot[2]:
            return None
        return snapshot[0], snapshot[1]

    async def get_by_alias_route(
        self,
        public_alias: PublicActionAlias,
    ) -> tuple[CharityAction, ActionConfiguration | None, bool, bool] | None:
        async with self._pool.acquire() as connection:
            async with connection.transaction(
                isolation="repeatable_read",
                readonly=True,
            ):
                alias_row = await connection.fetchrow(
                    """
                    SELECT action_id, is_primary, campaign_redirect
                    FROM public_action_alias
                    WHERE alias = $1 AND enabled
                    """,
                    public_alias.value,
                )
                if alias_row is None:
                    return None
                action_id = alias_row["action_id"]
                action = await self._get(connection, action_id)
                if action is None:
                    return None
                configuration = await self._get_configuration(connection, action_id)
                return (
                    action,
                    configuration,
                    bool(alias_row["is_primary"]),
                    bool(alias_row["campaign_redirect"]),
                )

    async def list_publication_candidates(
        self,
        evaluated_at: datetime,
    ) -> list[PublicationCandidate]:
        """Active actions whose publication window contains the instant."""
        async with self._pool.acquire() as connection:
            async with connection.transaction(
                isolation="repeatable_read",
                readonly=True,
            ):
                rows = await connection.fetch(
                    """
                    SELECT action.id, alias.alias,
                           COALESCE(alias.campaign_redirect, false) AS campaign_page
                    FROM charity_action AS action
                    LEFT JOIN public_action_alias AS alias
                      ON alias.action_id = action.id
                     AND alias.is_primary AND alias.enabled
                    WHERE action.status = 'active'
                      AND action.publication_starts_at <= $1
                      AND action.publication_ends_at >= $1
                    """,
                    evaluated_at,
                )
                candidates = []
                for row in rows:
                    action = await self._get(connection, row["id"])
                    if action is not None:
                        candidates.append(
                            PublicationCandidate(
                                action=action,
                                primary_alias=row["alias"],
                                campaign_page=bool(row["campaign_page"]),
                            )
                        )
                return candidates

    async def get_by_archive_slug(
        self,
        archive_slug: str,
    ) -> tuple[CharityAction, ActionConfiguration | None] | None:
        async with self._pool.acquire() as connection:
            async with connection.transaction(
                isolation="repeatable_read",
                readonly=True,
            ):
                action_id = await connection.fetchval(
                    """
                    SELECT id
                    FROM charity_action
                    WHERE archive_slug = $1
                    """,
                    archive_slug,
                )
                if action_id is None:
                    return None
                action = await self._get(connection, action_id)
                if action is None:
                    return None
                configuration = await self._get_configuration(connection, action_id)
                return action, configuration

    async def update_details(
        self,
        action: CharityAction,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                changed = await self._advance_revision(
                    connection,
                    action,
                    """
                    carrier_name = $3,
                    name = $4,
                    purpose = $5,
                    starts_on = $6,
                    ends_on = $7,
                    """,
                    action.carrier_name,
                    action.name,
                    action.purpose,
                    action.starts_on,
                    action.ends_on,
                    occurred_at=occurred_at,
                )
                delivery = await lock_configuration(connection, action.id)
                delivery.validate_period(action.starts_on, action.ends_on)
                await self._audit(
                    connection,
                    action=changed,
                    actor_user_id=actor_user_id,
                    event_type="charity_action.details_changed",
                    request_id=request_id,
                    payload={
                        "carrierName": changed.carrier_name,
                        "name": changed.name,
                        "startsOn": changed.starts_on.isoformat(),
                        "endsOn": changed.ends_on.isoformat(),
                        "revision": changed.revision,
                    },
                    occurred_at=occurred_at,
                )
        return changed

    async def replace_publication(
        self,
        action: CharityAction,
        *,
        public_alias: PublicActionAlias | None,
        allowed_previous_target_id: UUID | None,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> ActionManagementState:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute("SELECT pg_advisory_xact_lock(527052)")
                changed = await self._advance_revision(
                    connection,
                    action,
                    """
                    publication_starts_at = $3,
                    publication_ends_at = $4,
                    """,
                    (
                        action.publication_window.starts_at
                        if action.publication_window is not None
                        else None
                    ),
                    (
                        action.publication_window.ends_at
                        if action.publication_window is not None
                        else None
                    ),
                    occurred_at=occurred_at,
                )
                current_alias_row = await connection.fetchrow(
                    """
                    SELECT alias
                    FROM public_action_alias
                    WHERE action_id = $1 AND is_primary
                    FOR UPDATE
                    """,
                    action.id,
                )
                current_alias = (
                    str(current_alias_row["alias"])
                    if current_alias_row is not None
                    else None
                )
                desired_alias = public_alias.value if public_alias is not None else None
                if current_alias != desired_alias:
                    previous_target_id: UUID | None = None
                    if desired_alias is not None:
                        desired_row = await connection.fetchrow(
                            """
                            SELECT action_id, is_primary
                            FROM public_action_alias
                            WHERE alias = $1
                            FOR UPDATE
                            """,
                            desired_alias,
                        )
                        if desired_row is not None and not desired_row["is_primary"]:
                            raise Conflict(
                                "action_public_alias_unavailable",
                                "Dieser öffentliche Alias ist nicht verfügbar.",
                            )
                        previous_target_id = (
                            desired_row["action_id"]
                            if desired_row is not None
                            else None
                        )
                        if (
                            previous_target_id is not None
                            and previous_target_id != action.id
                            and previous_target_id != allowed_previous_target_id
                        ):
                            raise Conflict(
                                "action_public_alias_unavailable",
                                "Dieser öffentliche Alias ist nicht verfügbar.",
                            )
                    await connection.execute(
                        "DELETE FROM public_action_alias WHERE action_id = $1 AND is_primary",
                        action.id,
                    )
                    if (
                        previous_target_id is not None
                        and previous_target_id != action.id
                    ):
                        await connection.execute(
                            "DELETE FROM public_action_alias WHERE alias = $1",
                            desired_alias,
                        )
                        await connection.execute(
                            """
                            UPDATE charity_action
                            SET revision = revision + 1, updated_at = $2
                            WHERE id = $1
                            """,
                            previous_target_id,
                            occurred_at,
                        )
                        await self._audit_by_id(
                            connection,
                            action_id=previous_target_id,
                            actor_user_id=actor_user_id,
                            event_type="charity_action.public_alias_released",
                            request_id=request_id,
                            payload={"publicAlias": desired_alias},
                            occurred_at=occurred_at,
                        )
                    if desired_alias is not None:
                        await connection.execute(
                            """
                            INSERT INTO public_action_alias (
                                alias, action_id, switched_at
                            )
                            VALUES ($1, $2, $3)
                            """,
                            desired_alias,
                            action.id,
                            occurred_at,
                        )
                await self._audit(
                    connection,
                    action=changed,
                    actor_user_id=actor_user_id,
                    event_type="charity_action.publication_changed",
                    request_id=request_id,
                    payload={
                        "publicationStartsAt": (
                            changed.publication_window.starts_at.isoformat()
                            if changed.publication_window is not None
                            else None
                        ),
                        "publicationEndsAt": (
                            changed.publication_window.ends_at.isoformat()
                            if changed.publication_window is not None
                            else None
                        ),
                        "publicAlias": desired_alias,
                        "revision": changed.revision,
                    },
                    occurred_at=occurred_at,
                )
                state = await self._get_management(connection, action.id)
                if state is None:
                    raise RuntimeError("Aktionsverwaltung ging nach Update verloren")
        return state

    async def replace_responsible_administrators(
        self,
        action: CharityAction,
        *,
        responsible_user_ids: frozenset[UUID],
        actor_user_id: UUID,
        request_id: str,
    ) -> ActionManagementState:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                # Same lock as account status and role changes: the new
                # leads must still be active when this commits.
                # The command's time is taken once the lock is held.
                occurred_at = await lock_admin_access(connection)
                if not await actor_still_manages(
                    connection, actor_user_id, now=occurred_at, action_id=action.id
                ):
                    raise Conflict(
                        "role_action_scope_changed",
                        "Ihre Verwaltungsrolle wurde zwischenzeitlich "
                        "geändert. Bitte laden Sie den aktuellen Stand.",
                    )
                available_rows = await connection.fetch(
                    """
                    SELECT id
                    FROM user_account
                    WHERE id = ANY($1::uuid[]) AND status = 'active'
                    FOR SHARE
                    """,
                    list(responsible_user_ids),
                )
                normalized_available_ids = frozenset(
                    row["id"] for row in available_rows
                )
                if normalized_available_ids != responsible_user_ids:
                    raise Conflict(
                        "action_responsible_administrator_unavailable",
                        "Mindestens ein ausgewähltes Mitglied ist nicht mehr verfügbar.",
                    )
                changed = await self._advance_revision(
                    connection,
                    action,
                    "",
                    occurred_at=occurred_at,
                )
                current_ids = {
                    row["user_id"]
                    for row in await connection.fetch(
                        """
                        SELECT user_id
                        FROM action_membership
                        WHERE action_id = $1
                          AND role = 'charity_admin'
                          AND active_until IS NULL
                        """,
                        action.id,
                    )
                }
                await connection.execute(
                    """
                    UPDATE action_membership
                    -- Never before the start (ck_action_membership_period).
                    SET active_until = GREATEST(
                            $2, active_from + interval '1 microsecond'
                        ),
                        updated_at = $2
                    WHERE action_id = $1
                      AND role = 'charity_admin'
                      AND active_until IS NULL
                      AND NOT (user_id = ANY($3::uuid[]))
                    """,
                    action.id,
                    occurred_at,
                    list(responsible_user_ids),
                )
                for user_id in sorted(responsible_user_ids, key=str):
                    await connection.execute(
                        """
                        INSERT INTO action_membership (
                            id, action_id, user_id, role,
                            active_from, active_until, created_at, updated_at
                        )
                        VALUES (
                            $1, $2, $3, 'charity_admin',
                            $4, NULL, $4, $4
                        )
                        ON CONFLICT (action_id, user_id, role)
                        DO UPDATE SET
                            active_from = CASE
                                WHEN action_membership.active_until IS NULL
                                THEN action_membership.active_from
                                ELSE EXCLUDED.active_from
                            END,
                            active_until = NULL,
                            updated_at = EXCLUDED.updated_at
                        """,
                        uuid4(),
                        action.id,
                        user_id,
                        occurred_at,
                    )
                for user_id in sorted(current_ids ^ responsible_user_ids, key=str):
                    await audit_lead_membership(
                        connection,
                        action_id=action.id,
                        user_id=user_id,
                        enabled=user_id in responsible_user_ids,
                        via=MemberHistoryOrigin.ACTION_ADMINS,
                        actor_user_id=actor_user_id,
                        request_id=request_id,
                        occurred_at=occurred_at,
                    )
                await self._audit(
                    connection,
                    action=changed,
                    actor_user_id=actor_user_id,
                    event_type="charity_action.responsibles_changed",
                    request_id=request_id,
                    payload={
                        "responsibleUserIds": [
                            str(item) for item in sorted(responsible_user_ids, key=str)
                        ],
                        "revision": changed.revision,
                    },
                    occurred_at=occurred_at,
                )
                state = await self._get_management(connection, action.id)
                if state is None:
                    raise RuntimeError("Aktionsverwaltung ging nach Update verloren")
        return state

    async def update_goal(
        self,
        action: CharityAction,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                changed = await self._advance_revision(
                    connection,
                    action,
                    """
                    goal_value = $3,
                    actual_value = $4,
                    goal_unit = $5,
                    currency = $6,
                    """,
                    action.goal.goal_value,
                    action.goal.actual_value,
                    action.goal.unit,
                    action.goal.currency,
                    occurred_at=occurred_at,
                )
                await self._audit(
                    connection,
                    action=changed,
                    actor_user_id=actor_user_id,
                    event_type="charity_action.goal_changed",
                    request_id=request_id,
                    payload={
                        **self._goal_payload(changed.goal),
                        "revision": changed.revision,
                    },
                    occurred_at=occurred_at,
                )
        return changed

    async def set_order_form_donation(
        self,
        action_id: UUID,
        *,
        allow_donation: bool,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    UPDATE order_form_configuration
                    SET allow_donation = $2, updated_at = $3
                    WHERE action_id = $1
                    """,
                    action_id,
                    allow_donation,
                    occurred_at,
                )
                await self._audit_by_id(
                    connection,
                    action_id=action_id,
                    actor_user_id=actor_user_id,
                    event_type="order_form_donation_changed",
                    request_id=request_id,
                    payload={"allowDonation": allow_donation},
                    occurred_at=occurred_at,
                )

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
    ) -> None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    UPDATE order_form_configuration
                    SET newsletter_consent_text = $2, photo_consent_text = $3,
                        withdrawal_notice = $4, updated_at = $5
                    WHERE action_id = $1
                    """,
                    action_id,
                    newsletter_consent_text,
                    photo_consent_text,
                    withdrawal_notice,
                    occurred_at,
                )
                # The wording is evidence of what buyers agreed to.
                await self._audit_by_id(
                    connection,
                    action_id=action_id,
                    actor_user_id=actor_user_id,
                    event_type="order_form_options_changed",
                    request_id=request_id,
                    payload={
                        "newsletterConsentText": newsletter_consent_text,
                        "photoConsentText": photo_consent_text,
                        "withdrawalNotice": withdrawal_notice,
                    },
                    occurred_at=occurred_at,
                )

    async def set_order_form_status(
        self,
        action_id: UUID,
        *,
        status: OfferingStatus,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> None:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                previous = await connection.fetchval(
                    """
                    SELECT status FROM order_form_configuration
                    WHERE action_id = $1
                    FOR UPDATE
                    """,
                    action_id,
                )
                await connection.execute(
                    """
                    UPDATE order_form_configuration
                    SET status = $2, updated_at = $3
                    WHERE action_id = $1
                    """,
                    action_id,
                    status.value,
                    occurred_at,
                )
                await self._audit_by_id(
                    connection,
                    action_id=action_id,
                    actor_user_id=actor_user_id,
                    event_type="order_form_status_changed",
                    request_id=request_id,
                    payload={"previousStatus": previous, "status": status.value},
                    occurred_at=occurred_at,
                )

    async def replace_capabilities(
        self,
        action: CharityAction,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                changed = await self._advance_revision(
                    connection,
                    action,
                    "",
                    occurred_at=occurred_at,
                )
                had_delivery = await has_delivery_capability(connection, action.id)
                if (
                    ActionCapability.DONATIONS not in action.capabilities
                    and await connection.fetchval(
                        "SELECT EXISTS (SELECT 1 FROM donation WHERE action_id = $1)",
                        action.id,
                    )
                ):
                    # Without the capability the donations, their pledges and
                    # receipts could no longer be reached. Cancelled ones
                    # count too: they keep their number and documents.
                    raise Conflict(
                        "donations_capability_in_use",
                        "Für diese Aktion sind Spenden erfasst. Die Funktion "
                        "„Spenden“ kann deshalb nicht mehr abgeschaltet werden.",
                    )
                await connection.execute(
                    "DELETE FROM charity_action_capability WHERE action_id = $1",
                    action.id,
                )
                await self._insert_capabilities(connection, action)
                if ActionCapability.INVOICING in action.capabilities:
                    # A profile stays when the capability goes: issued
                    # invoices and their cancellations still need it.
                    await ensure_invoice_profiles(connection, action_id=action.id)
                if had_delivery != (ActionCapability.DELIVERY in action.capabilities):
                    await self._sync_delivery_capability(connection, action)
                await self._audit(
                    connection,
                    action=changed,
                    actor_user_id=actor_user_id,
                    event_type="charity_action.capabilities_changed",
                    request_id=request_id,
                    payload={
                        "capabilities": self._capability_values(changed),
                        "revision": changed.revision,
                    },
                    occurred_at=occurred_at,
                )
        return changed

    @staticmethod
    async def _sync_delivery_capability(
        connection: asyncpg.Connection[Any],
        action: CharityAction,
    ) -> None:
        """Switch delivery planning on/off when the capability is toggled."""
        wanted = ActionCapability.DELIVERY in action.capabilities
        delivery = await lock_configuration(connection, action.id)
        if wanted == delivery.enabled:
            return
        if not wanted and any(not window.retired for window in delivery.windows):
            raise Conflict(
                "delivery_capability_in_use",
                "Bitte zuerst alle Lieferfenster stilllegen, bevor die "
                "Auslieferung deaktiviert wird.",
            )
        await connection.execute(
            """
            INSERT INTO action_delivery_configuration(action_id, enabled)
            VALUES ($1, $2)
            ON CONFLICT (action_id) DO UPDATE
            SET enabled = EXCLUDED.enabled,
                revision = action_delivery_configuration.revision + 1
            """,
            action.id,
            wanted,
        )

    async def replace_offerings(
        self,
        action: CharityAction,
        offerings: tuple[ConfiguredOffering, ...],
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                changed = await self._advance_revision(
                    connection,
                    action,
                    "",
                    occurred_at=occurred_at,
                )
                stored = {
                    row["id"]: row
                    for row in await connection.fetch(
                        """
                        SELECT id, code, name FROM offering
                        WHERE action_id = $1
                        FOR UPDATE
                        """,
                        action.id,
                    )
                }
                kept = {item.id for item in offerings}
                removed = [item for item in stored if item not in kept]
                if removed:
                    in_use = await connection.fetchval(
                        """
                        SELECT name FROM offering
                        WHERE id = ANY($1::uuid[])
                          AND EXISTS (
                              SELECT 1 FROM commitment_line
                              WHERE commitment_line.offering_id = offering.id
                          )
                        ORDER BY name
                        LIMIT 1
                        """,
                        removed,
                    )
                    if in_use is not None:
                        raise Conflict(
                            "offering_in_use",
                            f"„{in_use}“ ist in Bestellungen enthalten und kann "
                            "nicht entfernt werden. Schalten Sie es stattdessen "
                            "auf inaktiv.",
                        )
                    await connection.execute(
                        "DELETE FROM offering WHERE id = ANY($1::uuid[])", removed
                    )
                # Free codes and names first, so two offerings may swap them.
                await connection.execute(
                    """
                    UPDATE offering
                    SET code = 'tmp-' || id::text, name = 'tmp-' || id::text
                    WHERE action_id = $1
                    """,
                    action.id,
                )
                await connection.executemany(
                    """
                    INSERT INTO offering (
                        id, action_id, code, name, status, unit,
                        allowed_quantity_units, pieces_per_unit,
                        unit_price_minor, currency,
                        available_from, available_until,
                        created_at, updated_at, donation_share_minor
                    )
                    VALUES (
                        $1, $2, $3, $4, $5, $6, $7, $8, $9,
                        $10, $11, $12, $13, $13, $14
                    )
                    ON CONFLICT (id) DO UPDATE SET
                        donation_share_minor = EXCLUDED.donation_share_minor,
                        code = EXCLUDED.code,
                        name = EXCLUDED.name,
                        status = EXCLUDED.status,
                        unit = EXCLUDED.unit,
                        allowed_quantity_units = EXCLUDED.allowed_quantity_units,
                        pieces_per_unit = EXCLUDED.pieces_per_unit,
                        unit_price_minor = EXCLUDED.unit_price_minor,
                        currency = EXCLUDED.currency,
                        available_from = EXCLUDED.available_from,
                        available_until = EXCLUDED.available_until,
                        updated_at = EXCLUDED.updated_at
                    WHERE offering.action_id = EXCLUDED.action_id
                    """,
                    [
                        (
                            item.id,
                            action.id,
                            item.definition.code,
                            item.definition.name,
                            item.definition.status.value,
                            item.definition.unit.value,
                            [value.value for value in item.allowed_quantity_units],
                            item.definition.pieces_per_unit,
                            item.definition.unit_price_minor,
                            item.definition.currency,
                            item.available_from,
                            item.available_until,
                            occurred_at,
                            item.definition.donation_share_minor,
                        )
                        for item in offerings
                    ],
                )
                await self._audit(
                    connection,
                    action=changed,
                    actor_user_id=actor_user_id,
                    event_type="charity_action.offerings_changed",
                    request_id=request_id,
                    payload={
                        "offerings": [
                            {
                                "id": str(item.id),
                                "code": item.definition.code,
                                "status": item.definition.status.value,
                                "piecesPerUnit": item.definition.pieces_per_unit,
                                "unitPriceMinor": item.definition.unit_price_minor,
                                "availableUntil": (
                                    item.available_until.isoformat()
                                    if item.available_until is not None
                                    else None
                                ),
                            }
                            for item in offerings
                        ],
                        "removed": [str(item) for item in removed],
                        "revision": changed.revision,
                    },
                    occurred_at=occurred_at,
                )
        return changed

    async def replace_beneficiaries(
        self,
        action: CharityAction,
        *,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                changed = await self._advance_revision(
                    connection,
                    action,
                    "",
                    occurred_at=occurred_at,
                )
                await connection.execute(
                    "DELETE FROM beneficiary WHERE action_id = $1",
                    action.id,
                )
                await self._insert_beneficiaries(connection, action, occurred_at)
                await self._audit(
                    connection,
                    action=changed,
                    actor_user_id=actor_user_id,
                    event_type="charity_action.beneficiaries_changed",
                    request_id=request_id,
                    payload={
                        "beneficiaryCount": len(changed.beneficiaries),
                        "revision": changed.revision,
                    },
                    occurred_at=occurred_at,
                )
        return changed

    async def transition(
        self,
        action: CharityAction,
        *,
        previous_status: CharityActionStatus,
        actor_user_id: UUID,
        request_id: str,
        occurred_at: datetime,
    ) -> CharityAction:
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                changed = await self._advance_revision(
                    connection,
                    action,
                    """
                    status = $3,
                    """,
                    action.status.value,
                    occurred_at=occurred_at,
                )
                delivery = await lock_configuration(connection, action.id)
                if delivery.enabled and action.status in {
                    CharityActionStatus.SCHEDULED,
                    CharityActionStatus.ACTIVE,
                }:
                    moment = datetime.now(timezone.utc)
                    if not any(
                        not w.retired and w.bounds(delivery.timezone)[0] > moment
                        for w in delivery.windows
                    ):
                        raise Conflict(
                            "delivery_windows_required",
                            "Bitte vor der Aktivierung mindestens ein zukünftiges Lieferfenster anlegen.",
                        )
                released_alias: str | None = None
                released_redirects: list[str] = []
                if action.status in {
                    CharityActionStatus.COMPLETED,
                    CharityActionStatus.ARCHIVED,
                }:
                    released_rows = await connection.fetch(
                        """
                        DELETE FROM public_action_alias
                        WHERE action_id = $1
                        RETURNING alias, is_primary
                        """,
                        action.id,
                    )
                    released_alias = next(
                        (
                            str(row["alias"])
                            for row in released_rows
                            if row["is_primary"]
                        ),
                        None,
                    )
                    released_redirects = sorted(
                        str(row["alias"])
                        for row in released_rows
                        if not row["is_primary"]
                    )
                await self._audit(
                    connection,
                    action=changed,
                    actor_user_id=actor_user_id,
                    event_type="charity_action.status_changed",
                    request_id=request_id,
                    payload={
                        "previousStatus": previous_status.value,
                        "newStatus": changed.status.value,
                        "releasedPublicAlias": released_alias,
                        "releasedRedirectAliases": released_redirects,
                        "revision": changed.revision,
                    },
                    occurred_at=occurred_at,
                )
        return changed

    @staticmethod
    async def _get(
        connection: asyncpg.Connection[Any],
        action_id: UUID,
    ) -> CharityAction | None:
        row = await connection.fetchrow(
            """
            SELECT
                id, carrier_name, name, purpose, status,
                starts_on, ends_on,
                publication_starts_at, publication_ends_at,
                archive_slug, goal_value, actual_value, goal_unit, currency,
                revision, presentation_theme
            FROM charity_action
            WHERE id = $1
            """,
            action_id,
        )
        if row is None:
            return None
        capability_rows = await connection.fetch(
            """
            SELECT capability
            FROM charity_action_capability
            WHERE action_id = $1
            ORDER BY capability
            """,
            action_id,
        )
        beneficiary_rows = await connection.fetch(
            """
            SELECT
                id, action_id, organization_name,
                public_description, sort_order
            FROM beneficiary
            WHERE action_id = $1
            ORDER BY sort_order, id
            """,
            action_id,
        )
        return CharityAction(
            id=row["id"],
            carrier_name=str(row["carrier_name"]),
            name=str(row["name"]),
            purpose=str(row["purpose"]),
            status=CharityActionStatus(str(row["status"])),
            starts_on=row["starts_on"],
            ends_on=row["ends_on"],
            archive_slug=str(row["archive_slug"]),
            capabilities=frozenset(
                ActionCapability(str(item["capability"])) for item in capability_rows
            ),
            beneficiaries=tuple(
                Beneficiary(
                    id=item["id"],
                    action_id=item["action_id"],
                    organization_name=str(item["organization_name"]),
                    public_description=str(item["public_description"]),
                    sort_order=int(item["sort_order"]),
                )
                for item in beneficiary_rows
            ),
            goal=ActionGoal(
                goal_value=(
                    Decimal(row["goal_value"])
                    if row["goal_value"] is not None
                    else None
                ),
                actual_value=Decimal(row["actual_value"]),
                unit=str(row["goal_unit"]) if row["goal_unit"] is not None else None,
                currency=str(row["currency"]) if row["currency"] is not None else None,
            ),
            publication_window=(
                PublicationWindow(
                    starts_at=row["publication_starts_at"],
                    ends_at=row["publication_ends_at"],
                )
                if row["publication_starts_at"] is not None
                and row["publication_ends_at"] is not None
                else None
            ),
            revision=int(row["revision"]),
            presentation_theme=(
                str(row["presentation_theme"])
                if row["presentation_theme"] is not None
                else None
            ),
        )

    @staticmethod
    async def _get_configuration(
        connection: asyncpg.Connection[Any],
        action_id: UUID,
    ) -> ActionConfiguration | None:
        snapshot_row = await connection.fetchrow(
            """
            SELECT
                template_key, template_version, display_name,
                copied_from_action_id, configuration
            FROM action_template_snapshot
            WHERE action_id = $1
            """,
            action_id,
        )
        if snapshot_row is None:
            return None
        offering_rows = await connection.fetch(
            """
            SELECT
                id, action_id, code, name, status, unit,
                allowed_quantity_units, pieces_per_unit,
                unit_price_minor, currency, donation_share_minor,
                available_from, available_until
            FROM offering
            WHERE action_id = $1
            ORDER BY code
            """,
            action_id,
        )
        form_row = await connection.fetchrow(
            """
            SELECT
                id, action_id, form_key, status, title, introduction, submit_label,
                require_company_name, require_contact_name, require_email,
                require_phone, require_delivery_address,
                require_billing_address, allow_message, allow_donation,
                newsletter_consent_text, photo_consent_text, withdrawal_notice
            FROM order_form_configuration
            WHERE action_id = $1
            """,
            action_id,
        )
        snapshot_payload = snapshot_row["configuration"]
        if isinstance(snapshot_payload, str):
            snapshot_payload = json.loads(snapshot_payload)
        if not isinstance(snapshot_payload, dict):
            raise RuntimeError("Ungültiger ActionTemplate-Snapshot in PostgreSQL")
        return ActionConfiguration(
            action_id=action_id,
            snapshot=ActionTemplateSnapshot.from_payload(
                template_key=str(snapshot_row["template_key"]),
                template_version=int(snapshot_row["template_version"]),
                display_name=str(snapshot_row["display_name"]),
                copied_from_action_id=snapshot_row["copied_from_action_id"],
                payload=snapshot_payload,
            ),
            offerings=tuple(
                ConfiguredOffering(
                    id=row["id"],
                    action_id=row["action_id"],
                    definition=TemplateOffering(
                        code=str(row["code"]),
                        name=str(row["name"]),
                        status=OfferingStatus(str(row["status"])),
                        unit=OfferingUnit(str(row["unit"])),
                        pieces_per_unit=(
                            int(row["pieces_per_unit"])
                            if row["pieces_per_unit"] is not None
                            else None
                        ),
                        unit_price_minor=int(row["unit_price_minor"]),
                        currency=str(row["currency"]),
                        donation_share_minor=row["donation_share_minor"],
                    ),
                    allowed_quantity_units=frozenset(
                        OfferingUnit(str(value))
                        for value in row["allowed_quantity_units"]
                    ),
                    available_from=row["available_from"],
                    available_until=row["available_until"],
                )
                for row in offering_rows
            ),
            order_form=(
                ConfiguredOrderForm(
                    id=form_row["id"],
                    action_id=form_row["action_id"],
                    configuration=AsyncpgCharityActionRepository._order_form_from_row(
                        form_row
                    ),
                    status=OfferingStatus(str(form_row["status"])),
                )
                if form_row is not None
                else None
            ),
        )

    @staticmethod
    async def _get_management(
        connection: asyncpg.Connection[Any],
        action_id: UUID,
    ) -> ActionManagementState | None:
        action = await AsyncpgCharityActionRepository._get(connection, action_id)
        if action is None:
            return None
        alias = await connection.fetchval(
            "SELECT alias FROM public_action_alias WHERE action_id = $1 AND is_primary AND enabled",
            action_id,
        )
        administrator_rows = await connection.fetch(
            """
            SELECT
                account.id,
                account.display_name,
                account.email,
                account.status = 'active' AS is_available,
                EXISTS (
                    SELECT 1
                    FROM action_membership AS membership
                    WHERE membership.action_id = $1
                      AND membership.user_id = account.id
                      AND membership.role = 'charity_admin'
                      AND membership.active_from <= CURRENT_TIMESTAMP
                      AND (
                        membership.active_until IS NULL
                        OR membership.active_until > CURRENT_TIMESTAMP
                      )
                ) AS is_responsible
            FROM user_account AS account
            WHERE account.status = 'active'
               OR EXISTS (
                    SELECT 1
                    FROM action_membership AS membership
                    WHERE membership.action_id = $1
                      AND membership.user_id = account.id
                      AND membership.role = 'charity_admin'
                      AND membership.active_from <= CURRENT_TIMESTAMP
                      AND (
                        membership.active_until IS NULL
                        OR membership.active_until > CURRENT_TIMESTAMP
                      )
               )
            ORDER BY lower(account.display_name), account.id
            """,
            action_id,
        )
        return ActionManagementState(
            action=action,
            public_alias=(PublicActionAlias(str(alias)) if alias is not None else None),
            administrator_options=tuple(
                AdministratorOption(
                    user_id=row["id"],
                    display_name=str(row["display_name"]),
                    email=str(row["email"]),
                    is_available=bool(row["is_available"]),
                    is_responsible=bool(row["is_responsible"]),
                )
                for row in administrator_rows
            ),
        )

    @staticmethod
    async def _get_template(
        connection: asyncpg.Connection[Any],
        template_key: ActionTemplateKey,
        template_version: int | None,
    ) -> ActionTemplate | None:
        row = await connection.fetchrow(
            """
            SELECT template_key, version, display_name, description,
                presentation_theme
            FROM action_template_version
            WHERE template_key = $1
              AND ($2::integer IS NULL OR version = $2)
              AND is_available
            ORDER BY version DESC
            LIMIT 1
            """,
            template_key.value,
            template_version,
        )
        if row is None:
            return None
        version = int(row["version"])
        capabilities = await connection.fetch(
            """
            SELECT capability
            FROM action_template_capability
            WHERE template_key = $1 AND template_version = $2
            ORDER BY capability
            """,
            template_key.value,
            version,
        )
        offerings = await connection.fetch(
            """
            SELECT
                code, name, status, unit, pieces_per_unit,
                unit_price_minor, currency
            FROM action_template_offering
            WHERE template_key = $1 AND template_version = $2
            ORDER BY sort_order, code
            """,
            template_key.value,
            version,
        )
        form = await connection.fetchrow(
            """
            SELECT
                form_key, title, introduction, submit_label,
                require_company_name, require_contact_name, require_email,
                require_phone, require_delivery_address,
                require_billing_address, allow_message, allow_donation
            FROM action_template_order_form
            WHERE template_key = $1 AND template_version = $2
            """,
            template_key.value,
            version,
        )
        return ActionTemplate(
            key=template_key,
            version=version,
            display_name=str(row["display_name"]),
            description=str(row["description"]),
            capabilities=frozenset(
                ActionCapability(str(item["capability"])) for item in capabilities
            ),
            offerings=tuple(
                TemplateOffering(
                    code=str(item["code"]),
                    name=str(item["name"]),
                    status=OfferingStatus(str(item["status"])),
                    unit=OfferingUnit(str(item["unit"])),
                    pieces_per_unit=(
                        int(item["pieces_per_unit"])
                        if item["pieces_per_unit"] is not None
                        else None
                    ),
                    unit_price_minor=int(item["unit_price_minor"]),
                    currency=str(item["currency"]),
                )
                for item in offerings
            ),
            order_form=(
                AsyncpgCharityActionRepository._order_form_from_row(form)
                if form is not None
                else None
            ),
            presentation_theme=(
                str(row["presentation_theme"])
                if row["presentation_theme"] is not None
                else None
            ),
        )

    @staticmethod
    async def _insert_capabilities(
        connection: asyncpg.Connection[Any],
        action: CharityAction,
    ) -> None:
        if not action.capabilities:
            return
        await connection.executemany(
            """
            INSERT INTO charity_action_capability (action_id, capability)
            VALUES ($1, $2)
            """,
            [
                (action.id, capability.value)
                for capability in sorted(
                    action.capabilities, key=lambda item: item.value
                )
            ],
        )

    @staticmethod
    async def _insert_beneficiaries(
        connection: asyncpg.Connection[Any],
        action: CharityAction,
        occurred_at: datetime,
    ) -> None:
        await connection.executemany(
            """
            INSERT INTO beneficiary (
                id, action_id, organization_name, public_description,
                sort_order, created_at, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, $6)
            """,
            [
                (
                    item.id,
                    item.action_id,
                    item.organization_name,
                    item.public_description,
                    item.sort_order,
                    occurred_at,
                )
                for item in action.beneficiaries
            ],
        )

    @staticmethod
    async def _insert_configuration(
        connection: asyncpg.Connection[Any],
        configuration: ActionConfiguration,
        occurred_at: datetime,
    ) -> None:
        snapshot = configuration.snapshot
        await connection.execute(
            """
            INSERT INTO action_template_snapshot (
                action_id, template_key, template_version, display_name,
                copied_from_action_id, configuration, created_at
            )
            VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7)
            """,
            configuration.action_id,
            snapshot.template_key.value,
            snapshot.template_version,
            snapshot.display_name,
            snapshot.copied_from_action_id,
            json.dumps(snapshot.payload(), separators=(",", ":")),
            occurred_at,
        )
        if configuration.offerings:
            await connection.executemany(
                """
                INSERT INTO offering (
                    id, action_id, code, name, status, unit,
                    allowed_quantity_units, pieces_per_unit,
                    unit_price_minor, currency,
                    available_from, available_until,
                    created_at, updated_at, donation_share_minor
                )
                VALUES (
                    $1, $2, $3, $4, $5, $6, $7, $8, $9,
                    $10, $11, $12, $13, $13, $14
                )
                """,
                [
                    (
                        item.id,
                        item.action_id,
                        item.definition.code,
                        item.definition.name,
                        item.definition.status.value,
                        item.definition.unit.value,
                        [value.value for value in item.allowed_quantity_units],
                        item.definition.pieces_per_unit,
                        item.definition.unit_price_minor,
                        item.definition.currency,
                        item.available_from,
                        item.available_until,
                        occurred_at,
                        item.definition.donation_share_minor,
                    )
                    for item in configuration.offerings
                ],
            )
        if configuration.order_form is not None:
            form = configuration.order_form
            value = form.configuration
            await connection.execute(
                """
                INSERT INTO order_form_configuration (
                    id, action_id, form_key, status, title, introduction,
                    submit_label, require_company_name, require_contact_name,
                    require_email, require_phone, require_delivery_address,
                    require_billing_address, allow_message, allow_donation,
                    newsletter_consent_text, photo_consent_text, withdrawal_notice,
                    created_at, updated_at
                )
                VALUES (
                    $1, $2, $3, 'draft', $4, $5,
                    $6, $7, $8,
                    $9, $10, $11,
                    $12, $13, $15, $16, $17, $18, $14, $14
                )
                """,
                form.id,
                form.action_id,
                value.form_key,
                value.title,
                value.introduction,
                value.submit_label,
                value.require_company_name,
                value.require_contact_name,
                value.require_email,
                value.require_phone,
                value.require_delivery_address,
                value.require_billing_address,
                value.allow_message,
                occurred_at,
                value.allow_donation,
                value.newsletter_consent_text,
                value.photo_consent_text,
                value.withdrawal_notice,
            )

    @staticmethod
    async def _audit(
        connection: asyncpg.Connection[Any],
        *,
        action: CharityAction,
        actor_user_id: UUID,
        event_type: str,
        request_id: str,
        payload: dict[str, object],
        occurred_at: datetime,
    ) -> None:
        await AsyncpgCharityActionRepository._audit_by_id(
            connection,
            action_id=action.id,
            actor_user_id=actor_user_id,
            event_type=event_type,
            request_id=request_id,
            payload=payload,
            occurred_at=occurred_at,
        )

    @staticmethod
    async def _audit_by_id(
        connection: asyncpg.Connection[Any],
        *,
        action_id: UUID,
        actor_user_id: UUID,
        event_type: str,
        request_id: str,
        payload: dict[str, object],
        occurred_at: datetime,
    ) -> None:
        await connection.execute(
            """
            INSERT INTO audit_event (
                id, action_id, actor_user_id, event_type,
                entity_type, entity_id, request_id, payload, occurred_at
            )
            VALUES (
                $1, $2, $3, $4,
                'charity_action', $2, $5, $6::jsonb, $7
            )
            """,
            uuid4(),
            action_id,
            actor_user_id,
            event_type,
            request_id,
            json.dumps(payload, separators=(",", ":")),
            occurred_at,
        )

    @staticmethod
    async def _advance_revision(
        connection: asyncpg.Connection[Any],
        action: CharityAction,
        assignments: str,
        *values: object,
        occurred_at: datetime,
    ) -> CharityAction:
        occurred_at_parameter = len(values) + 3
        revision = await connection.fetchval(
            f"""
            UPDATE charity_action
            SET {assignments}
                revision = revision + 1,
                updated_at = ${occurred_at_parameter}
            WHERE id = $1 AND revision = $2
            RETURNING revision
            """,
            action.id,
            action.revision,
            *values,
            occurred_at,
        )
        if revision is None:
            raise Conflict(
                "action_revision_conflict",
                "Die Charity-Aktion wurde zwischenzeitlich geändert. "
                "Bitte den aktuellen Stand laden und die Eingaben erneut prüfen.",
            )
        changed = action.next_revision()
        if int(revision) != changed.revision:
            raise RuntimeError("PostgreSQL lieferte eine unerwartete Aktionsrevision")
        return changed

    @staticmethod
    def _capability_values(action: CharityAction) -> list[str]:
        return sorted(item.value for item in action.capabilities)

    @staticmethod
    def _goal_payload(goal: ActionGoal) -> dict[str, object]:
        return {
            "goalValue": str(goal.goal_value) if goal.goal_value is not None else None,
            "actualValue": str(goal.actual_value),
            "unit": goal.unit,
            "currency": goal.currency,
        }

    @staticmethod
    def _snapshot_reference(
        configuration: ActionConfiguration,
    ) -> dict[str, object]:
        snapshot = configuration.snapshot
        return {
            "key": snapshot.template_key.value,
            "version": snapshot.template_version,
            "copiedFromActionId": (
                str(snapshot.copied_from_action_id)
                if snapshot.copied_from_action_id is not None
                else None
            ),
        }

    @staticmethod
    def _order_form_from_row(
        row: asyncpg.Record,
    ) -> OrderFormConfiguration:
        return OrderFormConfiguration(
            form_key=str(row["form_key"]),
            title=str(row["title"]),
            introduction=str(row["introduction"]),
            submit_label=str(row["submit_label"]),
            require_company_name=bool(row["require_company_name"]),
            require_contact_name=bool(row["require_contact_name"]),
            require_email=bool(row["require_email"]),
            require_phone=bool(row["require_phone"]),
            require_delivery_address=bool(row["require_delivery_address"]),
            require_billing_address=bool(row["require_billing_address"]),
            allow_message=bool(row["allow_message"]),
            allow_donation=bool(row["allow_donation"]),
            # Templates define no options; only an action's form has them.
            newsletter_consent_text=row.get("newsletter_consent_text"),
            photo_consent_text=row.get("photo_consent_text"),
            withdrawal_notice=row.get("withdrawal_notice"),
        )
