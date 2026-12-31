#!/usr/bin/env python3
"""Verify the visible POC-072 browser journeys against real persisted state."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import httpx

ACTION_ID = UUID("20000000-0000-4000-8000-000000000001")
KLARA_ID = UUID("10000000-0000-4000-8000-000000000002")
# Every charity admin of the action: Klara and the multi-role members Mara and Kai.
CHARITY_ADMIN_IDS = frozenset(
    {
        KLARA_ID,
        UUID("10000000-0000-4000-8000-000000000011"),
        UUID("10000000-0000-4000-8000-000000000012"),
    }
)


class VerificationFailure(RuntimeError):
    pass


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise VerificationFailure(f"Missing environment variable: {name}")
    return value


async def twenty_record(
    client: httpx.AsyncClient,
    collection: str,
    record_id: UUID,
) -> dict[str, Any]:
    response = await client.get(f"/rest/{collection}/{record_id}")
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    record: object = None
    if isinstance(data, dict):
        if len(data) == 1:
            nested = next(iter(data.values()))
            record = nested if isinstance(nested, dict) else data
        else:
            record = data
    if not isinstance(record, dict):
        raise VerificationFailure(f"Twenty {collection} record is missing")
    return record


async def exercise(connection: asyncpg.Connection[Any]) -> None:
    proof_path = Path(require_env("UI_PROOF_PATH"))
    proof = json.loads(proof_path.read_text(encoding="utf-8"))
    validation = proof.get("validation")
    orders = proof.get("orders")
    # The error summary takes the focus; its link leads to the first field.
    if validation != {
        "focusedSummary": True,
        "summaryLinkFocusesField": "givenName",
        "retainedCompanyName": "POC072 Browseratelier GmbH",
    }:
        raise VerificationFailure(
            "Browser did not prove the error summary, input retention and focus"
        )
    if not isinstance(orders, list) or {
        item.get("scenario") for item in orders if isinstance(item, dict)
    } != {"new-company", "person-without-company"}:
        # Reuse of an existing company: tools/public_orders/contract.py.
        raise VerificationFailure("The two public E2E personas are missing")

    expected: dict[str, dict[str, str | int | UUID | frozenset[UUID]]] = {
        "new-company": {
            "name": "POC072 Browseratelier GmbH",
            "quantity": 2,
            "recipients": CHARITY_ADMIN_IDS,
        },
        "person-without-company": {
            "name": "Paula Privat",
            "quantity": 3,
            "recipients": CHARITY_ADMIN_IDS,
        },
    }
    async with httpx.AsyncClient(
        base_url=require_env("TWENTY_BASE_URL").rstrip("/"),
        headers={
            "Authorization": f"Bearer {require_env('TWENTY_INTEGRATION_API_KEY')}"
        },
        timeout=60,
    ) as twenty:
        for item in orders:
            if not isinstance(item, dict):
                raise VerificationFailure("UI evidence contains no order case")
            scenario = str(item["scenario"])
            reference = str(item["publicReference"])
            configured = expected[scenario]
            row = await connection.fetchrow(
                """
                SELECT
                    id, twenty_company_id, twenty_person_id,
                    customer_snapshot, source, status, total_minor
                FROM commitment
                WHERE action_id = $1
                  AND public_reference = $2
                """,
                ACTION_ID,
                reference,
            )
            if row is None:
                raise VerificationFailure(f"UI order is missing: {scenario}")
            line = await connection.fetchrow(
                """
                SELECT quantity, pieces_per_unit_snapshot, unit_price_minor
                FROM commitment_line
                WHERE commitment_id = $1
                """,
                row["id"],
            )
            snapshot = row["customer_snapshot"]
            if isinstance(snapshot, str):
                snapshot = json.loads(snapshot)
            quantity_value = configured["quantity"]
            if not isinstance(quantity_value, int):
                raise VerificationFailure("Test quantity is invalid")
            quantity = quantity_value
            if (
                not isinstance(snapshot, dict)
                or snapshot.get("displayName") != configured["name"]
                or str(row["source"]) != "public_form"
                or str(row["status"]) != "review_ready"
                or int(row["total_minor"]) != quantity * 3_600
                or line is None
                or int(line["quantity"]) != quantity
                or int(line["pieces_per_unit_snapshot"]) != 24
                or int(line["unit_price_minor"]) != 3_600
            ):
                raise VerificationFailure(f"UI order is incomplete: {scenario}")
            # The extra donation of the form: its own donation with a number
            # and a pledge mail that was queued by itself; the order total
            # above is the goods alone.
            donation = await connection.fetchrow(
                """
                SELECT donation.pledged_minor, donation.source, donation.status,
                       donation.number,
                       (SELECT count(*) FROM invoice_delivery
                        WHERE donation_id = donation.id
                          AND requested_by_user_id IS NULL) AS pledge_mails
                FROM donation WHERE commitment_id = $1
                """,
                row["id"],
            )
            expected_donation = item.get("donationMinor")
            if expected_donation is None:
                if donation is not None:
                    raise VerificationFailure(
                        f"UI order without a donation has one: {scenario}"
                    )
            elif (
                donation is None
                or int(donation["pledged_minor"]) != int(expected_donation)
                or str(donation["source"]) != "public_form"
                or str(donation["status"]) != "pledged"
                or not str(donation["number"]).startswith("SP26-")
                or int(donation["pledge_mails"]) != 1
            ):
                raise VerificationFailure(
                    f"The donation of the UI order is wrong: {scenario}"
                )
            recipients = await connection.fetch(
                """
                SELECT recipient.user_id
                FROM activity_event AS event
                JOIN activity_event_recipient AS recipient
                  ON recipient.activity_event_id = event.id
                WHERE event.payload ->> 'commitmentId' = $1
                """,
                str(row["id"]),
            )
            if {entry["user_id"] for entry in recipients} != configured["recipients"]:
                raise VerificationFailure(
                    f"UI order addresses the wrong activity recipients: {scenario}"
                )
            if scenario == "new-company":
                record = await twenty_record(
                    twenty,
                    "companies",
                    row["twenty_company_id"],
                )
                if record.get("name") != configured["name"]:
                    raise VerificationFailure("UI company is missing in Twenty")
            else:
                if row["twenty_company_id"] is not None:
                    raise VerificationFailure("Private person was stored as a company")
                record = await twenty_record(
                    twenty,
                    "people",
                    row["twenty_person_id"],
                )
                if (
                    record.get("name", {}).get("firstName") != "Paula"
                    or record.get("name", {}).get("lastName") != "Privat"
                    or record.get("companyId") not in {None, ""}
                ):
                    raise VerificationFailure("UI private person is missing in Twenty")
    print(
        "public-orders-ui: OK:",
        "two visible order paths, focus/input retention and real persistence proven",
    )


async def main() -> None:
    connection = await asyncpg.connect(require_env("CORE_DATABASE_URL"), timeout=10)
    try:
        await exercise(connection)
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
