"""Inbox cases in the privacy subject report and the erasure workflow."""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

import asyncpg

from leonaid.domain.privacy import PrivacyReference


# The subject's cases: under the e-mail address, or without one of their own but
# linked to the CRM person of the subject's orders or consent records.
_SUBJECT_CASES = """
    erased_at IS NULL
    AND (
        lower(email) = $1
        OR (
            email IS NULL
            AND twenty_person_id IN (
                SELECT twenty_person_id FROM consent_record
                WHERE normalized_recipient = $1
                UNION
                SELECT twenty_person_id FROM commitment
                WHERE lower(customer_snapshot ->> 'email') = $1
            )
        )
    )
"""


class InboxPrivacyContributor:
    """Finds the subject's cases and anonymizes their snapshot.

    The erasure keeps the case and its handling history for the team, but
    removes the submitter's name, contact details and message. The case also
    leaves the CRM link pending review; the Twenty person itself is part of the
    existing manual CRM deletion step.
    """

    async def references(
        self, connection: object, normalized_email: str
    ) -> tuple[PrivacyReference, ...]:
        rows = await cast("asyncpg.Connection[Any]", connection).fetch(
            f"""
            SELECT id, action_id, status, subject, consent_text_version,
                   consent_recorded_at,
                   to_char(
                       received_at AT TIME ZONE 'Europe/Berlin', 'DD.MM.YYYY'
                   ) AS received_on
            FROM inbox_case
            WHERE {_SUBJECT_CASES}
            ORDER BY received_at, id
            """,
            normalized_email,
        )
        return tuple(
            PrivacyReference(
                id=row["id"],
                reference_type="inbox_case",
                action_id=row["action_id"],
                status=str(row["status"]),
                # Until the case is linked in the CRM its consent has no
                # record of its own (record_inbox_consent).
                label=(
                    str(row["subject"])
                    if row["consent_recorded_at"] is not None
                    else f"{row['subject']} · Einwilligung vom "
                    f"{row['received_on']}, Textversion "
                    f"{row['consent_text_version']}"
                ),
            )
            for row in rows
        )

    async def anonymize(
        self, connection: object, normalized_email: str, occurred_at: datetime
    ) -> int:
        status = await cast("asyncpg.Connection[Any]", connection).execute(
            f"""
            UPDATE inbox_case
            SET given_name = 'Anonymisiert',
                family_name = 'Anonymisiert',
                email = NULL,
                phone = NULL,
                subject = 'Anonymisierte Anfrage',
                message = 'Inhalt im Datenschutz-Löschworkflow entfernt.',
                erased_at = $2,
                updated_at = $2,
                revision = revision + 1
            WHERE {_SUBJECT_CASES}
            """,
            normalized_email,
            occurred_at,
        )
        return int(status.rsplit(" ", 1)[-1])
