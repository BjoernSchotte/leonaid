#!/usr/bin/env python3
"""Real API/PostgreSQL/Twenty contract for the POC-082 activity feed."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Set as AbstractSet, Mapping
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid5

import asyncpg
import httpx

from leonaid.domain.sessions import (
    SESSION_COOKIE_NAME,
    SESSION_LIFETIME,
    session_token_digest,
)
from tools.public_orders.contract import (
    order_body,
    public_context,
    submit,
)

ACTION_ID = UUID("20000000-0000-4000-8000-000000000001")
MUSTERWERK_ID = UUID("40000000-0000-4000-8000-000000000001")
DOPPELKONTAKT_ID = UUID("40000000-0000-4000-8000-000000000003")
FREIE_FIRMA_ID = UUID("40000000-0000-4000-8000-000000000004")
KLARA_ID = UUID("10000000-0000-4000-8000-000000000002")
# Every charity admin of the action: Klara and the multi-role members Mara and Kai.
CHARITY_ADMIN_IDS = frozenset(
    {
        KLARA_ID,
        UUID("10000000-0000-4000-8000-000000000011"),
        UUID("10000000-0000-4000-8000-000000000012"),
    }
)
ANNA_ID = UUID("10000000-0000-4000-8000-000000000004")
BERND_ID = UUID("10000000-0000-4000-8000-000000000005")
CARLA_ID = UUID("10000000-0000-4000-8000-000000000006")
ANNA_MUSTERWERK_ASSIGNMENT = UUID("60000000-0000-4000-8000-000000000001")
ANNA_DOPPELKONTAKT_ASSIGNMENT = UUID("60000000-0000-4000-8000-000000000003")
BERND_DOPPELKONTAKT_ASSIGNMENT = UUID("60000000-0000-4000-8000-000000000004")
SESSION_NAMESPACE = UUID("f49153f8-2f23-4cff-8291-8cb768a71fc8")
COMMAND_NAMESPACE = UUID("5f480ad8-163c-45e7-838a-5d306980e06d")


class ContractFailure(RuntimeError):
    pass


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ContractFailure(f"Missing environment variable: {name}")
    return value


def token_for(user_id: UUID) -> str:
    return f"poc082-{user_id}-server-session-token-value"


async def seed_sessions(connection: asyncpg.Connection[Any]) -> dict[UUID, str]:
    now = datetime.now(timezone.utc)
    users = (KLARA_ID, ANNA_ID, BERND_ID, CARLA_ID)
    await connection.execute(
        "DELETE FROM user_session WHERE user_id = ANY($1::uuid[])",
        list(users),
    )
    tokens: dict[UUID, str] = {}
    for user_id in users:
        token = token_for(user_id)
        tokens[user_id] = token
        await connection.execute(
            """
            INSERT INTO user_session (
                id,
                user_id,
                token_digest,
                expires_at,
                last_seen_at,
                fresh_login_at,
                created_at,
                updated_at
            )
            VALUES ($1, $2, $3, $4, $5, $5, $5, $5)
            """,
            uuid5(SESSION_NAMESPACE, str(user_id)),
            user_id,
            session_token_digest(token),
            now + SESSION_LIFETIME,
            now,
        )
    return tokens


async def authenticated_request(
    api: httpx.AsyncClient,
    method: str,
    path: str,
    token: str,
    request_id: str,
    body: Mapping[str, object] | None = None,
) -> httpx.Response:
    return await api.request(
        method,
        path,
        headers={
            "Cookie": f"{SESSION_COOKIE_NAME}={token}",
            "X-Request-ID": request_id,
        },
        json=body,
    )


def error_code(response: httpx.Response) -> str:
    payload = response.json()
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        raise ContractFailure("Error response has no stable contract")
    return str(error.get("code"))


def feed_items(payload: object) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ContractFailure("Feed response is not an object")
    items = payload.get("items")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ContractFailure("Feed response has no valid entries")
    return items


async def create_order(
    api: httpx.AsyncClient,
    *,
    token: str,
    label: str,
    company_name: str,
    given_name: str,
    family_name: str,
    email: str,
    quantity: int,
    forwarded_for: str,
) -> UUID:
    response = await submit(
        api,
        order_body(
            token=token,
            command=uuid5(COMMAND_NAMESPACE, label),
            company_name=company_name,
            given_name=given_name,
            family_name=family_name,
            email=email,
            quantity=quantity,
        ),
        label=f"poc082-{label}",
        forwarded_for=forwarded_for,
    )
    if response.status_code != 201:
        raise ContractFailure(
            f"Public order {label} failed: {response.status_code} {response.text}"
        )
    payload = response.json()
    if not isinstance(payload, dict):
        raise ContractFailure("Order response is not an object")
    return UUID(str(payload["commitmentId"]))


async def assert_recipients(
    connection: asyncpg.Connection[Any],
    *,
    commitment_id: UUID,
    party_id: UUID,
    expected_recipients: AbstractSet[UUID],
) -> UUID:
    event = await connection.fetchrow(
        """
        SELECT id, action_id, twenty_company_id, twenty_person_id
        FROM activity_event
        WHERE event_type = 'public_order_received'
          AND payload ->> 'commitmentId' = $1
        """,
        str(commitment_id),
    )
    if (
        event is None
        or event["action_id"] != ACTION_ID
        or event["twenty_company_id"] != party_id
        or event["twenty_person_id"] is not None
    ):
        raise ContractFailure("ActivityEvent references the wrong action or CRM party")
    recipients = await connection.fetch(
        """
        SELECT user_id, read_at
        FROM activity_event_recipient
        WHERE activity_event_id = $1
        ORDER BY user_id
        """,
        event["id"],
    )
    if {row["user_id"] for row in recipients} != expected_recipients or any(
        row["read_at"] is not None for row in recipients
    ):
        raise ContractFailure(
            "ActivityEvent recipients are not exactly right for the domain"
        )
    return UUID(str(event["id"]))


def assert_feed_item(
    item: Mapping[str, Any],
    *,
    party_id: UUID,
    assignment_id: UUID | None,
    admin: bool = False,
) -> None:
    href = str(item.get("nextActionHref"))
    expected_href = (
        f"/admin/orders?commitment={item.get('commitmentId')}"
        if admin
        else f"/app/activities?view=contacts&assignment={assignment_id}"
    )
    if (
        item.get("actionId") != str(ACTION_ID)
        or item.get("actionName") != "Krapfentaxi 2026"
        or item.get("eventType") != "public_order_received"
        or item.get("partyKind") != "company"
        or item.get("partyId") != str(party_id)
        or not isinstance(item.get("partyDisplayName"), str)
        or not str(item.get("partyDisplayName")).strip()
        or item.get("isRead") is not False
        or item.get("readAt") is not None
        or item.get("totalBoxes") not in {1, 2, 3}
        or int(item.get("totalPieces", -1)) != int(item["totalBoxes"]) * 24
        or item.get("currency") != "EUR"
        or href != expected_href
        or (admin and item.get("nextActionLabel") != "Bestellung prüfen und zuordnen")
        or (
            not admin
            and item.get("nextActionLabel") != "Kontakt und Bestellung abstimmen"
        )
    ):
        raise ContractFailure("Feed entry explains reference or next action wrongly")


async def get_feed(
    api: httpx.AsyncClient,
    *,
    token: str,
    label: str,
    status: str = "all",
) -> dict[str, Any]:
    response = await authenticated_request(
        api,
        "GET",
        f"/api/v1/activity-feed?status={status}&limit=50&offset=0",
        token,
        f"poc082:{label}",
    )
    response.raise_for_status()
    if response.headers.get("cache-control") != "private, no-store":
        raise ContractFailure("Personal feed is cacheable")
    payload = response.json()
    if not isinstance(payload, dict):
        raise ContractFailure("Feed response is not an object")
    return payload


async def prove_handover_ends_visibility(
    api: httpx.AsyncClient, connection: asyncpg.Connection[Any], token: str
) -> None:
    """A recipient who no longer has the sponsor sees and changes nothing of it."""

    before = await get_feed(api, token=token, label="before-handover")
    entry = next(
        item for item in feed_items(before) if item["partyId"] == str(DOPPELKONTAKT_ID)
    )
    status = await connection.fetchval(
        "SELECT status FROM acquisition_assignment WHERE id = $1",
        ANNA_DOPPELKONTAKT_ASSIGNMENT,
    )
    await connection.execute(
        "UPDATE acquisition_assignment SET status = 'handed_over' WHERE id = $1",
        ANNA_DOPPELKONTAKT_ASSIGNMENT,
    )
    try:
        after = await get_feed(api, token=token, label="after-handover")
        changed = await authenticated_request(
            api,
            "PATCH",
            f"/api/v1/activity-feed/{entry['id']}",
            token,
            "poc082:after-handover-write",
            {"read": True},
        )
    finally:
        await connection.execute(
            "UPDATE acquisition_assignment SET status = $2 WHERE id = $1",
            ANNA_DOPPELKONTAKT_ASSIGNMENT,
            status,
        )
    if (
        any(item["partyId"] == str(DOPPELKONTAKT_ID) for item in feed_items(after))
        or after["total"] != before["total"] - 1
        or after["unreadCount"] != before["unreadCount"] - 1
        or changed.status_code != 404
    ):
        raise ContractFailure("A former acquirer still sees the sponsor's entries")


async def exercise(connection: asyncpg.Connection[Any]) -> None:
    tokens = await seed_sessions(connection)
    async with httpx.AsyncClient(
        base_url=require_env("API_BASE_URL").rstrip("/"),
        timeout=60,
    ) as api:
        form_token, _offering = await public_context(api)
        exclusive_commitment = await create_order(
            api,
            token=form_token,
            label="exclusive",
            company_name="Musterwerk GmbH",
            given_name="Mara",
            family_name="Muster",
            email="mara.muster@musterwerk.leonaid.invalid",
            quantity=1,
            forwarded_for="203.0.113.82",
        )
        shared_commitment = await create_order(
            api,
            token=form_token,
            label="shared",
            company_name="Doppelkontakt AG",
            given_name="Petra",
            family_name="Partner",
            email="petra.partner@doppelkontakt.leonaid.invalid",
            quantity=2,
            forwarded_for="203.0.113.83",
        )
        unassigned_commitment = await create_order(
            api,
            token=form_token,
            label="unassigned",
            company_name="Freie Firma e.K.",
            given_name="Frieda",
            family_name="Frei",
            email="frieda.frei@freie-firma.leonaid.invalid",
            quantity=3,
            forwarded_for="203.0.113.84",
        )

        exclusive_event = await assert_recipients(
            connection,
            commitment_id=exclusive_commitment,
            party_id=MUSTERWERK_ID,
            expected_recipients={ANNA_ID},
        )
        await assert_recipients(
            connection,
            commitment_id=shared_commitment,
            party_id=DOPPELKONTAKT_ID,
            expected_recipients={ANNA_ID, BERND_ID},
        )
        await assert_recipients(
            connection,
            commitment_id=unassigned_commitment,
            party_id=FREIE_FIRMA_ID,
            expected_recipients=CHARITY_ADMIN_IDS,
        )

        anna = await get_feed(api, token=tokens[ANNA_ID], label="anna")
        anna_items = feed_items(anna)
        if (
            anna.get("total") != 2
            or anna.get("unreadCount") != 2
            or len(anna_items) != 2
        ):
            raise ContractFailure("Exclusive and shared feed view for Anna is missing")
        anna_by_party = {item["partyId"]: item for item in anna_items}
        assert_feed_item(
            anna_by_party[str(MUSTERWERK_ID)],
            party_id=MUSTERWERK_ID,
            assignment_id=ANNA_MUSTERWERK_ASSIGNMENT,
        )
        assert_feed_item(
            anna_by_party[str(DOPPELKONTAKT_ID)],
            party_id=DOPPELKONTAKT_ID,
            assignment_id=ANNA_DOPPELKONTAKT_ASSIGNMENT,
        )

        bernd = await get_feed(api, token=tokens[BERND_ID], label="bernd")
        bernd_items = feed_items(bernd)
        if (
            bernd.get("total") != 1
            or bernd.get("unreadCount") != 1
            or len(bernd_items) != 1
        ):
            raise ContractFailure("Shared feed view for Bernd is missing")
        assert_feed_item(
            bernd_items[0],
            party_id=DOPPELKONTAKT_ID,
            assignment_id=BERND_DOPPELKONTAKT_ASSIGNMENT,
        )

        klara = await get_feed(api, token=tokens[KLARA_ID], label="klara")
        klara_items = feed_items(klara)
        if (
            klara.get("total") != 1
            or klara.get("unreadCount") != 1
            or len(klara_items) != 1
        ):
            raise ContractFailure("Unassigned order is missing in the admin feed")
        assert_feed_item(
            klara_items[0],
            party_id=FREIE_FIRMA_ID,
            assignment_id=None,
            admin=True,
        )

        carla = await get_feed(api, token=tokens[CARLA_ID], label="carla")
        if carla.get("total") != 0 or feed_items(carla):
            raise ContractFailure("Unrelated acquirer sees feed entries")

        marked = await authenticated_request(
            api,
            "PATCH",
            f"/api/v1/activity-feed/{exclusive_event}",
            tokens[ANNA_ID],
            "poc082:mark-read",
            {"read": True},
        )
        marked.raise_for_status()
        if marked.json().get("isRead") is not True or not marked.json().get("readAt"):
            raise ContractFailure("Read status was not saved")
        unread = await get_feed(
            api,
            token=tokens[ANNA_ID],
            label="anna-unread",
            status="unread",
        )
        unread_items = feed_items(unread)
        if (
            unread.get("total") != 2
            or unread.get("unreadCount") != 1
            or len(unread_items) != 1
            or unread_items[0].get("partyId") != str(DOPPELKONTAKT_ID)
        ):
            raise ContractFailure("Unread filter or counter is wrong")

        concealed = await authenticated_request(
            api,
            "PATCH",
            f"/api/v1/activity-feed/{exclusive_event}",
            tokens[CARLA_ID],
            "poc082:foreign-write",
            {"read": True},
        )
        if concealed.status_code != 404 or error_code(concealed) != (
            "resource_not_found"
        ):
            raise ContractFailure("Unrelated feed entry is not hidden")

        reset = await authenticated_request(
            api,
            "PATCH",
            f"/api/v1/activity-feed/{exclusive_event}",
            tokens[ANNA_ID],
            "poc082:mark-unread",
            {"read": False},
        )
        reset.raise_for_status()
        if (
            reset.json().get("isRead") is not False
            or reset.json().get("readAt") is not None
        ):
            raise ContractFailure("Unread status was not restored")

        # Mark all as read: only the caller's own visible entries change.
        bernd_before = await get_feed(api, token=tokens[BERND_ID], label="bernd-2")
        read_all = await authenticated_request(
            api,
            "POST",
            "/api/v1/activity-feed/read",
            tokens[ANNA_ID],
            "poc082:read-all",
            None,
        )
        read_all.raise_for_status()
        if read_all.json().get("updated") != 2:
            raise ContractFailure("Mark all as read did not update both entries")
        anna_after = await get_feed(api, token=tokens[ANNA_ID], label="anna-all")
        bernd_after = await get_feed(api, token=tokens[BERND_ID], label="bernd-3")
        if anna_after.get("unreadCount") != 0 or bernd_after.get(
            "unreadCount"
        ) != bernd_before.get("unreadCount"):
            raise ContractFailure("Mark all as read touched other recipients")
        repeat = await authenticated_request(
            api,
            "POST",
            "/api/v1/activity-feed/read",
            tokens[ANNA_ID],
            "poc082:read-all-again",
            None,
        )
        repeat.raise_for_status()
        if repeat.json().get("updated") != 0:
            raise ContractFailure("Mark all as read is not idempotent")
        # The charity admin's work queue: mark-all reads Klara's one entry
        # and leaves the acquirers' feeds alone.
        klara_all = await authenticated_request(
            api,
            "POST",
            "/api/v1/activity-feed/read",
            tokens[KLARA_ID],
            "poc082:klara-read-all",
            None,
        )
        klara_all.raise_for_status()
        klara_after = await get_feed(api, token=tokens[KLARA_ID], label="klara-all")
        anna_still = await get_feed(api, token=tokens[ANNA_ID], label="anna-still")
        if (
            klara_all.json().get("updated") != 1
            or klara_after.get("unreadCount") != 0
            or anna_still.get("unreadCount") != 0
        ):
            raise ContractFailure("Charity admin mark-all is wrong or leaks")
        # Leave Anna's entries unread again, as seeded.
        for item in anna_items:
            restored = await authenticated_request(
                api,
                "PATCH",
                f"/api/v1/activity-feed/{item['id']}",
                tokens[ANNA_ID],
                f"poc082:restore-{item['id']}",
                {"read": False},
            )
            restored.raise_for_status()

        await prove_handover_ends_visibility(api, connection, tokens[ANNA_ID])

        event_count = await connection.fetchval(
            """
            SELECT count(*)
            FROM activity_event
            WHERE event_type = 'public_order_received'
              AND payload ->> 'commitmentId' = ANY($1::text[])
            """,
            [
                str(exclusive_commitment),
                str(shared_commitment),
                str(unassigned_commitment),
            ],
        )
        if int(event_count) != 3:
            raise ContractFailure("Read status deleted ActivityEvents")

    print(
        "activity-feed-contract: OK:",
        "exclusive, shared and unassigned addressing;",
        "read/unread, mark-all and foreign access proven for real",
    )


async def main() -> None:
    connection = await asyncpg.connect(require_env("CORE_DATABASE_URL"), timeout=10)
    try:
        await exercise(connection)
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
