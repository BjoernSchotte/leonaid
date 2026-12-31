#!/usr/bin/env python3
"""Real privacy, suppression, export and retention contract."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import asyncpg
import httpx

from pydantic import SecretStr
from zoneinfo import ZoneInfo

from leonaid.adapters.postgres.pool import create_pool
from leonaid.adapters.postgres.sponsor_search import AsyncpgSponsorSearchIndex
from leonaid.adapters.twenty.gateway import TwentyCrmGateway, TwentyGatewaySettings
from leonaid.application.sponsor_search import SponsorSearchSync
from leonaid.domain.sessions import (
    SESSION_COOKIE_NAME,
    SESSION_LIFETIME,
    session_token_digest,
)

SIMONE_ID = UUID("10000000-0000-4000-8000-000000000001")
KLARA_ID = UUID("10000000-0000-4000-8000-000000000002")
BERND_ID = UUID("10000000-0000-4000-8000-000000000005")
ANNA_ID = UUID("10000000-0000-4000-8000-000000000004")
FINN_ID = UUID("10000000-0000-4000-8000-000000000007")
# The club's data protection officer: synthetic, created by this contract.
DORA_ID = UUID("10000000-0000-4000-8000-000000000099")
DORA_EMAIL = "dora.datenschutz@leonaid.invalid"
ACTION_ID = UUID("20000000-0000-4000-8000-000000000001")
COMPANY_ID = UUID("40000000-0000-4000-8000-000000000001")
FOREIGN_COMPANY_ID = UUID("40000000-0000-4000-8000-000000000002")
FEED_EVENT_ID = UUID("a5000000-0000-4000-8000-000000000001")
CONSENT_ID = UUID("d0000000-0000-4000-8000-000000000001")
INVOICE_ID = UUID("90000000-0000-4000-8000-000000000002")
LEGAL_CONFIGURATION_ID = UUID("94000000-0000-4000-8000-000000000044")
EMAIL = "mara.muster@musterwerk.leonaid.invalid"
INBOX_CASE_ID = UUID("e0000000-0000-4000-8000-000000000001")
FOREIGN_INBOX_CASE_ID = UUID("e0000000-0000-4000-8000-000000000002")
PHONE_INBOX_CASE_ID = UUID("e0000000-0000-4000-8000-000000000003")
PHONE_PERSON_ID = UUID("e0000000-0000-4000-8000-0000000000aa")
PHONE_NUMBER = "+498210000003"
PHOTO_ORDER_ID = UUID("80000000-0000-4000-8000-000000000005")
INVOICE_ONLY_EMAIL = "buchhaltung.nur-rechnung@leonaid.invalid"
INBOX_MESSAGE = "Bitte ruft mich wegen der Abholung zurück."
SESSION_NAMESPACE = UUID("d7b23eb1-c615-4665-99e1-c35029b9c460")
FOREIGN_CANARIES = (
    "40000000-0000-4000-8000-000000000002",
    "50000000-0000-4000-8000-000000000003",
    "80000000-0000-4000-8000-000000000006",
    "90000000-0000-4000-8000-000000000003",
)


class ContractFailure(RuntimeError):
    pass


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ContractFailure(f"Missing environment variable: {name}")
    return value


def token_for(label: str, user_id: UUID) -> str:
    return f"poc111-{label}-{user_id}-real-session-token-value"


def headers(token: str) -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE_NAME}={token}"}


def error_code(response: httpx.Response) -> str:
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("error"), dict):
        raise ContractFailure("Error response has no stable contract")
    return str(payload["error"].get("code"))


async def seed_sessions(connection: asyncpg.Connection[Any]) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    sessions = (
        ("simone", SIMONE_ID, now),
        ("simone-stale", SIMONE_ID, now - timedelta(hours=1)),
        ("klara", KLARA_ID, now),
        ("anna", ANNA_ID, now),
        ("finn", FINN_ID, now),
        ("dora", DORA_ID, now),
    )
    await connection.execute(
        "DELETE FROM user_session WHERE user_id = ANY($1::uuid[])",
        [SIMONE_ID, KLARA_ID, ANNA_ID, FINN_ID, DORA_ID],
    )
    tokens: dict[str, str] = {}
    for label, user_id, fresh_at in sessions:
        token = token_for(label, user_id)
        tokens[label] = token
        await connection.execute(
            """
            INSERT INTO user_session (
                id, user_id, token_digest, expires_at,
                last_seen_at, fresh_login_at, device_hint,
                created_at, updated_at
            )
            VALUES ($1, $2, $3, $4, $5, $6, 'POC-111 Privacy', $6, $5)
            """,
            uuid5(SESSION_NAMESPACE, label),
            user_id,
            session_token_digest(token),
            fresh_at + SESSION_LIFETIME,
            now,
            fresh_at,
        )
    return tokens


async def seed_privacy_officer(connection: asyncpg.Connection[Any]) -> None:
    """An active account without any role yet; the admin grants them by API."""
    await connection.execute(
        """
        INSERT INTO user_account (
            id, email, display_name, status, email_verified_at,
            created_at, updated_at
        )
        VALUES ($1, $2, 'Dora Datenschutz', 'active', now(), now(), now())
        ON CONFLICT (id) DO NOTHING
        """,
        DORA_ID,
        DORA_EMAIL,
    )
    await connection.execute("DELETE FROM user_global_role WHERE user_id = $1", DORA_ID)


async def change_role(
    api: httpx.AsyncClient,
    path: str,
    *,
    enabled: bool,
    command_id: str,
) -> dict[str, Any]:
    """One role change by the system admin, against the member's revision."""
    simone = headers(token_for("simone", SIMONE_ID))
    detail = await api.get(f"/api/v1/admin/members/{DORA_ID}", headers=simone)
    detail.raise_for_status()
    changed = await api.patch(
        f"/api/v1/admin/members/{DORA_ID}/{path}",
        headers={**simone, "Idempotency-Key": command_id},
        json={"enabled": enabled, "expectedRevision": detail.json()["revision"]},
    )
    if changed.status_code != 200:
        raise ContractFailure(f"Role change {path} failed: {changed.text}")
    return dict(changed.json())


async def dora_roles(api: httpx.AsyncClient) -> tuple[set[str], set[str]]:
    detail = await api.get(
        f"/api/v1/admin/members/{DORA_ID}",
        headers=headers(token_for("simone", SIMONE_ID)),
    )
    detail.raise_for_status()
    payload = detail.json()
    return set(payload["globalRoles"]), {
        f"{item['actionId']}:{item['role']}" for item in payload["actionMemberships"]
    }


async def grant_several_roles(api: httpx.AsyncClient) -> None:
    """One account, four roles: two club-wide, two in the same action.

    The product owner wants that explicitly. Each role is granted and
    revoked on its own; revoking one leaves the other three.
    """
    for path in (
        "global-roles/privacy_officer",
        "global-roles/finance_manager",
        f"actions/{ACTION_ID}/roles/charity_admin",
        f"actions/{ACTION_ID}/roles/acquirer",
    ):
        result = await change_role(
            api, path, enabled=True, command_id=f"privacy-officer:grant:{path}"
        )
        if result.get("enabled") is not True:
            raise ContractFailure(f"Role {path} was not granted")
    expected = (
        {"privacy_officer", "finance_manager"},
        {f"{ACTION_ID}:charity_admin", f"{ACTION_ID}:acquirer"},
    )
    if await dora_roles(api) != expected:
        raise ContractFailure("The account does not hold all four roles at once")
    revoked = await change_role(
        api,
        "global-roles/finance_manager",
        enabled=False,
        command_id="privacy-officer:revoke:finance_manager",
    )
    if revoked.get("roleLabel") != "Finanzen" or revoked.get("enabled") is not False:
        raise ContractFailure("Revoking finance_manager returned the wrong change")
    if await dora_roles(api) != ({"privacy_officer"}, expected[1]):
        raise ContractFailure("Revoking one role touched the others")
    await change_role(
        api,
        "global-roles/finance_manager",
        enabled=True,
        command_id="privacy-officer:regrant:finance_manager",
    )
    if await dora_roles(api) != expected:
        raise ContractFailure("The finance role did not come back beside the others")

    me = await api.get(
        "/api/v1/identity/me", headers=headers(token_for("dora", DORA_ID))
    )
    me.raise_for_status()
    identity = me.json()
    if sorted(identity["globalRoles"]) != ["finance_manager", "privacy_officer"]:
        raise ContractFailure("The session does not carry both global roles")
    if "Datenschutz" not in identity["roleLabels"]:
        raise ContractFailure("The session does not name the privacy role")
    web = {item["key"] for item in identity["navigation"] if item["surface"] == "web"}
    if "privacy" not in web or web & {"system", "legal"}:
        raise ContractFailure(f"Privacy officer navigation is wrong: {sorted(web)}")


async def immutable_hashes(connection: asyncpg.Connection[Any]) -> dict[str, str]:
    row = await connection.fetchrow(
        """
        SELECT
            md5(to_jsonb(invoice)::text) AS invoice_hash,
            md5(to_jsonb(document)::text) AS document_hash
        FROM invoice
        JOIN generated_document AS document
          ON document.invoice_id = invoice.id
        WHERE invoice.id = $1
        """,
        INVOICE_ID,
    )
    if row is None:
        raise ContractFailure("Golden invoice has no generated document")
    return {
        "invoiceHash": str(row["invoice_hash"]),
        "documentHash": str(row["document_hash"]),
    }


async def seed_inbox_cases(connection: asyncpg.Connection[Any]) -> None:
    """One public inquiry of the subject (mixed-case address) and a foreign one."""
    for case_id, email in (
        (INBOX_CASE_ID, EMAIL.replace("mara", "Mara", 1)),
        (FOREIGN_INBOX_CASE_ID, "jona.fremd@leonaid.invalid"),
    ):
        await connection.execute(
            """
            INSERT INTO inbox_case (
                id, public_reference, action_id, subject, message, given_name,
                family_name, email, phone, contact_create_id, consent_text_version
            )
            VALUES ($1, gen_random_uuid(), $2, 'Rückruf', $3, 'Mara', 'Muster',
                    $4, '+49 170 1234567', gen_random_uuid(),
                    'inbox-privacy-2026-11')
            """,
            case_id,
            ACTION_ID,
            INBOX_MESSAGE,
            email,
        )
    # An inquiry by phone, linked to the CRM person of the subject.
    await connection.execute(
        """
        INSERT INTO inbox_case (
            id, public_reference, action_id, subject, message, given_name,
            family_name, phone, contact_create_id, consent_text_version,
            contact_status, twenty_person_id, contact_linked_at,
            consent_recorded_at
        )
        VALUES ($1, gen_random_uuid(), $2, 'Anruf', $3, 'Mara', 'Muster', $4,
                gen_random_uuid(), 'inbox-privacy-2026-11', 'linked', $5, now(),
                now())
        """,
        PHONE_INBOX_CASE_ID,
        ACTION_ID,
        INBOX_MESSAGE,
        PHONE_NUMBER,
        PHONE_PERSON_ID,
    )


async def seed_consents(connection: asyncpg.Connection[Any]) -> None:
    """What the order form and the inbox write besides the golden record."""

    await connection.execute(
        """
        INSERT INTO consent_record (
            id, action_id, twenty_company_id, normalized_recipient, purpose,
            channel, text_version, source, evidence_kind, legal_basis_status,
            granted_at, legal_configuration_version_id
        )
        SELECT gen_random_uuid(), $1, $2, $3, entry.purpose, 'email',
               COALESCE(entry.text_version, version.consent_text_version),
               'public_order_form', entry.kind, 'confirmed', now(),
               CASE WHEN entry.text_version IS NULL THEN version.id END
        FROM legal_configuration_version AS version
        CROSS JOIN (
            VALUES
                ('public_order_fulfilment', NULL, 'notice_acknowledgement'),
                ('club_newsletter', 'newsletter-1', 'explicit_consent'),
                ('inbox_case_handling', 'inbox-1', 'explicit_consent')
        ) AS entry (purpose, text_version, kind)
        WHERE version.id = $4
        """,
        ACTION_ID,
        COMPANY_ID,
        EMAIL,
        LEGAL_CONFIGURATION_ID,
    )
    # The CRM person behind the address, and the consent of the phone inquiry.
    await connection.execute(
        """
        INSERT INTO consent_record (
            id, action_id, twenty_person_id, normalized_recipient, purpose,
            channel, text_version, source, evidence_kind, legal_basis_status,
            granted_at
        )
        VALUES
            (gen_random_uuid(), $1, $2, $3, 'acquisition', 'email', 'v0',
             'import', 'notice_acknowledgement', 'legal_review_pending', now()),
            (gen_random_uuid(), $1, $2, $4, 'inbox_case_handling', 'phone',
             'inbox-1', 'public_inbox_form', 'explicit_consent', 'confirmed', now())
        """,
        ACTION_ID,
        PHONE_PERSON_ID,
        EMAIL,
        PHONE_NUMBER,
    )
    # The buyer allowed photos; the invoice goes to another address.
    await connection.execute(
        """
        UPDATE commitment
        SET photo_consent_at = now(), photo_consent_text_version = 'photos-1',
            invoice_recipient_snapshot =
                invoice_recipient_snapshot || jsonb_build_object('email', $2::text)
        WHERE id = $1
        """,
        PHOTO_ORDER_ID,
        INVOICE_ONLY_EMAIL,
    )


async def sponsor_search_hits(token: str, query: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(
        base_url=require_env("API_BASE_URL").rstrip("/"),
        timeout=60,
    ) as api:
        response = await api.get(
            "/api/v1/search", headers=headers(token), params={"q": query}
        )
        response.raise_for_status()
        return [
            item for item in response.json()["results"] if item["type"] == "sponsor"
        ]


async def sponsor_full_pass() -> Any:
    """One full pass of the sponsor search sync against the real Twenty."""

    pool = await create_pool(require_env("CORE_DATABASE_URL"), maximum_size=2)
    gateway = TwentyCrmGateway(
        TwentyGatewaySettings(
            base_url=require_env("TWENTY_BASE_URL").rstrip("/"),
            api_key=SecretStr(require_env("TWENTY_INTEGRATION_API_KEY")),
        )
    )
    try:
        return await SponsorSearchSync(
            AsyncpgSponsorSearchIndex(pool),
            gateway,
            zone=ZoneInfo("Europe/Berlin"),
        ).run_once(force_full=True)
    finally:
        await gateway.close()
        await pool.close()


async def prepare(
    connection: asyncpg.Connection[Any],
    baseline_path: Path,
) -> None:
    await seed_privacy_officer(connection)
    tokens = await seed_sessions(connection)
    await seed_inbox_cases(connection)
    await seed_consents(connection)
    # Before the erasure the search finds the subject's company by its name.
    if not await sponsor_search_hits(tokens["klara"], "Musterwerk"):
        raise ContractFailure("The search does not find the subject's sponsor")
    # The hard case for the erasure: the party has an assignment and no
    # index entry at that moment (first full pass not done, worker without a
    # CRM key, Twenty down). The erasure must still leave its marker.
    await connection.execute(
        "DELETE FROM sponsor_search_entry WHERE twenty_id = $1", COMPANY_ID
    )
    baseline_path.write_text(
        json.dumps(await immutable_hashes(connection), indent=2) + "\n",
        encoding="utf-8",
    )
    baseline_path.chmod(0o600)
    evidence = await connection.fetchrow(
        "SELECT * FROM consent_record WHERE id = $1",
        CONSENT_ID,
    )
    if (
        evidence is None
        or evidence["commitment_id"] != UUID("80000000-0000-4000-8000-000000000005")
        or str(evidence["normalized_recipient"]) != EMAIL
        or str(evidence["evidence_kind"]) != "notice_acknowledgement"
        or str(evidence["legal_basis_status"]) != "legal_review_pending"
        or evidence["revoked_at"] is not None
    ):
        raise ContractFailure("Golden consent evidence is not deterministic")
    if await connection.fetchval(
        "SELECT count(*) FROM suppression_entry WHERE normalized_recipient = $1",
        EMAIL,
    ):
        raise ContractFailure("The subject is suppressed before the revocation")

    async with httpx.AsyncClient(
        base_url=require_env("API_BASE_URL").rstrip("/"),
        timeout=60,
    ) as api:
        await connection.execute(
            """
            UPDATE legal_configuration_state
            SET active_version_id = NULL
            """
        )
        missing_configuration = await api.post(
            "/api/v1/admin/privacy/lookup",
            headers=headers(tokens["simone"]),
            json={"email": EMAIL},
        )
        if (
            missing_configuration.status_code != 409
            or error_code(missing_configuration)
            != "privacy_legal_configuration_missing"
        ):
            raise ContractFailure("Privacy request ran without active retention rules")
        await connection.execute(
            """
            UPDATE legal_configuration_state
            SET active_version_id = $1
            """,
            LEGAL_CONFIGURATION_ID,
        )

        lookup = await api.post(
            "/api/v1/admin/privacy/lookup",
            headers=headers(tokens["simone"]),
            json={"email": EMAIL},
        )
        lookup.raise_for_status()
        payload = lookup.json()
        bases = {
            item["purpose"]: (item["legalBasis"], item["legalConfigurationVersion"])
            for item in payload["consents"]
            if item["legalBasisStatus"] == "confirmed"
        }
        legal_basis = await connection.fetchval(
            "SELECT public_order_legal_basis FROM legal_configuration_version "
            "WHERE id = $1",
            LEGAL_CONFIGURATION_ID,
        )
        if bases != {
            "public_order_fulfilment": (legal_basis, 1),
            "club_newsletter": (None, None),
            "inbox_case_handling": (None, None),
        }:
            raise ContractFailure(f"Legal basis per record is wrong: {bases}")
        if (
            payload.get("found") is not True
            or payload.get("subjectEmail") != EMAIL
            or payload.get("crmDeletionStatus") != "pending_manual_review"
            or not payload.get("openLegalDecisions")
            or payload.get("retention")
            != {
                "legalConfigurationVersionId": str(LEGAL_CONFIGURATION_ID),
                "legalConfigurationVersion": 1,
                "invoiceDays": 3650,
                "commitmentDays": 3650,
                "contactDays": 730,
                "consentEvidenceDays": 3650,
                "auditDays": 3650,
            }
        ):
            raise ContractFailure(
                "Privacy lookup hides retention periods or PoC limits"
            )
        inbox_references = [
            item
            for item in payload.get("references", [])
            if item.get("referenceType") == "inbox_case"
        ]
        if {item.get("id") for item in inbox_references} != {
            str(INBOX_CASE_ID),
            str(PHONE_INBOX_CASE_ID),
        }:
            raise ContractFailure("Privacy lookup misses or mixes inbox cases")
        # A consent without a record of its own yet is named at the case.
        labels = {item["id"]: item["label"] for item in inbox_references}
        if (
            "Einwilligung vom" not in labels[str(INBOX_CASE_ID)]
            or labels[str(PHONE_INBOX_CASE_ID)] != "Anruf"
        ):
            raise ContractFailure(f"Inquiry consents are not reported: {labels}")
        if "phone" not in {item["channel"] for item in payload["consents"]}:
            raise ContractFailure("The consent of the phone inquiry is missing")
        if photo_consents(payload) != {str(PHOTO_ORDER_ID): False}:
            raise ContractFailure("The buyer's photo consent is missing")
        accounting = await api.post(
            "/api/v1/admin/privacy/lookup",
            headers=headers(tokens["simone"]),
            json={"email": INVOICE_ONLY_EMAIL},
        )
        accounting.raise_for_status()
        if accounting.json()["found"] is not True or photo_consents(accounting.json()):
            raise ContractFailure("Photo consent shown for the invoice recipient")

        export = await api.post(
            "/api/v1/admin/privacy/exports",
            headers=headers(tokens["simone"]),
            json={"email": EMAIL},
        )
        export.raise_for_status()
        serialized = export.text
        if export.json().get("subjectEmail") != EMAIL:
            raise ContractFailure("Data export is not the subject's JSON report")
        if (
            "attachment" not in export.headers.get("content-disposition", "")
            or any(canary in serialized for canary in FOREIGN_CANARIES)
            or str(INVOICE_ID) not in serialized
            or str(LEGAL_CONFIGURATION_ID) not in serialized
            or str(INBOX_CASE_ID) not in serialized
            or str(FOREIGN_INBOX_CASE_ID) in serialized
        ):
            raise ContractFailure("Data export contains foreign or incomplete data")

        # Charity admin, finance reader and acquirer: no privacy access.
        for label in ("klara", "finn", "anna"):
            forbidden = await api.post(
                "/api/v1/admin/privacy/lookup",
                headers=headers(tokens[label]),
                json={"email": EMAIL},
            )
            if (
                forbidden.status_code != 403
                or error_code(forbidden) != "privacy_access_required"
            ):
                raise ContractFailure(f"{label} could read global privacy data")

        await grant_several_roles(api)
        officer_lookup = await api.post(
            "/api/v1/admin/privacy/lookup",
            headers=headers(tokens["dora"]),
            json={"email": EMAIL},
        )
        officer_lookup.raise_for_status()
        if officer_lookup.json().get("subjectEmail") != EMAIL:
            raise ContractFailure("Privacy officer lookup did not find the subject")
        officer_export = await api.post(
            "/api/v1/admin/privacy/exports",
            headers=headers(tokens["dora"]),
            json={"email": EMAIL},
        )
        officer_export.raise_for_status()
        # The privacy role opens no system administration.
        officer_system = await api.get(
            "/api/v1/admin/operations", headers=headers(tokens["dora"])
        )
        if (
            officer_system.status_code != 403
            or error_code(officer_system) != "system_admin_required"
        ):
            raise ContractFailure("Privacy officer opened the system administration")

        stale = await api.post(
            "/api/v1/admin/privacy/exports",
            headers=headers(tokens["simone-stale"]),
            json={"email": EMAIL},
        )
        if stale.status_code != 401 or error_code(stale) != "fresh_login_required":
            raise ContractFailure("Data export did not require a fresh login")


def photo_consents(report: dict[str, Any]) -> dict[str, bool]:
    """Orders with a photo consent, and whether it is withdrawn."""
    return {
        item["commitmentId"]: item["photoConsentRevokedAt"] is not None
        for item in report["orderDeliveries"]
        if item["photoConsentAt"] is not None
    }


def active_purposes(report: dict[str, Any]) -> set[str]:
    return {item["purpose"] for item in report["consents"] if item["revokedAt"] is None}


async def act(connection: asyncpg.Connection[Any]) -> None:
    """The privacy officer's UI steps through the API: revoke, then erase.

    The erasure needs the address typed again exactly; the server enforces
    it. The client-side disabled button is proven in system-admin.test.tsx.
    The system admin keeps the lookup in between.
    """
    simone = headers(token_for("simone", SIMONE_ID))
    dora = headers(token_for("dora", DORA_ID))
    async with httpx.AsyncClient(
        base_url=require_env("API_BASE_URL").rstrip("/"),
        timeout=60,
    ) as api:
        # The consent to one inquiry and the one to photos end alone.
        inquiry_consent = await connection.fetchval(
            "SELECT id FROM consent_record WHERE normalized_recipient = $1 "
            "AND purpose = 'inbox_case_handling'",
            EMAIL,
        )
        for path in (
            f"consents/{inquiry_consent}/revoke",
            f"orders/{PHOTO_ORDER_ID}/photo-consent/revoke",
        ):
            alone = await api.post(
                f"/api/v1/admin/privacy/{path}",
                headers=dora,
                json={"reason": "Kontaktwunsch der betroffenen Person"},
            )
            alone.raise_for_status()
        refused = await api.post(
            f"/api/v1/admin/privacy/orders/{PHOTO_ORDER_ID}/photo-consent/revoke",
            headers=headers(token_for("anna", ANNA_ID)),
            json={"reason": "Kontaktwunsch der betroffenen Person"},
        )
        if refused.status_code != 403:
            raise ContractFailure("An acquirer withdrew a photo consent")
        between = await api.post(
            "/api/v1/admin/privacy/lookup", headers=simone, json={"email": EMAIL}
        )
        between.raise_for_status()
        if between.json()["suppressions"] or active_purposes(between.json()) != {
            "public_order_fulfilment",
            "acquisition",
            "club_newsletter",
            "inbox_case_handling",
        }:
            raise ContractFailure("Withdrawing one consent blocked other contact")
        if photo_consents(between.json()) != {str(PHOTO_ORDER_ID): True}:
            raise ContractFailure("The photo consent is not withdrawn")

        revoked = await api.post(
            f"/api/v1/admin/privacy/consents/{CONSENT_ID}/revoke",
            headers=dora,
            json={"reason": "Kontaktwunsch der betroffenen Person"},
        )
        revoked.raise_for_status()
        if revoked.json().get("revokedAt") is None:
            raise ContractFailure("Consent revocation returned no revocation time")
        lookup = await api.post(
            "/api/v1/admin/privacy/lookup",
            headers=simone,
            json={"email": EMAIL},
        )
        lookup.raise_for_status()
        if {
            (item.get("channel"), item.get("purpose"))
            for item in lookup.json().get("suppressions", [])
        } != {("email", "acquisition"), ("email", "marketing")}:
            raise ContractFailure(
                "Revocation did not suppress acquisition and marketing"
            )
        if "club_newsletter" in active_purposes(lookup.json()):
            raise ContractFailure("A blocked contact still gets the newsletter")

        # A fixture may ship erasure cases; the refusal must add none.
        cases_before = await connection.fetchval(
            "SELECT count(*) FROM privacy_erasure_case"
        )
        mismatch = await api.post(
            "/api/v1/admin/privacy/erasures",
            headers=dora,
            json={"email": EMAIL, "confirmation": EMAIL[:-1]},
        )
        if (
            mismatch.status_code != 409
            or error_code(mismatch) != "privacy_erasure_confirmation_mismatch"
        ):
            raise ContractFailure("Erasure ran without the exact confirmation")
        untouched = await connection.fetchrow(
            """
            SELECT
                (SELECT count(*) FROM privacy_erasure_case) AS cases,
                (SELECT customer_snapshot::text FROM commitment
                  WHERE id = '80000000-0000-4000-8000-000000000005') AS snapshot,
                (SELECT erased_at FROM inbox_case WHERE id = $1) AS erased_at
            """,
            INBOX_CASE_ID,
        )
        if (
            untouched is None
            or untouched["cases"] != cases_before
            or EMAIL not in str(untouched["snapshot"])
            or untouched["erased_at"] is not None
        ):
            raise ContractFailure("The refused erasure changed data")
        await connection.execute(
            """
            INSERT INTO activity_event (
                id, action_id, event_type, twenty_company_id, payload
            )
            SELECT $1, action_id, 'public_order_received', twenty_company_id,
                jsonb_build_object(
                    'commitmentId', id, 'buyerDisplayName', 'Musterwerk GmbH'
                )
            FROM commitment
            WHERE id = '80000000-0000-4000-8000-000000000005'
            """,
            FEED_EVENT_ID,
        )
        erased = await api.post(
            "/api/v1/admin/privacy/erasures",
            headers=dora,
            json={"email": EMAIL, "confirmation": EMAIL},
        )
        erased.raise_for_status()
        result = erased.json()
        if (
            result.get("status") != "completed_with_retention"
            or str(INVOICE_ID) not in result.get("retainedInvoiceIds", [])
            or result.get("anonymizedCommitments", 0) < 1
        ):
            raise ContractFailure("Erasure did not retain the invoice or anonymize")


async def assert_result(
    connection: asyncpg.Connection[Any],
    baseline_path: Path,
) -> None:
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    if await immutable_hashes(connection) != baseline:
        raise ContractFailure("Invoice or invoice PDF changed during erasure")

    evidence = await connection.fetchrow(
        "SELECT revoked_at FROM consent_record WHERE id = $1",
        CONSENT_ID,
    )
    suppressions = await connection.fetch(
        """
        SELECT purpose
        FROM suppression_entry
        WHERE normalized_recipient = $1
          AND channel = 'email'
        ORDER BY purpose
        """,
        EMAIL,
    )
    if evidence is None or evidence["revoked_at"] is None:
        raise ContractFailure("Consent evidence was not revoked")
    if {str(row["purpose"]) for row in suppressions} != {
        "acquisition",
        "marketing",
    }:
        raise ContractFailure("Acquisition and marketing suppressions are missing")

    commitment = await connection.fetchrow(
        """
        SELECT customer_snapshot, invoice_recipient_snapshot,
               delivery_recipient_snapshot, message_snapshot
        FROM commitment
        WHERE id = '80000000-0000-4000-8000-000000000005'
        """
    )
    if commitment is None:
        raise ContractFailure("Operational golden order is missing")
    serialized = json.dumps(dict(commitment), default=str, ensure_ascii=False)
    if (
        EMAIL in serialized
        or "Musterwerk GmbH" in serialized
        or "Werkstraße" in serialized
        or commitment["message_snapshot"] is not None
    ):
        raise ContractFailure("Operational order data was not anonymized")
    if (
        await connection.fetchval(
            "SELECT payload ->> 'buyerDisplayName' FROM activity_event WHERE id = $1",
            FEED_EVENT_ID,
        )
        != "Anonymisiert"
    ):
        raise ContractFailure("The activity feed still names the erased buyer")

    erasure = await connection.fetchrow(
        """
        SELECT *
        FROM privacy_erasure_case
        ORDER BY completed_at DESC
        LIMIT 1
        """
    )
    if (
        erasure is None
        or str(erasure["status"]) != "completed_with_retention"
        or erasure["subject_hash"] == EMAIL
        or EMAIL in json.dumps(dict(erasure), default=str)
        or erasure["legal_configuration_version_id"] != LEGAL_CONFIGURATION_ID
        or json.loads(erasure["retention_schedule"])
        != {
            "legalConfigurationVersion": 1,
            "invoiceDays": 3650,
            "commitmentDays": 3650,
            "contactDays": 730,
            "consentEvidenceDays": 3650,
            "auditDays": 3650,
        }
        or "3650 Tage" not in erasure["retention_reasons"]
    ):
        raise ContractFailure("Erasure record is incomplete or contains raw PII")
    inbox_cases = {
        row["id"]: row
        for row in await connection.fetch(
            "SELECT * FROM inbox_case WHERE id = ANY($1::uuid[])",
            [INBOX_CASE_ID, FOREIGN_INBOX_CASE_ID],
        )
    }
    erased_case = inbox_cases.get(INBOX_CASE_ID)
    if (
        erased_case is None
        or erased_case["erased_at"] is None
        or erased_case["email"] is not None
        or erased_case["phone"] is not None
        or erased_case["given_name"] != "Anonymisiert"
        or erased_case["message"] == INBOX_MESSAGE
    ):
        raise ContractFailure("Inbox case of the subject was not anonymized")
    phone_case = await connection.fetchrow(
        "SELECT erased_at, phone FROM inbox_case WHERE id = $1", PHONE_INBOX_CASE_ID
    )
    if (
        phone_case is None
        or phone_case["erased_at"] is None
        or phone_case["phone"] is not None
    ):
        raise ContractFailure("The phone inquiry of the subject was not anonymized")
    if await connection.fetchval(
        "SELECT count(*) FROM consent_record "
        "WHERE normalized_recipient = ANY($1::text[]) AND revoked_at IS NULL",
        [EMAIL, PHONE_NUMBER],
    ):
        raise ContractFailure("The erasure left a consent active")
    foreign_case = inbox_cases.get(FOREIGN_INBOX_CASE_ID)
    if (
        foreign_case is None
        or foreign_case["erased_at"] is not None
        or foreign_case["message"] != INBOX_MESSAGE
    ):
        raise ContractFailure("Erasure changed a foreign inbox case")
    # The search index: the erased party has a marker without name and
    # city, although it had no entry when it was erased. A full pass against
    # the real Twenty, which still has the company, does not write the name
    # back; a foreign party stays.
    full_pass = await sponsor_full_pass()
    if full_pass.mode != "full" or not full_pass.complete:
        raise ContractFailure(f"Full pass did not complete: {full_pass!r}")
    index = {
        row["twenty_id"]: row
        for row in await connection.fetch(
            "SELECT * FROM sponsor_search_entry WHERE twenty_id = ANY($1::uuid[])",
            [COMPANY_ID, FOREIGN_COMPANY_ID],
        )
    }
    erased_entry = index.get(COMPANY_ID)
    if (
        erased_entry is None
        or erased_entry["erased_at"] is None
        or erased_entry["display_name"] is not None
        or erased_entry["city"] is not None
    ):
        raise ContractFailure("Search index still names the erased sponsor")
    foreign_entry = index.get(FOREIGN_COMPANY_ID)
    if foreign_entry is None or foreign_entry["display_name"] is None:
        raise ContractFailure("Erasure changed a foreign search entry")
    klara = token_for("klara", KLARA_ID)
    if await sponsor_search_hits(klara, "Musterwerk"):
        raise ContractFailure("The search still finds the erased sponsor")
    if not await sponsor_search_hits(klara, "Sonnenseite"):
        raise ContractFailure("The search lost a foreign sponsor")
    audit_leak = await connection.fetchval(
        "SELECT count(*) FROM audit_event WHERE payload::text ILIKE '%' || $1 || '%'",
        EMAIL,
    )
    if audit_leak:
        raise ContractFailure("Privacy audit contains the raw email address")
    # The irreversible steps name the privacy officer who ran them.
    actors = {
        str(row["event_type"]): row["actor_user_id"]
        for row in await connection.fetch(
            """
            SELECT event_type, actor_user_id
            FROM audit_event
            WHERE event_type IN (
                'privacy_contact_suppressed', 'privacy_subject_anonymized'
            )
            ORDER BY occurred_at
            """
        )
    }
    if actors != {
        "privacy_contact_suppressed": DORA_ID,
        "privacy_subject_anonymized": DORA_ID,
    }:
        raise ContractFailure(f"Privacy audit does not name the officer: {actors}")
    if erasure["requested_by_user_id"] != DORA_ID:
        raise ContractFailure("Erasure case does not name the privacy officer")

    anna = token_for("anna", ANNA_ID)
    async with httpx.AsyncClient(
        base_url=require_env("API_BASE_URL").rstrip("/"),
        timeout=60,
    ) as api:
        board = await api.get(
            f"/api/v1/actions/{ACTION_ID}/acquisition/activity-board",
            headers=headers(anna),
        )
        board.raise_for_status()
        work_item = next(
            (
                item
                for item in board.json().get("workItems", [])
                if item.get("partyId") == str(COMPANY_ID)
            ),
            None,
        )
        if work_item is None or "email" not in work_item.get("suppressedChannels", []):
            raise ContractFailure(
                "Acquirer UI does not receive the contact suppression"
            )
        blocked = await api.post(
            f"/api/v1/actions/{ACTION_ID}/acquisition/activities",
            headers=headers(anna),
            json={
                "partyKind": "company",
                "partyId": str(COMPANY_ID),
                "revision": work_item["revision"],
                "channel": "email",
                "outcome": "reached",
                "note": "Dieser Text darf nie gespeichert werden.",
                "nextAction": None,
                "dueOn": None,
            },
        )
        if blocked.status_code != 409 or error_code(blocked) != "contact_suppressed":
            raise ContractFailure("Direct API call bypassed the contact suppression")

        # A new assignment for the party is a new, deliberate relation: it
        # ends the marker, and the search finds the sponsor again with what
        # the CRM holds now.
        assigned = await api.post(
            f"/api/v1/actions/{ACTION_ID}/acquisition/assignments",
            headers=headers(klara),
            json={
                "partyKind": "company",
                "partyId": str(COMPANY_ID),
                "acquirerUserId": str(BERND_ID),
            },
        )
        if assigned.status_code != 201:
            raise ContractFailure(f"New assignment failed: {assigned.text}")
    relinked = await connection.fetchrow(
        "SELECT * FROM sponsor_search_entry WHERE twenty_id = $1", COMPANY_ID
    )
    if (
        relinked is None
        or relinked["erased_at"] is not None
        or relinked["display_name"] != "Musterwerk GmbH"
    ):
        raise ContractFailure("A new assignment did not end the erasure marker")
    if len(await sponsor_search_hits(klara, "Musterwerk")) != 2:
        raise ContractFailure("The search does not find the newly assigned sponsor")

    # Revoking the privacy role ends the access at once; the other three
    # roles stay.
    async with httpx.AsyncClient(
        base_url=require_env("API_BASE_URL").rstrip("/"),
        timeout=60,
    ) as api:
        await change_role(
            api,
            "global-roles/privacy_officer",
            enabled=False,
            command_id="privacy-officer:revoke:privacy_officer",
        )
        refused = await api.post(
            "/api/v1/admin/privacy/lookup",
            headers=headers(token_for("dora", DORA_ID)),
            json={"email": EMAIL},
        )
        if (
            refused.status_code != 403
            or error_code(refused) != "privacy_access_required"
        ):
            raise ContractFailure("A revoked privacy officer kept the access")
        if await dora_roles(api) != (
            {"finance_manager"},
            {f"{ACTION_ID}:charity_admin", f"{ACTION_ID}:acquirer"},
        ):
            raise ContractFailure("Revoking the privacy role touched the others")


async def run(command: str, baseline_path: Path) -> None:
    connection = await asyncpg.connect(require_env("CORE_DATABASE_URL"), timeout=10)
    try:
        if command == "prepare":
            await prepare(connection, baseline_path)
        elif command == "act":
            await act(connection)
        else:
            await assert_result(connection, baseline_path)
    finally:
        await connection.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("prepare", "act", "assert"))
    parser.add_argument("--baseline", required=True, type=Path)
    arguments = parser.parse_args()
    asyncio.run(run(arguments.command, arguments.baseline))
    print(f"privacy-contract: OK: {arguments.command}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
