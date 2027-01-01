#!/usr/bin/env python3
"""List exports over HTTP: full app, real PostgreSQL.

Runs as a contract script in the schema gate (``tools/schema/test.sh``) and,
with ``CORE_DATABASE_URL`` set, under pytest. Proves the export of the admin
lists (orders, invoices, donations) as CSV and XLSX:

- the file holds exactly the requested rows, in the requested order;
- the permission is the list's: orders need the action's manager, invoices
  and donations the invoice read right; others get 403;
- an id that is not a row of the list (another list, another action) is
  refused with 422 ``export_rows_unknown``; duplicates and empty requests
  are refused before anything is read;
- the download headers (file name, no caching, no sniffing);
- every export is audited with list, format and row count only.

The legal configuration is one row for the installation: the proof activates
its own version and puts the previous state back at the end.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
from openpyxl import load_workbook

from leonaid.application.list_exports import (
    DONATION_HEADERS,
    INVOICE_HEADERS,
    ORDER_HEADERS,
)
from leonaid.configuration import Settings
from leonaid.domain.calendar import local_day
from leonaid.domain.donations import (
    ExemptionNoticeKind,
    ReceiptSigning,
    ReceivingBody,
)
from leonaid.domain.sessions import (
    SESSION_COOKIE_NAME,
    SESSION_LIFETIME,
    session_token_digest,
)
from leonaid.entrypoints.fastapi.platform import create_app

BASE_URL = "https://list-exports.leonaid.invalid"
TAX_NOTE = "Gemäß § 19 UStG wird keine Umsatzsteuer berechnet."
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def settings() -> Settings:
    return Settings.model_validate(
        {
            "LEONAID_ENV": "test",
            "CORE_DATABASE_URL": os.environ["CORE_DATABASE_URL"],
            "LEONAID_SECRET_KEY": "synthetic-export-proof-secret-only-32-chars",
            "LEONAID_SESSION_ENCRYPTION_KEY": "synthetic-export-proof-encryption-32-ch",
            "LEONAID_PUBLIC_BASE_URL": BASE_URL,
            "LEONAID_ALLOWED_ORIGINS": BASE_URL,
            "TWENTY_BASE_URL": "http://127.0.0.1:9",
            "TWENTY_HEALTH_URL": "http://127.0.0.1:9/health",
            "RUSTFS_HEALTH_URL": "http://127.0.0.1:9/health",
            "OBJECT_STORAGE_ENDPOINT_URL": "http://127.0.0.1:9",
            "OBJECT_STORAGE_BUCKET": "leonaid",
            "OBJECT_STORAGE_ACCESS_KEY": "synthetic-proof",
            "OBJECT_STORAGE_SECRET_KEY": "synthetic-proof",
        }
    )


class Fixture:
    """One action with orders, invoices and donations; one other action."""

    USERS = ("charity", "finance", "acquirer", "outsider")

    def __init__(self) -> None:
        self.tag = f"LX{uuid4().hex[:8].upper()}"
        self.action = uuid4()
        self.other = uuid4()
        self.slug = f"list-export-{self.tag.lower()}"
        self.offerings = {self.action: uuid4(), self.other: uuid4()}
        self.company = uuid4()
        self.users = {name: uuid4() for name in self.USERS}
        self.tokens = {name: uuid4().hex + uuid4().hex for name in self.USERS}
        self.legal_version = uuid4()
        self.previous_state: asyncpg.Record | None = None

    def body(self) -> ReceivingBody:
        return ReceivingBody(
            legal_name=f"Förderverein {self.tag} e. V.",
            street_line_1="Marktplatz 1",
            postal_code="12345",
            city="Musterstadt",
            country_code="DE",
            legal_form="registered_association",
            tax_office="Finanzamt Musterstadt",
            tax_number="123/456/78901",
            notice_kind=ExemptionNoticeKind.FREISTELLUNGSBESCHEID,
            notice_date=date(2025, 3, 15),
            assessment_period_from=2021,
            assessment_period_to=2023,
            purposes="Förderung der Jugendhilfe und der Bildung",
            bank_account_holder=f"Förderverein {self.tag} e. V.",
            iban="DE02120300000000202051",
            bic="BYLADEM1001",
            signatory_name="Erika Mustermann",
            signatory_function="Schatzmeisterin",
            signing=ReceiptSigning.MACHINE,
            machine_notified_on=date(2025, 4, 1),
            pledge_prefix=f"{self.tag}S-",
            receipt_prefix=f"{self.tag}Z-",
            number_width=4,
            pledge_text=(
                "Ihre Spende ist freiwillig. Sie erhalten dafür keine "
                "Gegenleistung. Dieses Schreiben ist keine Rechnung."
            ),
            receipt_liability_text=(
                "Hinweis: Wer vorsätzlich oder grob fahrlässig eine unrichtige "
                "Zuwendungsbestätigung erstellt, haftet für die entgangene Steuer."
            ),
        )

    async def create(self, connection: asyncpg.Connection[Any]) -> None:
        now = datetime.now(timezone.utc)
        for name, user_id in self.users.items():
            await connection.execute(
                "INSERT INTO user_account (id, email, display_name, status) "
                "VALUES ($1, $2, $3, 'active')",
                user_id,
                f"{name}.{self.tag.lower()}@leonaid.invalid",
                f"{name.title()} {self.tag}",
            )
            await connection.execute(
                """
                INSERT INTO user_session (
                    id, user_id, token_digest, expires_at, last_seen_at,
                    fresh_login_at, device_hint, created_at, updated_at
                )
                VALUES ($1, $2, $3, $4, $5, $5, 'List export proof', $5, $5)
                """,
                uuid4(),
                user_id,
                session_token_digest(self.tokens[name]),
                now + SESSION_LIFETIME,
                now,
            )
        await self._legal_version(connection)
        for action_id, name, capabilities, slug in (
            (
                self.action,
                "Export",
                ("offerings", "ordering", "invoicing", "donations"),
                self.slug,
            ),
            (self.other, "Andere", ("offerings", "ordering"), f"{self.slug}-b"),
        ):
            await connection.execute(
                """
                INSERT INTO charity_action (
                    id, carrier_name, name, purpose, status, starts_on, ends_on,
                    archive_slug
                )
                VALUES ($1, 'List export proof', $2, 'Jugendhilfe im Ort',
                        'active', '2026-01-01', '2099-12-31', $3)
                """,
                action_id,
                f"Aktion {self.tag} {name}",
                slug,
            )
            await connection.execute(
                "INSERT INTO beneficiary (id, action_id, organization_name, "
                "public_description, sort_order) VALUES ($1, $2, 'Proof', 'Proof', 0)",
                uuid4(),
                action_id,
            )
            for capability in capabilities:
                await connection.execute(
                    "INSERT INTO charity_action_capability (action_id, capability) "
                    "VALUES ($1, $2)",
                    action_id,
                    capability,
                )
            await connection.execute(
                """
                INSERT INTO offering (
                    id, action_id, code, name, status, unit,
                    allowed_quantity_units, pieces_per_unit,
                    unit_price_minor, currency
                )
                VALUES ($1, $2, $3, 'Krapfenbox', 'active', 'box',
                        ARRAY['box']::text[], 24, 3600, 'EUR')
                """,
                self.offerings[action_id],
                action_id,
                f"box-{self.offerings[action_id].hex[:12]}",
            )
        await connection.execute(
            """
            INSERT INTO invoice_profile (
                id, action_id, legal_name, street_line_1, postal_code, city,
                country_code, tax_identifier, email, tax_treatment,
                tax_rate_basis_points, tax_note, number_prefix, next_number,
                number_width, payment_terms_days, confirmed_at,
                legal_configuration_version_id, bank_account_holder, iban, bic
            )
            VALUES ($1, $2, 'Export proof Hilfswerk e.V.', 'Clubweg 1', '86150',
                    'Augsburg', 'DE', '103/999/99999',
                    'finanzen@list-export.leonaid.invalid', 'small_business', 0,
                    $3, $4, 1, 4, 14, $5, $6, 'Export proof Hilfswerk e.V.',
                    'DE89370400440532013000', 'COBADEFFXXX')
            """,
            uuid4(),
            self.action,
            TAX_NOTE,
            f"{self.tag}R-",
            now,
            self.legal_version,
        )
        for name, action_id, role in (
            ("charity", self.action, "charity_admin"),
            ("charity", self.other, "charity_admin"),
            ("finance", self.action, "finance_reader"),
            ("acquirer", self.action, "acquirer"),
            ("outsider", self.other, "charity_admin"),
        ):
            await connection.execute(
                "INSERT INTO action_membership (id, action_id, user_id, role) "
                "VALUES ($1, $2, $3, $4)",
                uuid4(),
                action_id,
                self.users[name],
                role,
            )

    async def _legal_version(self, connection: asyncpg.Connection[Any]) -> None:
        self.previous_state = await connection.fetchrow(
            "SELECT active_version_id, draft_version_id FROM legal_configuration_state"
        )
        version = int(
            await connection.fetchval(
                "SELECT COALESCE(max(version), 0) + 1 FROM legal_configuration_version"
            )
        )
        await connection.execute(
            """
            INSERT INTO legal_configuration_version (
                id, version, legal_name, street_line_1, postal_code, city,
                country_code, tax_identifier, issuer_email, bank_account_holder,
                iban, bic, tax_treatment, tax_rate_basis_points, tax_note,
                number_prefix, number_width, payment_terms_days,
                public_order_legal_basis, public_order_notice_text,
                consent_text_version, privacy_contact_email,
                invoice_retention_days, commitment_retention_days,
                contact_retention_days, consent_evidence_retention_days,
                audit_retention_days, e_invoice_decision, tax_evidence_id,
                privacy_evidence_id, created_by_user_id, donations
            )
            VALUES ($1, $2, 'Export proof Hilfswerk e.V.', 'Clubweg 1', '86150',
                    'Augsburg', 'DE', '103/999/99999',
                    'finanzen@list-export.leonaid.invalid',
                    'Export proof Hilfswerk e.V.', 'DE89370400440532013000',
                    'COBADEFFXXX', 'small_business', 0, $3, $4, 4, 14,
                    'Vertragserfüllung für den Nachweis.',
                    'Nachweis: Datenschutzhinweis für die Bestellung.',
                    'list-export-v1', 'datenschutz@list-export.leonaid.invalid',
                    3650, 3650, 730, 3650, 3650, 'pending',
                    'STEUER-LX-1', 'DATENSCHUTZ-LX-1', $5, $6::jsonb)
            """,
            self.legal_version,
            version,
            TAX_NOTE,
            f"{self.tag}R-",
            self.users["charity"],
            json.dumps(self.body().payload()),
        )
        await connection.execute(
            "UPDATE legal_configuration_state SET active_version_id = $1",
            self.legal_version,
        )

    async def remove_legal_configuration(
        self, connection: asyncpg.Connection[Any]
    ) -> None:
        """Puts back the installation's legal state as the proof found it."""

        previous = self.previous_state
        if previous is None:
            return
        await connection.execute(
            """
            UPDATE legal_configuration_state
            SET active_version_id = $1, draft_version_id = $2
            """,
            previous["active_version_id"],
            previous["draft_version_id"],
        )


class Session:
    def __init__(self, client: httpx.AsyncClient, token: str | None) -> None:
        self.client = client
        self.headers = (
            {"Cookie": f"{SESSION_COOKIE_NAME}={token}"} if token is not None else {}
        )

    async def post(
        self, path: str, body: dict[str, object] | None, key: str | None = None
    ) -> httpx.Response:
        headers = {**self.headers, "Origin": BASE_URL}
        if key is not None:
            headers["Idempotency-Key"] = key
        return await self.client.post(path, headers=headers, json=body)


class Proof:
    def __init__(
        self,
        client: httpx.AsyncClient,
        data: Fixture,
        connection: asyncpg.Connection[Any],
    ) -> None:
        self.data = data
        self.db = connection
        self.sessions = {
            name: Session(client, token) for name, token in data.tokens.items()
        }
        self.anonymous = Session(client, None)
        self.today = local_day(datetime.now(timezone.utc))
        # name -> (id, number), in creation order.
        self.orders: dict[str, tuple[str, str]] = {}
        self.invoices: dict[str, tuple[str, str]] = {}
        self.donations: dict[str, tuple[str, str]] = {}
        self.other_order = ""
        self.exports = 0

    @property
    def charity(self) -> Session:
        return self.sessions["charity"]

    @staticmethod
    def key() -> str:
        return f"list-export-proof:{uuid4()}"

    @staticmethod
    def error(response: httpx.Response, status: int, code: str) -> None:
        assert response.status_code == status, (status, code, response.text)
        assert response.json()["error"]["code"] == code, response.text

    def path(self, action: UUID | None = None) -> str:
        return f"/api/v1/actions/{action or self.data.action}/exports"

    async def order(self, name: str, action: UUID | None = None) -> tuple[str, str]:
        action = action or self.data.action
        response = await self.charity.post(
            f"/api/v1/actions/{action}/commitments",
            {
                "source": "admin",
                "readyForReview": True,
                "buyer": {
                    "partyKind": "company",
                    "twentyId": str(self.data.company),
                    "displayName": f"Bäckerei {self.data.tag} {name}",
                    "email": f"{name}.{self.data.tag.lower()}@buyer.leonaid.invalid",
                },
                "invoiceRecipient": {
                    "recipientName": f"Bäckerei {self.data.tag} {name}",
                    "streetLine1": "Marktplatz 3",
                    "postalCode": "86150",
                    "city": "Augsburg",
                    "countryCode": "DE",
                    "email": f"{name}.{self.data.tag.lower()}@buyer.leonaid.invalid",
                },
                "lines": [
                    {
                        "offeringId": str(self.data.offerings[action]),
                        "quantity": 2,
                        "unit": "box",
                    }
                ],
            },
            self.key(),
        )
        assert response.status_code == 201, response.text
        created = response.json()
        return str(created["id"]), str(created["publicReference"])

    async def seed(self) -> None:
        for name in ("anna", "bert", "cora"):
            self.orders[name] = await self.order(name)
        self.other_order = (await self.order("fremd", self.data.other))[0]
        for name in ("anna", "cora"):
            response = await self.charity.post(
                f"/api/v1/actions/{self.data.action}/commitments/"
                f"{self.orders[name][0]}/invoice",
                {"serviceOn": self.today.isoformat()},
                self.key(),
            )
            assert response.status_code == 201, response.text
            self.invoices[name] = (response.json()["id"], response.json()["number"])
        for name, amount in (("dora", 5000), ("emil", 2500)):
            response = await self.charity.post(
                f"/api/v1/actions/{self.data.action}/donations",
                {
                    "donor": {
                        "name": f"Spenderin {self.data.tag} {name}",
                        "streetLine1": "Gartenweg 4",
                        "postalCode": "12345",
                        "city": "Musterstadt",
                        "email": f"{name}.{self.data.tag.lower()}@donor.leonaid.invalid",
                    },
                    "pledgedMinor": amount,
                    "note": None,
                },
                self.key(),
            )
            assert response.status_code == 201, response.text
            self.donations[name] = (response.json()["id"], response.json()["number"])

    async def export(
        self,
        session: Session,
        export_list: str,
        export_format: str,
        ids: list[str],
        action: UUID | None = None,
    ) -> httpx.Response:
        return await session.post(
            self.path(action),
            {"list": export_list, "format": export_format, "ids": ids},
        )

    def download(
        self, response: httpx.Response, prefix: str, export_format: str
    ) -> None:
        assert response.status_code == 200, response.text
        self.exports += 1
        filename = f"{prefix}-{self.data.slug}-{self.today.isoformat()}.{export_format}"
        disposition = response.headers["content-disposition"]
        assert disposition.startswith(f'attachment; filename="{filename}"'), disposition
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        expected = "text/csv; charset=utf-8" if export_format == "csv" else XLSX
        assert response.headers["content-type"] == expected

    @staticmethod
    def csv_rows(response: httpx.Response) -> list[list[str]]:
        assert response.content.startswith(b"\xef\xbb\xbf")
        text = response.content.decode("utf-8-sig")
        assert "\r\n" in text
        return list(csv.reader(io.StringIO(text, newline=""), delimiter=";"))

    @staticmethod
    def xlsx_rows(response: httpx.Response) -> list[list[Any]]:
        sheet = load_workbook(io.BytesIO(response.content)).active
        return [[cell.value for cell in row] for row in sheet.iter_rows()]

    async def run(self) -> None:
        await self.seed()
        await self.orders_keep_the_requested_order()
        await self.invoices_and_donations_for_the_finance_reader()
        await self.the_list_permission_applies()
        await self.foreign_and_malformed_ids_are_refused()
        await self.every_export_is_audited_without_personal_data()

    async def orders_keep_the_requested_order(self) -> None:
        order = ["cora", "anna", "bert"]
        response = await self.export(
            self.charity, "orders", "csv", [self.orders[name][0] for name in order]
        )
        self.download(response, "bestellungen", "csv")
        rows = self.csv_rows(response)
        assert tuple(rows[0]) == ORDER_HEADERS
        values = [dict(zip(ORDER_HEADERS, row, strict=True)) for row in rows[1:]]
        assert [row["Bestellnummer"] for row in values] == [
            self.orders[name][1] for name in order
        ]
        assert values[0]["Besteller"] == f"Bäckerei {self.data.tag} cora"
        assert values[0]["Status"] == "Rechnung gestellt"
        assert values[2]["Status"] == "Prüfbereit"
        assert values[0]["Rechnungsnummer"] == self.invoices["cora"][1]
        assert values[0]["Rechnungsstatus"] == "Offen"
        assert values[2]["Rechnungsnummer"] == ""
        assert values[0]["Betrag"] == "72,00"
        assert (values[0]["Boxen"], values[0]["Stück"]) == ("2", "48")
        assert values[0]["Positionen"] == "2 × Krapfenbox"

        # A subset as XLSX: only the requested rows, typed cells.
        response = await self.export(
            self.charity, "orders", "xlsx", [self.orders["bert"][0]]
        )
        self.download(response, "bestellungen", "xlsx")
        rows = self.xlsx_rows(response)
        assert tuple(rows[0]) == ORDER_HEADERS
        assert len(rows) == 2
        row = dict(zip(ORDER_HEADERS, rows[1], strict=True))
        assert row["Bestellnummer"] == self.orders["bert"][1]
        assert float(row["Betrag"]) == 72.0
        assert isinstance(row["Eingang"], datetime)

    async def invoices_and_donations_for_the_finance_reader(self) -> None:
        finance = self.sessions["finance"]
        order = ["cora", "anna"]
        response = await self.export(
            finance, "invoices", "xlsx", [self.invoices[name][0] for name in order]
        )
        self.download(response, "rechnungen", "xlsx")
        rows = self.xlsx_rows(response)
        assert tuple(rows[0]) == INVOICE_HEADERS
        values = [dict(zip(INVOICE_HEADERS, row, strict=True)) for row in rows[1:]]
        assert [row["Rechnungsnummer"] for row in values] == [
            self.invoices[name][1] for name in order
        ]
        assert [row["Bestellnummer"] for row in values] == [
            self.orders[name][1] for name in order
        ]
        assert values[0]["Status"] == "Offen"
        assert values[0]["Rechnungsdatum"] == datetime.combine(
            self.today, datetime.min.time()
        )
        assert float(values[0]["Brutto"]) == 72.0
        assert float(values[0]["Offen"]) == 72.0

        order = ["emil", "dora"]
        response = await self.export(
            finance, "donations", "csv", [self.donations[name][0] for name in order]
        )
        self.download(response, "spenden", "csv")
        rows = self.csv_rows(response)
        assert tuple(rows[0]) == DONATION_HEADERS
        values = [dict(zip(DONATION_HEADERS, row, strict=True)) for row in rows[1:]]
        assert [row["Spendennummer"] for row in values] == [
            self.donations[name][1] for name in order
        ]
        assert values[0]["Status"] == "Offen"
        assert values[0]["Zugesagt"] == "25,00"
        assert values[0]["Anschrift"] == "Gartenweg 4, 12345 Musterstadt"
        assert values[0]["Eingegangen"] == ""

    async def the_list_permission_applies(self) -> None:
        invoice_ids = [self.invoices["anna"][0]]
        order_ids = [self.orders["anna"][0]]
        # Reading the finances is not managing the orders.
        self.error(
            await self.export(self.sessions["finance"], "orders", "csv", order_ids),
            403,
            "action_management_required",
        )
        self.error(
            await self.export(
                self.sessions["acquirer"], "invoices", "csv", invoice_ids
            ),
            403,
            "invoice_read_required",
        )
        self.error(
            await self.export(
                self.sessions["acquirer"],
                "donations",
                "csv",
                [self.donations["dora"][0]],
            ),
            403,
            "donation_read_required",
        )
        self.error(
            await self.export(self.sessions["outsider"], "orders", "csv", order_ids),
            403,
            "action_management_required",
        )
        self.error(
            await self.export(self.anonymous, "orders", "csv", order_ids),
            401,
            "authentication_required",
        )

    async def foreign_and_malformed_ids_are_refused(self) -> None:
        # An invoice id is no row of the order list.
        self.error(
            await self.export(
                self.charity,
                "orders",
                "csv",
                [self.orders["anna"][0], self.invoices["anna"][0]],
            ),
            422,
            "export_rows_unknown",
        )
        # An order of another action is no row of this action's list.
        self.error(
            await self.export(self.charity, "orders", "xlsx", [self.other_order]),
            422,
            "export_rows_unknown",
        )
        self.error(
            await self.export(self.charity, "donations", "csv", [str(uuid4())]),
            422,
            "export_rows_unknown",
        )
        for body in (
            {"list": "orders", "format": "csv", "ids": []},
            {
                "list": "orders",
                "format": "csv",
                "ids": [self.orders["anna"][0]] * 2,
            },
            {"list": "orders", "format": "pdf", "ids": [self.orders["anna"][0]]},
            {"list": "members", "format": "csv", "ids": [self.orders["anna"][0]]},
        ):
            self.error(
                await self.charity.post(self.path(), body), 422, "request_invalid"
            )

    async def every_export_is_audited_without_personal_data(self) -> None:
        events = await self.db.fetch(
            """
            SELECT actor_user_id, entity_type, entity_id, payload
            FROM audit_event
            WHERE event_type = 'action_list_exported' AND action_id = $1
            ORDER BY occurred_at
            """,
            self.data.action,
        )
        assert len(events) == self.exports, (len(events), self.exports)
        payloads = [
            json.loads(event["payload"])
            if isinstance(event["payload"], str)
            else dict(event["payload"])
            for event in events
        ]
        assert payloads == [
            {"list": "orders", "format": "csv", "rows": 3},
            {"list": "orders", "format": "xlsx", "rows": 1},
            {"list": "invoices", "format": "xlsx", "rows": 2},
            {"list": "donations", "format": "csv", "rows": 2},
        ]
        assert [event["actor_user_id"] for event in events] == [
            self.data.users["charity"],
            self.data.users["charity"],
            self.data.users["finance"],
            self.data.users["finance"],
        ]
        assert all(event["entity_type"] == "charity_action" for event in events)
        assert all(event["entity_id"] == self.data.action for event in events)
        # Refused exports leave no trace in the audit of the other action.
        assert (
            await self.db.fetchval(
                "SELECT count(*) FROM audit_event "
                "WHERE event_type = 'action_list_exported' AND action_id = $1",
                self.data.other,
            )
            == 0
        )


async def main() -> None:
    os.environ.pop("LEONAID_SURVEY_ERASURE_ARCHIVE_DIR", None)
    data = Fixture()
    connection = await asyncpg.connect(os.environ["CORE_DATABASE_URL"])
    try:
        await data.create(connection)
        app = create_app(settings())
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=BASE_URL
            ) as client:
                await Proof(client, data, connection).run()
    finally:
        await data.remove_legal_configuration(connection)
        await connection.close()
    print(
        "list-exports-api: OK: orders, invoices and donations as CSV and XLSX"
        " in the requested order, list permissions, foreign ids refused and"
        " audit without personal data proven against PostgreSQL"
    )


def test_list_exports_api() -> None:
    if "CORE_DATABASE_URL" not in os.environ:
        import pytest

        pytest.skip("needs a migrated PostgreSQL in CORE_DATABASE_URL")
    asyncio.run(main())


if __name__ == "__main__":
    asyncio.run(main())
