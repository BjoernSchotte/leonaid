#!/usr/bin/env python3
"""Prove POC-040 identity behavior against real PostgreSQL and FastAPI."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx

from leonaid.adapters.postgres.identity import AsyncpgIdentityRepository
from leonaid.adapters.postgres.pool import create_pool
from leonaid.application.errors import Conflict, PermissionDenied
from leonaid.application.identity import IdentityAdministrationService
from leonaid.configuration import DEVELOPMENT_CLUB_NAME
from leonaid.domain.identity import (
    AccountStatus,
    ActionRole,
    GlobalRole,
)

# Module entries every active account sees on both surfaces.
WORK_MODULES = {"surveys", "tasks", "materials", "knowledge", "inbox"}

SYSTEM_ID = UUID("10000000-0000-4000-8000-000000000001")
KLARA_ID = UUID("10000000-0000-4000-8000-000000000002")
ANNA_ID = UUID("10000000-0000-4000-8000-000000000004")
BERND_ID = UUID("10000000-0000-4000-8000-000000000005")
CARLA_ID = UUID("10000000-0000-4000-8000-000000000006")
FINN_ID = UUID("10000000-0000-4000-8000-000000000007")
GESA_ID = UUID("10000000-0000-4000-8000-000000000008")
# Charity admins of the active action besides Klara (multi-role members).
CO_LEAD_IDS = (
    UUID("10000000-0000-4000-8000-000000000011"),
    UUID("10000000-0000-4000-8000-000000000012"),
)
ACTIVE_ACTION_ID = UUID("20000000-0000-4000-8000-000000000001")
ARCHIVED_ACTION_ID = UUID("20000000-0000-4000-8000-000000000002")
FOREIGN_ACTION_ID = UUID("20000000-0000-4000-8000-000000000003")


class ContractFailure(RuntimeError):
    """The real identity stack violated the POC-040 contract."""


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ContractFailure(f"required environment variable missing: {name}")
    return value


async def create_session(
    connection: asyncpg.Connection[Any],
    user_id: UUID,
    *,
    now: datetime,
    fresh_login_at: datetime | None = None,
    created_at: datetime | None = None,
) -> str:
    token = secrets.token_urlsafe(48)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    session_created_at = created_at or now
    await connection.execute(
        """
        INSERT INTO user_session (
            id,
            user_id,
            token_digest,
            expires_at,
            last_seen_at,
            fresh_login_at,
            device_hint,
            created_at,
            updated_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, 'POC-040 real contract', $7, $5)
        """,
        uuid4(),
        user_id,
        digest,
        session_created_at + timedelta(days=90),
        now,
        fresh_login_at or session_created_at,
        session_created_at,
    )
    return token


async def identity_response(
    client: httpx.AsyncClient,
    token: str,
) -> httpx.Response:
    return await client.get(
        "/api/v1/identity/me",
        cookies={"__Host-leonaid_session": token},
        headers={"X-Request-ID": f"poc040:http:{uuid4()}"},
    )


def require_identity(
    response: httpx.Response,
    *,
    display_name: str,
) -> dict[str, Any]:
    if response.status_code != 200:
        raise ContractFailure(
            f"identity request for {display_name} returned "
            f"HTTP {response.status_code}: {response.text[:300]}"
        )
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("displayName") != display_name:
        raise ContractFailure(f"identity response for {display_name} is invalid")
    if response.headers.get("cache-control") != "no-store":
        raise ContractFailure("identity response is not protected against caching")
    installation = payload.get("installation")
    expected_club = os.environ.get("LEONAID_CLUB_NAME") or DEVELOPMENT_CLUB_NAME
    if not isinstance(installation, dict) or installation.get("clubName") != " ".join(
        expected_club.split()
    ):
        raise ContractFailure(
            "identity response does not carry the configured club name"
        )
    return payload


def navigation_keys(payload: dict[str, Any], surface: str) -> set[str]:
    navigation = payload.get("navigation")
    if not isinstance(navigation, list):
        raise ContractFailure("identity response contains no navigation")
    return {
        str(item["key"])
        for item in navigation
        if isinstance(item, dict) and item.get("surface") == surface
    }


def require_http(
    response: httpx.Response,
    expected_status: int,
    message: str,
) -> dict[str, Any]:
    if response.status_code != expected_status:
        raise ContractFailure(
            f"{message}: HTTP {response.status_code}: {response.text[:300]}"
        )
    payload = response.json()
    if not isinstance(payload, dict):
        raise ContractFailure(f"{message}: response is not an object")
    return payload


async def prove_role_administration(
    pool: asyncpg.Pool[Any],
    *,
    base_url: str,
    tokens: dict[str, str],
) -> None:
    system_cookies = {"__Host-leonaid_session": tokens["SYSTEM_SESSION"]}
    stale_system_cookies = {
        "__Host-leonaid_session": tokens["SYSTEM_ROLE_STALE_SESSION"]
    }
    klara_cookies = {"__Host-leonaid_session": tokens["KLARA_SESSION"]}
    anna_cookies = {"__Host-leonaid_session": tokens["ANNA_OLD_SESSION"]}
    successful_commands: set[str] = set()

    async def member_revision(
        client: httpx.AsyncClient,
        user_id: UUID,
    ) -> int:
        payload = require_http(
            await client.get(
                f"/api/v1/admin/members/{user_id}",
                cookies=system_cookies,
            ),
            200,
            "member revision could not be loaded",
        )
        return int(payload["revision"])

    async def change_global_role(
        client: httpx.AsyncClient,
        *,
        cookies: dict[str, str],
        user_id: UUID,
        role: GlobalRole,
        enabled: bool,
        revision: int,
        command_id: str,
        expected_status: int = 200,
    ) -> dict[str, Any]:
        payload = require_http(
            await client.patch(
                f"/api/v1/admin/members/{user_id}/global-roles/{role.value}",
                cookies=cookies,
                headers={
                    "Idempotency-Key": command_id,
                    "X-Request-ID": command_id,
                },
                json={"enabled": enabled, "expectedRevision": revision},
            ),
            expected_status,
            f"global role change {role.value}",
        )
        if expected_status == 200:
            successful_commands.add(command_id)
        return payload

    async def change_action_role(
        client: httpx.AsyncClient,
        *,
        cookies: dict[str, str],
        user_id: UUID,
        action_id: UUID,
        role: ActionRole,
        enabled: bool,
        revision: int,
        command_id: str,
        expected_status: int = 200,
    ) -> dict[str, Any]:
        payload = require_http(
            await client.patch(
                (
                    f"/api/v1/admin/members/{user_id}/actions/"
                    f"{action_id}/roles/{role.value}"
                ),
                cookies=cookies,
                headers={
                    "Idempotency-Key": command_id,
                    "X-Request-ID": command_id,
                },
                json={"enabled": enabled, "expectedRevision": revision},
            ),
            expected_status,
            f"action role change {role.value}",
        )
        if expected_status == 200:
            successful_commands.add(command_id)
        return payload

    async with pool.acquire() as connection:
        outbox_before = int(
            await connection.fetchval("SELECT count(*) FROM outbox_event")
        )
        await connection.execute(
            """
            INSERT INTO charity_action_capability (action_id, capability)
            VALUES ($1, 'delivery')
            ON CONFLICT DO NOTHING
            """,
            ACTIVE_ACTION_ID,
        )

    async with httpx.AsyncClient(base_url=base_url, timeout=20) as client:
        anna_revision = await member_revision(client, ANNA_ID)
        stale = await change_global_role(
            client,
            cookies=stale_system_cookies,
            user_id=ANNA_ID,
            role=GlobalRole.FINANCE_READER,
            enabled=True,
            revision=anna_revision,
            command_id="pilot012:stale:global-finance",
            expected_status=401,
        )
        if stale.get("error", {}).get("code") != "fresh_login_required":
            raise ContractFailure("role change accepted a stale fresh login")

        forbidden_global = await change_global_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            role=GlobalRole.FINANCE_READER,
            enabled=True,
            revision=anna_revision,
            command_id="pilot012:charity:forbidden-global",
            expected_status=403,
        )
        if forbidden_global.get("error", {}).get("code") != "system_admin_required":
            raise ContractFailure(
                "charity admin got no clear scope error for a global role"
            )
        forbidden_foreign = await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            action_id=FOREIGN_ACTION_ID,
            role=ActionRole.ACQUIRER,
            enabled=True,
            revision=anna_revision,
            command_id="pilot012:charity:forbidden-foreign",
            expected_status=403,
        )
        if (
            forbidden_foreign.get("error", {}).get("code")
            != "role_action_scope_forbidden"
        ):
            raise ContractFailure(
                "charity admin got no clear scope error for a foreign action"
            )

        # The last charity admin of a running action stays; the directory
        # tells the UI which actions need one (draft, scheduled, active).
        directory = require_http(
            await client.get(
                "/api/v1/admin/members", params={"limit": 100}, cookies=system_cookies
            ),
            200,
            "member directory could not be loaded",
        )
        lead_required = {
            UUID(item["actionId"]): item["leadRequired"]
            for item in directory["actions"]
        }
        if (
            lead_required.get(ACTIVE_ACTION_ID) is not True
            or lead_required.get(FOREIGN_ACTION_ID) is not True
            or lead_required.get(ARCHIVED_ACTION_ID) is not False
        ):
            raise ContractFailure(
                f"directory reports the wrong lead requirement: {lead_required}"
            )
        # The co-leads may leave while Klara stays; then Klara is the last
        # lead for both last-lead checks below.
        for co_lead in CO_LEAD_IDS:
            left = await change_action_role(
                client,
                cookies=system_cookies,
                user_id=co_lead,
                action_id=ACTIVE_ACTION_ID,
                role=ActionRole.CHARITY_ADMIN,
                enabled=False,
                revision=await member_revision(client, co_lead),
                command_id=f"pilot012:system:co-lead-leaves:{co_lead}",
            )
            if left.get("enabled") is not False:
                raise ContractFailure("a co-lead could not leave the action")
        klara_revision = await member_revision(client, KLARA_ID)
        last_lead = await change_action_role(
            client,
            cookies=system_cookies,
            user_id=KLARA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.CHARITY_ADMIN,
            enabled=False,
            revision=klara_revision,
            command_id="pilot012:system:last-lead",
            expected_status=409,
        )
        if last_lead.get("error", {}).get("code") != (
            "last_charity_admin_role_forbidden"
        ):
            raise ContractFailure("the last charity admin of a running action left")
        if await member_revision(client, KLARA_ID) != klara_revision:
            raise ContractFailure("a refused last-lead revoke changed the member")

        finance_grant_id = "pilot012:charity:finance-grant"
        finance_grant = await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.FINANCE_READER,
            enabled=True,
            revision=anna_revision,
            command_id=finance_grant_id,
        )
        finance_replay = await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.FINANCE_READER,
            enabled=True,
            revision=anna_revision,
            command_id=finance_grant_id,
        )
        if (
            finance_grant.get("replayed") is not False
            or finance_replay.get("replayed") is not True
        ):
            raise ContractFailure("action role change is not idempotent")

        anna_with_finance = require_identity(
            await identity_response(client, tokens["ANNA_OLD_SESSION"]),
            display_name="Anna Akquise",
        )
        if "invoices" not in navigation_keys(anna_with_finance, "web"):
            raise ContractFailure(
                "finance role did not take effect in the next navigation request"
            )
        for path in (
            f"/api/v1/actions/{ACTIVE_ACTION_ID}/invoices",
            f"/api/v1/actions/{ACTIVE_ACTION_ID}/documents",
        ):
            if (await client.get(path, cookies=anna_cookies)).status_code != 200:
                raise ContractFailure(
                    "finance role did not take effect in the next invoice/document request"
                )

        finance_revoke = await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.FINANCE_READER,
            enabled=False,
            revision=int(finance_grant["revision"]),
            command_id="pilot012:charity:finance-revoke",
        )
        anna_without_finance = require_identity(
            await identity_response(client, tokens["ANNA_OLD_SESSION"]),
            display_name="Anna Akquise",
        )
        if "invoices" in navigation_keys(anna_without_finance, "web"):
            raise ContractFailure(
                "revoked finance role stayed effective in the next navigation request"
            )
        for path in (
            f"/api/v1/actions/{ACTIVE_ACTION_ID}/invoices",
            f"/api/v1/actions/{ACTIVE_ACTION_ID}/documents",
        ):
            denied = await client.get(path, cookies=anna_cookies)
            if denied.status_code != 403 or denied.json().get("error", {}).get(
                "code"
            ) not in {"invoice_read_required", "document_download_required"}:
                raise ContractFailure(
                    "revoked finance role stayed effective for invoices/documents"
                )

        async with pool.acquire() as connection:
            membership_before = await connection.fetchrow(
                """
                SELECT id, active_from, active_until
                FROM action_membership
                WHERE action_id = $1 AND user_id = $2 AND role = 'acquirer'
                """,
                ACTIVE_ACTION_ID,
                ANNA_ID,
            )
            association_counts_before = (
                int(
                    await connection.fetchval(
                        """
                        SELECT count(*)
                        FROM acquisition_assignment
                        WHERE action_id = $1 AND acquirer_user_id = $2
                        """,
                        ACTIVE_ACTION_ID,
                        ANNA_ID,
                    )
                ),
                int(
                    await connection.fetchval(
                        """
                        SELECT count(*)
                        FROM acquisition_assignment_history AS history
                        JOIN acquisition_assignment AS assignment
                          ON assignment.id = history.assignment_id
                        WHERE assignment.action_id = $1
                          AND assignment.acquirer_user_id = $2
                        """,
                        ACTIVE_ACTION_ID,
                        ANNA_ID,
                    )
                ),
            )
        if membership_before is None or membership_before["active_until"] is not None:
            raise ContractFailure("golden acquirer membership missing")

        acquirer_revoke = await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.ACQUIRER,
            enabled=False,
            revision=int(finance_revoke["revision"]),
            command_id="pilot012:charity:acquirer-revoke",
        )
        anna_offboarded = require_identity(
            await identity_response(client, tokens["ANNA_OLD_SESSION"]),
            display_name="Anna Akquise",
        )
        if navigation_keys(anna_offboarded, "pwa") != {"overview-pwa"} | WORK_MODULES:
            raise ContractFailure(
                "membership revocation did not take effect in the next PWA request"
            )
        async with pool.acquire() as connection:
            membership_after = await connection.fetchrow(
                """
                SELECT id, active_from, active_until
                FROM action_membership
                WHERE action_id = $1 AND user_id = $2 AND role = 'acquirer'
                """,
                ACTIVE_ACTION_ID,
                ANNA_ID,
            )
            association_counts_after = (
                int(
                    await connection.fetchval(
                        """
                        SELECT count(*)
                        FROM acquisition_assignment
                        WHERE action_id = $1 AND acquirer_user_id = $2
                        """,
                        ACTIVE_ACTION_ID,
                        ANNA_ID,
                    )
                ),
                int(
                    await connection.fetchval(
                        """
                        SELECT count(*)
                        FROM acquisition_assignment_history AS history
                        JOIN acquisition_assignment AS assignment
                          ON assignment.id = history.assignment_id
                        WHERE assignment.action_id = $1
                          AND assignment.acquirer_user_id = $2
                        """,
                        ACTIVE_ACTION_ID,
                        ANNA_ID,
                    )
                ),
            )
        if (
            membership_after is None
            or membership_after["id"] != membership_before["id"]
            or membership_after["active_from"] != membership_before["active_from"]
            or membership_after["active_until"] is None
            or association_counts_after != association_counts_before
        ):
            raise ContractFailure(
                "membership revocation deleted historical domain assignments"
            )
        acquirer_restore = await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.ACQUIRER,
            enabled=True,
            revision=int(acquirer_revoke["revision"]),
            command_id="pilot012:charity:acquirer-restore",
        )

        driver_grant = await change_action_role(
            client,
            cookies=system_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.DRIVER,
            enabled=True,
            revision=int(acquirer_restore["revision"]),
            command_id="pilot012:system:driver-grant",
        )
        anna_with_driver = require_identity(
            await identity_response(client, tokens["ANNA_OLD_SESSION"]),
            display_name="Anna Akquise",
        )
        if "delivery" not in navigation_keys(anna_with_driver, "pwa"):
            raise ContractFailure("driver role did not take effect in the next request")
        await change_action_role(
            client,
            cookies=system_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.DRIVER,
            enabled=False,
            revision=int(driver_grant["revision"]),
            command_id="pilot012:system:driver-revoke",
        )

        klara_revision = await member_revision(client, KLARA_ID)
        system_admin_grant = await change_global_role(
            client,
            cookies=system_cookies,
            user_id=KLARA_ID,
            role=GlobalRole.SYSTEM_ADMIN,
            enabled=True,
            revision=klara_revision,
            command_id="pilot012:system:system-admin-grant",
        )
        klara_as_system = require_identity(
            await identity_response(client, tokens["KLARA_SESSION"]),
            display_name="Klara Kern",
        )
        if "system" not in navigation_keys(klara_as_system, "web"):
            raise ContractFailure(
                "system admin role did not take effect in the next navigation request"
            )
        full_directory = require_http(
            await client.get(
                "/api/v1/admin/members",
                params={"limit": 100},
                cookies=klara_cookies,
            ),
            200,
            "global member list",
        )
        if full_directory.get("partial") is not False:
            raise ContractFailure(
                "system admin role did not take effect on the next list query"
            )
        privacy_export = await client.post(
            "/api/v1/admin/privacy/exports",
            cookies=klara_cookies,
            json={"email": "mara.muster@musterwerk.leonaid.invalid"},
        )
        if privacy_export.status_code != 200:
            raise ContractFailure(
                "system admin role did not take effect on the next export request"
            )
        await change_global_role(
            client,
            cookies=system_cookies,
            user_id=KLARA_ID,
            role=GlobalRole.SYSTEM_ADMIN,
            enabled=False,
            revision=int(system_admin_grant["revision"]),
            command_id="pilot012:system:system-admin-revoke",
        )
        klara_after_system = require_identity(
            await identity_response(client, tokens["KLARA_SESSION"]),
            display_name="Klara Kern",
        )
        if "system" in navigation_keys(klara_after_system, "web"):
            raise ContractFailure(
                "revoked system admin role stayed effective in the next request"
            )
        partial_directory = require_http(
            await client.get(
                "/api/v1/admin/members",
                params={"limit": 100},
                cookies=klara_cookies,
            ),
            200,
            "action-scoped member list",
        )
        if partial_directory.get("partial") is not True:
            raise ContractFailure("revoked system admin role stayed effective on lists")
        denied_export = await client.post(
            "/api/v1/admin/privacy/exports",
            cookies=klara_cookies,
            json={"email": "mara.muster@musterwerk.leonaid.invalid"},
        )
        if (
            denied_export.status_code != 403
            or denied_export.json().get("error", {}).get("code")
            != "privacy_access_required"
        ):
            raise ContractFailure(
                "revoked system admin role stayed effective on export"
            )

        anna_revision = await member_revision(client, ANNA_ID)
        successor_grant = await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.CHARITY_ADMIN,
            enabled=True,
            revision=anna_revision,
            command_id="pilot012:charity:successor-grant",
        )
        klara_revision = await member_revision(client, KLARA_ID)
        klara_revoke = await change_action_role(
            client,
            cookies=system_cookies,
            user_id=KLARA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.CHARITY_ADMIN,
            enabled=False,
            revision=klara_revision,
            command_id="pilot012:system:klara-admin-revoke",
        )
        stale_scope = await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=BERND_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.FINANCE_READER,
            enabled=True,
            revision=await member_revision(client, BERND_ID),
            command_id="pilot012:charity:scope-changed",
            expected_status=403,
        )
        if stale_scope.get("error", {}).get("code") != "role_action_scope_forbidden":
            raise ContractFailure(
                "revoked charity admin role still took effect in the next request"
            )
        klara_restore = await change_action_role(
            client,
            cookies=system_cookies,
            user_id=KLARA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.CHARITY_ADMIN,
            enabled=True,
            revision=int(klara_revoke["revision"]),
            command_id="pilot012:system:klara-admin-restore",
        )
        await change_action_role(
            client,
            cookies=klara_cookies,
            user_id=ANNA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.CHARITY_ADMIN,
            enabled=False,
            revision=int(successor_grant["revision"]),
            command_id="pilot012:charity:successor-revoke",
        )
        last_admin = await change_action_role(
            client,
            cookies=system_cookies,
            user_id=KLARA_ID,
            action_id=ACTIVE_ACTION_ID,
            role=ActionRole.CHARITY_ADMIN,
            enabled=False,
            revision=int(klara_restore["revision"]),
            command_id="pilot012:system:last-charity-admin",
            expected_status=409,
        )
        if (
            last_admin.get("error", {}).get("code")
            != "last_charity_admin_role_forbidden"
        ):
            raise ContractFailure("last charity admin did not return a clear conflict")
        # Both last-lead checks are done: the co-leads return.
        for co_lead in CO_LEAD_IDS:
            await change_action_role(
                client,
                cookies=system_cookies,
                user_id=co_lead,
                action_id=ACTIVE_ACTION_ID,
                role=ActionRole.CHARITY_ADMIN,
                enabled=True,
                revision=await member_revision(client, co_lead),
                command_id=f"pilot012:system:co-lead-returns:{co_lead}",
            )

        finn_revision = await member_revision(client, FINN_ID)

        async def concurrent_global_role(
            role: GlobalRole,
            command_id: str,
        ) -> tuple[GlobalRole, str, httpx.Response]:
            return (
                role,
                command_id,
                await client.patch(
                    (f"/api/v1/admin/members/{FINN_ID}/global-roles/{role.value}"),
                    cookies=system_cookies,
                    headers={
                        "Idempotency-Key": command_id,
                        "X-Request-ID": command_id,
                    },
                    json={"enabled": True, "expectedRevision": finn_revision},
                ),
            )

        concurrent_results = await asyncio.gather(
            concurrent_global_role(
                GlobalRole.FINANCE_READER,
                "pilot012:concurrency:finance-reader",
            ),
            concurrent_global_role(
                GlobalRole.FINANCE_MANAGER,
                "pilot012:concurrency:finance-manager",
            ),
        )
        if sorted(item[2].status_code for item in concurrent_results) != [200, 409]:
            raise ContractFailure("conflicting role changes did not win exactly once")
        winning_role, winning_id, winning_response = next(
            item for item in concurrent_results if item[2].status_code == 200
        )
        losing_role, _, losing_response = next(
            item for item in concurrent_results if item[2].status_code == 409
        )
        successful_commands.add(winning_id)
        winning_payload = winning_response.json()
        if (
            losing_response.json().get("error", {}).get("code")
            != "account_revision_conflict"
            or winning_payload.get("revision") != finn_revision + 1
        ):
            raise ContractFailure("role revision did not resolve concurrency clearly")
        losing_grant = await change_global_role(
            client,
            cookies=system_cookies,
            user_id=FINN_ID,
            role=losing_role,
            enabled=True,
            revision=int(winning_payload["revision"]),
            command_id=f"pilot012:system:{losing_role.value}-grant",
        )
        first_revoke = await change_global_role(
            client,
            cookies=system_cookies,
            user_id=FINN_ID,
            role=winning_role,
            enabled=False,
            revision=int(losing_grant["revision"]),
            command_id=f"pilot012:system:{winning_role.value}-revoke",
        )
        await change_global_role(
            client,
            cookies=system_cookies,
            user_id=FINN_ID,
            role=losing_role,
            enabled=False,
            revision=int(first_revoke["revision"]),
            command_id=f"pilot012:system:{losing_role.value}-revoke",
        )

    async with pool.acquire() as connection:
        outbox_after = int(
            await connection.fetchval("SELECT count(*) FROM outbox_event")
        )
        audit_rows = await connection.fetch(
            """
            SELECT request_id, payload::text AS payload
            FROM audit_event
            WHERE request_id LIKE 'pilot012:%'
              AND event_type IN (
                'identity.global_role.granted',
                'identity.global_role.revoked',
                'identity.action_membership.granted',
                'identity.action_membership.revoked'
              )
            ORDER BY request_id
            """
        )
        receipt_keys = {
            str(row["idempotency_key"])
            for row in await connection.fetch(
                """
                SELECT idempotency_key
                FROM command_receipt
                WHERE command_type = 'identity.role.assignment.change'
                  AND idempotency_key LIKE 'pilot012:%'
                  AND result IS NOT NULL
                """
            )
        }
    audit_keys = {str(row["request_id"]) for row in audit_rows}
    if (
        outbox_after != outbox_before
        or audit_keys != successful_commands
        or receipt_keys != successful_commands
        or len(audit_rows) != len(successful_commands)
        or any("email" in str(row["payload"]).casefold() for row in audit_rows)
    ):
        raise ContractFailure(
            "role changes lack exact, PII-free audit/"
            "idempotency records or triggered unexpected email effects"
        )


async def run(arguments: argparse.Namespace) -> None:
    database_url = require_env("CORE_DATABASE_URL")
    now = datetime.now(timezone.utc)
    connection = await asyncpg.connect(database_url, timeout=10)
    try:
        await connection.execute(
            "DELETE FROM audit_event WHERE request_id LIKE 'poc040:%'"
        )
        await connection.execute(
            "DELETE FROM user_session WHERE device_hint = 'POC-040 real contract'"
        )
        tokens = {
            "SYSTEM_SESSION": await create_session(connection, SYSTEM_ID, now=now),
            "SYSTEM_STALE_SESSION": await create_session(
                connection,
                SYSTEM_ID,
                now=now,
                fresh_login_at=now - timedelta(hours=1),
                created_at=now - timedelta(hours=1),
            ),
            "SYSTEM_ROLE_STALE_SESSION": await create_session(
                connection,
                SYSTEM_ID,
                now=now,
                fresh_login_at=now - timedelta(hours=1),
                created_at=now - timedelta(hours=1),
            ),
            "KLARA_SESSION": await create_session(connection, KLARA_ID, now=now),
            "ANNA_OLD_SESSION": await create_session(connection, ANNA_ID, now=now),
            "ANNA_SECOND_SESSION": await create_session(connection, ANNA_ID, now=now),
            "FINN_SESSION": await create_session(connection, FINN_ID, now=now),
            "GESA_SESSION": await create_session(connection, GESA_ID, now=now),
        }
        original_anna_email = await connection.fetchval(
            "SELECT email FROM user_account WHERE id = $1",
            ANNA_ID,
        )
    finally:
        await connection.close()

    pool = await create_pool(database_url, minimum_size=1, maximum_size=3)
    repository = AsyncpgIdentityRepository(pool)
    administration = IdentityAdministrationService(repository)
    base_url = require_env("LEONAID_API_BASE_URL").rstrip("/")
    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=15) as client:
            system_payload = require_identity(
                await identity_response(client, tokens["SYSTEM_SESSION"]),
                display_name="Simone System",
            )
            klara_payload = require_identity(
                await identity_response(client, tokens["KLARA_SESSION"]),
                display_name="Klara Kern",
            )
            anna_payload = require_identity(
                await identity_response(client, tokens["ANNA_OLD_SESSION"]),
                display_name="Anna Akquise",
            )
            if (
                system_payload.get("globalRoles") != ["system_admin"]
                or system_payload.get("actionMemberships") != []
                or "system" not in navigation_keys(system_payload, "web")
            ):
                raise ContractFailure(
                    "global system role is not cleanly separated from actions"
                )
            klara_memberships = klara_payload.get("actionMemberships")
            if (
                not isinstance(klara_memberships, list)
                or len(klara_memberships) != 2
                or {item.get("role") for item in klara_memberships} != {"charity_admin"}
                or "system" in navigation_keys(klara_payload, "web")
                or "members" not in navigation_keys(klara_payload, "web")
            ):
                raise ContractFailure("action-scoped charity admin view is incorrect")
            if (
                navigation_keys(anna_payload, "pwa")
                != {
                    "overview-pwa",
                    "sponsors",
                    "activities",
                    "commitment",
                }
                | WORK_MODULES
                or navigation_keys(anna_payload, "web") != WORK_MODULES
            ):
                raise ContractFailure("acquirer navigation contains wrong areas")

            suspended = await identity_response(client, tokens["GESA_SESSION"])
            if (
                suspended.status_code != 401
                or suspended.json().get("error", {}).get("code") != "session_invalid"
            ):
                raise ContractFailure("suspended golden account got access")

            email_attempt = await client.patch(
                "/api/v1/identity/me",
                json={"email": "andere@leonaid.invalid"},
                cookies={"__Host-leonaid_session": tokens["ANNA_OLD_SESSION"]},
            )
            if email_attempt.status_code != 405:
                raise ContractFailure(
                    "login email unexpectedly has a self-service path"
                )

        system_identity = await repository.principal_for_session(
            hashlib.sha256(tokens["SYSTEM_SESSION"].encode()).hexdigest(),
            now=now,
        )
        klara_identity = await repository.principal_for_session(
            hashlib.sha256(tokens["KLARA_SESSION"].encode()).hexdigest(),
            now=now,
        )
        if system_identity is None or klara_identity is None:
            raise ContractFailure("real admin principals could not be loaded")
        system = system_identity.principal
        klara = klara_identity.principal

        try:
            await administration.add_global_role(
                klara,
                ANNA_ID,
                GlobalRole.FINANCE_READER,
                enabled=True,
                expected_revision=1,
                idempotency_key="poc040:forbidden:global-role",
                request_id="poc040:forbidden:global-role",
            )
        except PermissionDenied:
            pass
        else:
            raise ContractFailure("charity admin was allowed to grant a global role")

        klara_revision = int(
            await pool.fetchval(
                "SELECT revision FROM user_account WHERE id = $1",
                KLARA_ID,
            )
        )
        global_grant = await administration.add_global_role(
            system,
            KLARA_ID,
            GlobalRole.FINANCE_READER,
            enabled=True,
            expected_revision=klara_revision,
            idempotency_key="poc040:global-role:grant",
            request_id="poc040:global-role:grant",
        )
        if not global_grant.enabled:
            raise ContractFailure("global role was not added")
        global_replay = await administration.add_global_role(
            system,
            KLARA_ID,
            GlobalRole.FINANCE_READER,
            enabled=True,
            expected_revision=klara_revision,
            idempotency_key="poc040:global-role:grant",
            request_id="poc040:global-role:grant:replay",
        )
        if not global_replay.replayed:
            raise ContractFailure("global role change is not repeatable")

        membership_grant = await administration.add_action_membership(
            system,
            KLARA_ID,
            FOREIGN_ACTION_ID,
            ActionRole.FINANCE_READER,
            enabled=True,
            expected_revision=global_grant.revision,
            idempotency_key="poc040:membership:grant",
            request_id="poc040:membership:grant",
        )
        if not membership_grant.enabled:
            raise ContractFailure("second action role was not added")
        membership_replay = await administration.add_action_membership(
            system,
            KLARA_ID,
            FOREIGN_ACTION_ID,
            ActionRole.FINANCE_READER,
            enabled=True,
            expected_revision=global_grant.revision,
            idempotency_key="poc040:membership:grant",
            request_id="poc040:membership:grant:replay",
        )
        if not membership_replay.replayed:
            raise ContractFailure("action role change is not repeatable")

        klara_identity_with_roles = await repository.principal_for_session(
            hashlib.sha256(tokens["KLARA_SESSION"].encode()).hexdigest(),
            now=datetime.now(timezone.utc),
        )
        if klara_identity_with_roles is None:
            raise ContractFailure("Klara's updated roles could not be loaded")
        klara_with_roles = klara_identity_with_roles.principal
        if (
            klara_with_roles.global_roles != frozenset({GlobalRole.FINANCE_READER})
            or len(klara_with_roles.action_memberships) != 3
            or klara_with_roles.roles_for(FOREIGN_ACTION_ID)
            != frozenset({ActionRole.FINANCE_READER})
        ):
            raise ContractFailure(
                "multiple global/action roles were not persisted separately"
            )

        async with httpx.AsyncClient(base_url=base_url, timeout=15) as client:
            system_cookies = {"__Host-leonaid_session": tokens["SYSTEM_SESSION"]}
            system_page = await client.get(
                "/api/v1/admin/members",
                params={"limit": 3},
                cookies=system_cookies,
            )
            if (
                system_page.status_code != 200
                or system_page.headers.get("cache-control") != "no-store"
            ):
                raise ContractFailure(
                    "system admin member list is not reachable securely"
                )
            system_payload = system_page.json()
            first_items = system_payload.get("items")
            next_cursor = system_payload.get("nextCursor")
            if (
                system_payload.get("total") != 12
                or system_payload.get("partial") is not False
                or not isinstance(first_items, list)
                or [item.get("displayName") for item in first_items]
                != ["Anna Akquise", "Bernd Binder", "Carla Club"]
                or not isinstance(next_cursor, str)
            ):
                raise ContractFailure(
                    "system admin sorting or cursor page is incorrect"
                )
            second_page = await client.get(
                "/api/v1/admin/members",
                params={"limit": 3, "cursor": next_cursor},
                cookies=system_cookies,
            )
            if second_page.status_code != 200 or [
                item.get("displayName") for item in second_page.json().get("items", [])
            ] != ["Dana Datenschutz", "Felix Fremd", "Finn Finanzen"]:
                raise ContractFailure("second cursor page is incorrect")

            suspended = await client.get(
                "/api/v1/admin/members",
                params={"status": "suspended"},
                cookies=system_cookies,
            )
            foreign = await client.get(
                "/api/v1/admin/members",
                params={"action_id": str(FOREIGN_ACTION_ID)},
                cookies=system_cookies,
            )
            search = await client.get(
                "/api/v1/admin/members",
                params={"search": "anna akquise"},
                cookies=system_cookies,
            )
            if (
                suspended.status_code != 200
                or [
                    item.get("displayName")
                    for item in suspended.json().get("items", [])
                ]
                != ["Gesa Gesperrt"]
                or foreign.status_code != 200
                or [item.get("displayName") for item in foreign.json().get("items", [])]
                != ["Felix Fremd", "Klara Kern"]
                or search.status_code != 200
                or [item.get("displayName") for item in search.json().get("items", [])]
                != ["Anna Akquise"]
            ):
                raise ContractFailure(
                    "member search, status filter or action filter is incorrect"
                )

            system_detail = await client.get(
                f"/api/v1/admin/members/{KLARA_ID}",
                cookies=system_cookies,
            )
            system_detail_payload = system_detail.json()
            if (
                system_detail.status_code != 200
                or system_detail_payload.get("globalRoles") != ["finance_reader"]
                or len(system_detail_payload.get("actionMemberships", [])) != 3
            ):
                raise ContractFailure("system admin detail does not contain all roles")

            klara_cookies = {"__Host-leonaid_session": tokens["KLARA_SESSION"]}
            klara_page = await client.get(
                "/api/v1/admin/members",
                params={"limit": 100},
                cookies=klara_cookies,
            )
            klara_payload = klara_page.json()
            klara_items = klara_payload.get("items")
            if (
                klara_page.status_code != 200
                or klara_payload.get("partial") is not True
                or klara_payload.get("total") != 8
                or not isinstance(klara_items, list)
                or {item.get("displayName") for item in klara_items}
                != {
                    "Anna Akquise",
                    "Bernd Binder",
                    "Carla Club",
                    "Finn Finanzen",
                    "Gesa Gesperrt",
                    "Kai Kombi",
                    "Klara Kern",
                    "Mara Mehrfach",
                }
                or any(item.get("globalRoles") for item in klara_items)
                or any(
                    membership.get("actionId")
                    not in {str(ACTIVE_ACTION_ID), str(ARCHIVED_ACTION_ID)}
                    for item in klara_items
                    for membership in item.get("actionMemberships", [])
                )
            ):
                raise ContractFailure(
                    "charity admin row-level view or role redaction is incorrect"
                )
            klara_detail = await client.get(
                f"/api/v1/admin/members/{KLARA_ID}",
                cookies=klara_cookies,
            )
            if (
                klara_detail.status_code != 200
                or klara_detail.json().get("globalRoles") != []
                or len(klara_detail.json().get("actionMemberships", [])) != 2
            ):
                raise ContractFailure(
                    "charity admin detail does not redact the foreign scope"
                )
            forbidden_action = await client.get(
                "/api/v1/admin/members",
                params={"action_id": str(FOREIGN_ACTION_ID)},
                cookies=klara_cookies,
            )
            concealed_member = await client.get(
                f"/api/v1/admin/members/{UUID('10000000-0000-4000-8000-000000000003')}",
                cookies=klara_cookies,
            )
            if forbidden_action.status_code != 403:
                raise ContractFailure(
                    "charity admin was allowed to filter by a foreign action"
                )
            if concealed_member.status_code != 404:
                raise ContractFailure("foreign member was not hidden as unknown")

            public_denied = await client.get("/api/v1/admin/members")
            if public_denied.status_code != 401:
                raise ContractFailure("public persona got member list access")

            for persona, token in (
                ("Akquisiteur", tokens["ANNA_OLD_SESSION"]),
                ("Finanzen", tokens["FINN_SESSION"]),
            ):
                denied = await client.get(
                    "/api/v1/admin/members",
                    cookies={"__Host-leonaid_session": token},
                )
                if (
                    denied.status_code != 403
                    or denied.json().get("error", {}).get("code")
                    != "member_directory_forbidden"
                ):
                    raise ContractFailure(f"{persona} got member list access")

        membership_revoke = await administration.add_action_membership(
            system,
            KLARA_ID,
            FOREIGN_ACTION_ID,
            ActionRole.FINANCE_READER,
            enabled=False,
            expected_revision=membership_grant.revision,
            idempotency_key="poc040:membership:revoke",
            request_id="poc040:membership:revoke",
        )
        if membership_revoke.enabled:
            raise ContractFailure("temporary action role was not removed")
        global_revoke = await administration.add_global_role(
            system,
            KLARA_ID,
            GlobalRole.FINANCE_READER,
            enabled=False,
            expected_revision=membership_revoke.revision,
            idempotency_key="poc040:global-role:revoke",
            request_id="poc040:global-role:revoke",
        )
        if global_revoke.enabled:
            raise ContractFailure("temporary global role was not removed")

        await prove_role_administration(pool, base_url=base_url, tokens=tokens)

        async with httpx.AsyncClient(base_url=base_url, timeout=15) as client:
            system_cookies = {
                "__Host-leonaid_session": tokens["SYSTEM_SESSION"],
            }
            stale_system_cookies = {
                "__Host-leonaid_session": tokens["SYSTEM_STALE_SESSION"],
            }
            klara_cookies = {
                "__Host-leonaid_session": tokens["KLARA_SESSION"],
            }
            anna_detail = await client.get(
                f"/api/v1/admin/members/{ANNA_ID}",
                cookies=system_cookies,
            )
            if anna_detail.status_code != 200:
                raise ContractFailure("Anna could not be loaded for the status change")
            anna_payload = anna_detail.json()
            anna_revision = int(anna_payload["revision"])
            if int(anna_payload["activeSessionCount"]) != 2:
                raise ContractFailure(
                    "integration test does not have exactly two active Anna sessions"
                )

            stale_change = await client.patch(
                f"/api/v1/admin/members/{ANNA_ID}/status",
                cookies=stale_system_cookies,
                headers={
                    "Idempotency-Key": "pilot011:stale:suspend",
                    "X-Request-ID": "pilot011:stale:suspend",
                },
                json={
                    "status": "suspended",
                    "expectedRevision": anna_revision,
                },
            )
            if (
                stale_change.status_code != 401
                or stale_change.json().get("error", {}).get("code")
                != "fresh_login_required"
            ):
                raise ContractFailure(
                    "status change did not handle a stale fresh login "
                    f"correctly: HTTP {stale_change.status_code} "
                    f"{stale_change.text[:300]}"
                )

            forbidden_change = await client.patch(
                f"/api/v1/admin/members/{ANNA_ID}/status",
                cookies=klara_cookies,
                headers={
                    "Idempotency-Key": "pilot011:charity-admin:suspend",
                    "X-Request-ID": "pilot011:charity-admin:suspend",
                },
                json={
                    "status": "suspended",
                    "expectedRevision": anna_revision,
                },
            )
            if forbidden_change.status_code != 403:
                raise ContractFailure(
                    "charity admin was allowed to change account status"
                )

            self_change = await client.patch(
                f"/api/v1/admin/members/{SYSTEM_ID}/status",
                cookies=system_cookies,
                headers={
                    "Idempotency-Key": "pilot011:self:suspend",
                    "X-Request-ID": "pilot011:self:suspend",
                },
                json={"status": "suspended", "expectedRevision": 1},
            )
            if (
                self_change.status_code != 409
                or self_change.json().get("error", {}).get("code")
                != "account_self_status_change_forbidden"
            ):
                raise ContractFailure("system admin was able to suspend themselves")

            suspend_body = {
                "status": "suspended",
                "expectedRevision": anna_revision,
                "reason": "device_lost",
            }
            suspend_headers = {
                "Idempotency-Key": "pilot011:anna:suspend",
                "X-Request-ID": "pilot011:anna:suspend",
            }
            suspended = await client.patch(
                f"/api/v1/admin/members/{ANNA_ID}/status",
                cookies=system_cookies,
                headers=suspend_headers,
                json=suspend_body,
            )
            if suspended.status_code != 200:
                raise ContractFailure(
                    f"suspension returned HTTP {suspended.status_code}: "
                    f"{suspended.text[:300]}"
                )
            suspended_payload = suspended.json()
            if (
                suspended_payload.get("status") != "suspended"
                or suspended_payload.get("revokedSessionCount") != 2
                or suspended_payload.get("revision") != anna_revision + 1
                or suspended_payload.get("replayed") is not False
            ):
                raise ContractFailure("suspension response has a wrong atomic record")

            replay = await client.patch(
                f"/api/v1/admin/members/{ANNA_ID}/status",
                cookies=system_cookies,
                headers=suspend_headers,
                json=suspend_body,
            )
            if replay.status_code != 200 or replay.json().get("replayed") is not True:
                raise ContractFailure("status change is not idempotently repeatable")

            for token in (
                tokens["ANNA_OLD_SESSION"],
                tokens["ANNA_SECOND_SESSION"],
            ):
                denied = await identity_response(client, token)
                if denied.status_code != 401:
                    raise ContractFailure(
                        "existing session stayed effective after suspension"
                    )

            async with pool.acquire() as status_connection:
                active_sessions = int(
                    await status_connection.fetchval(
                        """
                        SELECT count(*)
                        FROM user_session
                        WHERE user_id = $1
                          AND revoked_at IS NULL
                        """,
                        ANNA_ID,
                    )
                )
                challenges_before = int(
                    await status_connection.fetchval(
                        "SELECT count(*) FROM login_challenge WHERE user_id = $1",
                        ANNA_ID,
                    )
                )
            if active_sessions != 0:
                raise ContractFailure("PostgreSQL contains active Anna sessions")

            login_request = await client.post(
                "/api/v1/auth/login",
                headers={"X-Request-ID": "pilot011:anna:login-blocked"},
                json={"email": "anna.akquise@leonaid.invalid"},
            )
            if login_request.status_code != 202:
                raise ContractFailure(
                    "login request reveals the suspended account status"
                )
            async with pool.acquire() as status_connection:
                challenges_after = int(
                    await status_connection.fetchval(
                        "SELECT count(*) FROM login_challenge WHERE user_id = $1",
                        ANNA_ID,
                    )
                )
            if challenges_after != challenges_before:
                raise ContractFailure("suspended account got a login challenge")

            reactivated = await client.patch(
                f"/api/v1/admin/members/{ANNA_ID}/status",
                cookies=system_cookies,
                headers={
                    "Idempotency-Key": "pilot011:anna:reactivate",
                    "X-Request-ID": "pilot011:anna:reactivate",
                },
                json={
                    "status": "active",
                    "expectedRevision": suspended_payload["revision"],
                },
            )
            if (
                reactivated.status_code != 200
                or reactivated.json().get("status") != "active"
                or reactivated.json().get("revokedSessionCount") != 0
            ):
                raise ContractFailure("reactivation was not persisted")
            history_path = f"/api/v1/admin/members/{ANNA_ID}/history"
            history = await client.get(history_path, cookies=system_cookies)
            latest = [
                (
                    item["eventType"],
                    item["previousStatus"],
                    item["newStatus"],
                    item["reason"],
                )
                for item in history.json().get("items", [])[:2]
            ]
            if history.status_code != 200 or latest != [
                ("identity.account.status_changed", "suspended", "active", None),
                (
                    "identity.account.status_changed",
                    "active",
                    "suspended",
                    "device_lost",
                ),
            ]:
                raise ContractFailure(f"account history is wrong: {latest}")
            hidden = await client.get(history_path, cookies=klara_cookies)
            if hidden.status_code != 403:
                raise ContractFailure("charity admin was able to read account history")
            unknown = await client.get(
                f"/api/v1/admin/members/{uuid4()}/history", cookies=system_cookies
            )
            if unknown.status_code != 404:
                raise ContractFailure(
                    "history of an unknown account did not return 404"
                )
            for token in (
                tokens["ANNA_OLD_SESSION"],
                tokens["ANNA_SECOND_SESSION"],
            ):
                still_denied = await identity_response(client, token)
                if still_denied.status_code != 401:
                    raise ContractFailure(
                        "revoked old session came back after reactivation"
                    )

            bernd_detail = await client.get(
                f"/api/v1/admin/members/{BERND_ID}",
                cookies=system_cookies,
            )
            if bernd_detail.status_code != 200:
                raise ContractFailure("concurrency account could not be loaded")
            bernd_revision = int(bernd_detail.json()["revision"])

            async def conflicting_status(
                target: str,
                command_id: str,
            ) -> httpx.Response:
                return await client.patch(
                    f"/api/v1/admin/members/{BERND_ID}/status",
                    cookies=system_cookies,
                    headers={
                        "Idempotency-Key": command_id,
                        "X-Request-ID": command_id,
                    },
                    json={
                        "status": target,
                        "expectedRevision": bernd_revision,
                    },
                )

            conflicts = await asyncio.gather(
                conflicting_status(
                    "suspended",
                    "pilot011:concurrency:suspend",
                ),
                conflicting_status(
                    "archived",
                    "pilot011:concurrency:archive",
                ),
            )
            if sorted(response.status_code for response in conflicts) != [200, 409]:
                raise ContractFailure(
                    "conflicting status changes did not win exactly once"
                )
            winning_response = next(
                response for response in conflicts if response.status_code == 200
            )
            winning_payload = winning_response.json()
            if winning_payload.get("revision") != bernd_revision + 1:
                raise ContractFailure(
                    "concurrency winner did not increase the revision exactly"
                )
            if winning_payload.get("status") == "suspended":
                restored = await client.patch(
                    f"/api/v1/admin/members/{BERND_ID}/status",
                    cookies=system_cookies,
                    headers={
                        "Idempotency-Key": "pilot011:concurrency:restore",
                        "X-Request-ID": "pilot011:concurrency:restore",
                    },
                    json={
                        "status": "active",
                        "expectedRevision": winning_payload["revision"],
                    },
                )
                if restored.status_code != 200:
                    raise ContractFailure("concurrency test could not reactivate Bernd")

            async with pool.acquire() as archive_connection:
                archive_before = {
                    "memberships": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM action_membership WHERE user_id = $1",
                            CARLA_ID,
                        )
                    ),
                    "activities": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM acquisition_activity "
                            "WHERE actor_user_id = $1",
                            CARLA_ID,
                        )
                    ),
                    "actorAudit": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM audit_event WHERE actor_user_id = $1",
                            CARLA_ID,
                        )
                    ),
                    "invoices": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM invoice"
                        )
                    ),
                    "documents": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM generated_document"
                        )
                    ),
                }
            carla_detail = await client.get(
                f"/api/v1/admin/members/{CARLA_ID}",
                cookies=system_cookies,
            )
            carla_revision = int(carla_detail.json()["revision"])
            archived = await client.patch(
                f"/api/v1/admin/members/{CARLA_ID}/status",
                cookies=system_cookies,
                headers={
                    "Idempotency-Key": "pilot011:carla:archive",
                    "X-Request-ID": "pilot011:carla:archive",
                },
                json={
                    "status": "archived",
                    "expectedRevision": carla_revision,
                },
            )
            if (
                archived.status_code != 200
                or archived.json().get("status") != "archived"
            ):
                raise ContractFailure("archiving was not persisted")
            async with pool.acquire() as archive_connection:
                archive_after = {
                    "memberships": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM action_membership WHERE user_id = $1",
                            CARLA_ID,
                        )
                    ),
                    "activities": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM acquisition_activity "
                            "WHERE actor_user_id = $1",
                            CARLA_ID,
                        )
                    ),
                    "actorAudit": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM audit_event WHERE actor_user_id = $1",
                            CARLA_ID,
                        )
                    ),
                    "invoices": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM invoice"
                        )
                    ),
                    "documents": int(
                        await archive_connection.fetchval(
                            "SELECT count(*) FROM generated_document"
                        )
                    ),
                }
            if archive_after != archive_before:
                raise ContractFailure("archiving changed historical domain assignments")

        async with pool.acquire() as status_connection:
            system_revision = int(
                await status_connection.fetchval(
                    "SELECT revision FROM user_account WHERE id = $1",
                    SYSTEM_ID,
                )
            )
        try:
            await repository.transition_account_status(
                SYSTEM_ID,
                AccountStatus.ARCHIVED,
                # The repository re-checks the actor under the lock; only a
                # current system admin may archive (the API forbids self).
                actor_user_id=SYSTEM_ID,
                expected_revision=system_revision,
                idempotency_key="pilot011:last-system-admin:archive",
                request_hash=hashlib.sha256(
                    b"pilot011:last-system-admin:archive"
                ).hexdigest(),
                request_id="pilot011:last-system-admin:archive",
            )
        except Conflict as error:
            if error.code != "last_system_admin_archival_forbidden":
                raise ContractFailure(
                    f"last system admin returned the wrong conflict: {error.code}"
                ) from error
        else:
            raise ContractFailure("last active system admin was archived")

        connection = await asyncpg.connect(database_url, timeout=10)
        try:
            tokens["ANNA_SESSION"] = await create_session(
                connection,
                ANNA_ID,
                now=datetime.now(timezone.utc),
            )
            current_anna_email = await connection.fetchval(
                "SELECT email FROM user_account WHERE id = $1",
                ANNA_ID,
            )
            audit_rows = await connection.fetch(
                """
                SELECT event_type, payload::text AS payload
                FROM audit_event
                WHERE request_id LIKE 'poc040:%'
                  AND request_id <> 'poc040:forbidden:global-role'
                ORDER BY occurred_at, event_type
                """
            )
            pilot_status_audit_rows = await connection.fetch(
                """
                SELECT entity_id, payload::text AS payload
                FROM audit_event
                WHERE request_id LIKE 'pilot011:%'
                  AND event_type = 'identity.account.status_changed'
                ORDER BY occurred_at, entity_id
                """
            )
            pilot_status_receipts = int(
                await connection.fetchval(
                    """
                    SELECT count(*)
                    FROM command_receipt
                    WHERE command_type = 'identity.account.status.change'
                      AND idempotency_key LIKE 'pilot011:%'
                      AND result IS NOT NULL
                    """
                )
            )
        finally:
            await connection.close()
        if current_anna_email != original_anna_email:
            raise ContractFailure("login email was changed")
        event_types = [str(row["event_type"]) for row in audit_rows]
        if sorted(event_types) != sorted(
            [
                "identity.global_role.granted",
                "identity.global_role.revoked",
                "identity.action_membership.granted",
                "identity.action_membership.revoked",
            ]
        ):
            raise ContractFailure(f"AuditEvents are incomplete: {event_types}")
        if any("email" in str(row["payload"]).casefold() for row in audit_rows):
            raise ContractFailure("AuditEvent unexpectedly contains an email")
        expected_status_events = (
            5 if winning_payload.get("status") == "suspended" else 4
        )
        if (
            len(pilot_status_audit_rows) != expected_status_events
            or pilot_status_receipts != expected_status_events
        ):
            raise ContractFailure(
                "status changes do not each have one audit and one idempotency record"
            )
        for row in pilot_status_audit_rows:
            payload = str(row["payload"])
            if (
                "idempotencyKey" not in payload
                or "previousRevision" not in payload
                or "revision" not in payload
                or "email" in payload.casefold()
            ):
                raise ContractFailure("status audit is incomplete or contains PII")

        output = arguments.session_output.resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            "\n".join(
                f"{name}={value}"
                for name, value in tokens.items()
                if name
                in {
                    "SYSTEM_SESSION",
                    "KLARA_SESSION",
                    "ANNA_SESSION",
                    # Ended by the suspension above: the browser proof of
                    # the sign-in notice (z-account-status.spec.mjs).
                    "ANNA_OLD_SESSION",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        output.chmod(0o600)
    finally:
        await pool.close()

    print(
        "identity-contract: roles, status revision, idempotency, concurrency, "
        "archive integrity and immediate session revocation proven against real services"
    )


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--session-output", type=Path, required=True)
    return result


def main() -> int:
    try:
        asyncio.run(run(parser().parse_args()))
    except (
        ContractFailure,
        OSError,
        ValueError,
        asyncpg.PostgresError,
        httpx.HTTPError,
    ) as error:
        print(f"identity-contract: ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
