#!/usr/bin/env python3
"""Seed, snapshot and deliberately mutate Golden Data through real systems."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import smtplib
import sys
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import asyncpg
import boto3
import httpx
from botocore.exceptions import ClientError

from leonaid.adapters.typst import RENDER_VERSION
from leonaid.domain.calendar import INSTALLATION_TIME_ZONE, local_day
from leonaid.domain.commitments import order_number

DATASET_VERSION = "1.0.0"
# Twenty builds indexes and validates foreign keys of a schema change in
# deferred worker jobs and refuses every further schema mutation of the
# workspace until they finish. The refusal happens before any change, so the
# same request is safe to repeat. The code is the contract: the message said
# "schema action(s)" in 2.54 and says "schema operation(s)" in 2.77.
DEFERRED_SCHEMA_ACTIONS_RUNNING = "DEFERRED_WORKSPACE_MIGRATION_ACTIONS_IN_PROGRESS"
DEFERRED_SCHEMA_ACTIONS_SECONDS = 180.0
OBJECT_PREFIX = "golden/v1/invoices/"
ASSIGNMENT_HISTORY_NAMESPACE = UUID("c79fe114-6758-4dcb-a049-4dc7b353a920")
PUBLIC_ORDER_NAMESPACE = UUID("2cfebf83-5796-49d7-8c56-8dcb224f45ed")
GOLDEN_LEGAL_CONFIGURATION_ID = UUID("94000000-0000-4000-8000-000000000044")
# Synthetic privacy texts of the golden legal configuration (/datenschutz).
GOLDEN_PRIVACY_POLICY = (
    "## Verantwortlicher\n\n"
    "Verantwortlich ist der im Impressum genannte Golden-Verein. Diese "
    "Datenschutzerklärung ist ein synthetischer Testtext.\n\n"
    # specs/mails-documents-donations-push, Appendix A.1 (P1): the dev
    # tenant's sentence for mails to buyers whose order a member entered.
    "## Bestellungen, die ein Mitglied für Sie erfasst\n\n"
    "Nimmt ein Mitglied des Lions Club Musterstadt Ihre Bestellung "
    "persönlich oder am Telefon auf, speichern wir Ihren Namen, Ihre Liefer- "
    "und Rechnungsanschrift und Ihre E-Mail-Adresse, wenn Sie sie nennen "
    "oder sie uns aus einer früheren Bestellung vorliegt. "
    "An diese Adresse senden wir die Bestellbestätigung, am Liefertag einen "
    "Hinweis auf das Lieferfenster und, falls die Bestellung storniert wird, "
    "eine Stornobestätigung. Rechtsgrundlage ist die Erfüllung des Vertrags "
    "mit Ihnen (Art. 6 Abs. 1 Buchst. b DSGVO). Werbung senden wir an diese "
    "Adresse nicht.\n\n"
    "## Ihre Rechte\n\n"
    "- Auskunft\n"
    "- Berichtigung\n"
    "- Löschung\n\n"
    "Sie können sich bei einer Datenschutz-Aufsichtsbehörde beschweren."
)
GOLDEN_MEMBER_PRIVACY_NOTICE = (
    "## Speicherung auf deinem Gerät\n\n"
    "Die Akquise-App speichert die Kontaktdaten deiner eigenen Sponsoren "
    "verschlüsselt auf deinem Gerät, höchstens 14 Tage. Beim Abmelden "
    "löscht sie alles.\n\n"
    # specs/mails-documents-donations-push, Appendix A.4 (P4), in the "Du"
    # of the members' notice. LEGAL REVIEW PENDING for a real club.
    "## Benachrichtigungen auf deinem Gerät\n\n"
    "Schaltest du in der App Benachrichtigungen ein, speichert LeonAid für "
    "dein Gerät eine Adresse des Benachrichtigungsdienstes deines Browsers "
    "oder Betriebssystems (Google, Apple, Mozilla oder Microsoft) und zwei "
    "Schlüssel. Über diesen Dienst senden "
    "wir verschlüsselte Hinweise, zum Beispiel „3 Wiedervorlagen sind "
    "fällig“. Die Hinweise enthalten keine Namen, Adressen oder Beträge. "
    "Der Dienst erfährt, dass und wann dein Gerät einen Hinweis von LeonAid "
    "erhält, aber nicht dessen Inhalt. Rechtsgrundlage ist deine "
    "Einwilligung (Art. 6 Abs. 1 Buchst. a DSGVO). Du kannst sie jederzeit "
    "in der App unter „Benachrichtigungen“ widerrufen; LeonAid löscht die "
    "Adresse dann sofort. Sie wird auch gelöscht, wenn du dich auf dem "
    "Gerät abmeldest oder der Dienst sie als ungültig meldet."
)
GOLDEN_ASSIGNMENT_CHANGED_AT = datetime(
    2026,
    7,
    1,
    8,
    0,
    tzinfo=timezone.utc,
)
GOLDEN_COMMITMENT_CREATED_AT = datetime(
    2026,
    7,
    2,
    8,
    0,
    tzinfo=timezone.utc,
)
JsonObject = dict[str, Any]
# The receiving body of the dev tenant (spec mails-documents-donations-push,
# Appendix A.3): a synthetic Förderverein, another legal entity than the
# invoice issuer, with the machine procedure so the receipt mail can be tried.
GOLDEN_RECEIVING_BODY: JsonObject = {
    "legalName": "Förderverein Lions Club Musterstadt e. V.",
    "streetLine1": "Marktplatz 1",
    "postalCode": "12345",
    "city": "Musterstadt",
    "countryCode": "DE",
    "legalForm": "registered_association",
    "taxOffice": "Finanzamt Musterstadt",
    "taxNumber": "123/456/78901",
    "noticeKind": "freistellungsbescheid",
    "noticeDate": "2025-03-15",
    "assessmentPeriodFrom": 2021,
    "assessmentPeriodTo": 2023,
    "purposes": "Förderung der Jugendhilfe, der Bildung und mildtätiger Zwecke",
    "bankAccountHolder": "Förderverein Lions Club Musterstadt e. V.",
    "iban": "DE02120300000000202051",
    "bic": "BYLADEM1001",
    "signatoryName": "Erika Mustermann",
    "signatoryFunction": "Schatzmeisterin",
    "signing": "machine",
    "machineNotifiedOn": "2025-04-01",
    "pledgePrefix": "SP26-",
    "receiptPrefix": "ZB26-",
    "numberWidth": 4,
    "pledgeText": (
        "Ihre Spende ist freiwillig. Sie erhalten dafür keine Gegenleistung. "
        "Dieses Schreiben ist keine Rechnung. Nach Eingang Ihrer Zahlung "
        "senden wir Ihnen eine Zuwendungsbestätigung für Ihre Steuererklärung."
    ),
    "receiptLiabilityText": (
        "Hinweis: Wer vorsätzlich oder grob fahrlässig eine unrichtige "
        "Zuwendungsbestätigung erstellt oder veranlasst, dass Zuwendungen "
        "nicht zu den in der Zuwendungsbestätigung angegebenen "
        "steuerbegünstigten Zwecken verwendet werden, haftet für die "
        "entgangene Steuer (§ 10b Abs. 4 EStG, § 9 Abs. 3 KStG, § 9 Nr. 5 "
        "GewStG). Diese Bestätigung wird nicht als Nachweis für die "
        "steuerliche Berücksichtigung der Zuwendung anerkannt, wenn das Datum "
        "des Freistellungsbescheides länger als 5 Jahre bzw. das Datum der "
        "Feststellung der Einhaltung der satzungsmäßigen Voraussetzungen nach "
        "§ 60a Abs. 1 AO länger als 3 Jahre seit Ausstellung des Bescheides "
        "zurückliegt (§ 63 Abs. 5 AO)."
    ),
}


class SeedError(RuntimeError):
    """A real target system rejected or lost Golden Data."""


def require_non_production_environment() -> None:
    environment = os.environ.get("LEONAID_ENV")
    if environment not in {"local", "test"}:
        raise SeedError(
            "Golden Data is allowed only in local/test; "
            "production and unknown environments are refused"
        )


def load_json_object(path: Path) -> JsonObject:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise SeedError(f"{path} must contain a JSON object")
    return value


def load_fixture(fixture: Path) -> tuple[JsonObject, JsonObject, str]:
    manifest = load_json_object(fixture / "manifest.json")
    dataset_bytes = (fixture / "dataset.json").read_bytes()
    dataset = json.loads(dataset_bytes)
    expected = load_json_object(fixture / "expected.json")
    if not isinstance(dataset, dict):
        raise SeedError("dataset.json must contain a JSON object")
    if manifest.get("datasetVersion") != DATASET_VERSION:
        raise SeedError("unexpected golden dataset version")
    return dataset, expected, hashlib.sha256(dataset_bytes).hexdigest()


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SeedError(f"required environment variable missing: {name}")
    return value


def canonical_hash(value: JsonObject) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def deferred_schema_actions_running(error: Any) -> bool:
    """True for Twenty's refusal of a schema change while its jobs still run."""
    extensions = error.get("extensions") if isinstance(error, dict) else None
    return (
        isinstance(extensions, dict)
        and extensions.get("subCode") == DEFERRED_SCHEMA_ACTIONS_RUNNING
    )


class TwentyClient:
    """Narrow client for Twenty's supported GraphQL auth and REST Data APIs."""

    def __init__(self) -> None:
        self.base_url = require_env("TWENTY_BASE_URL").rstrip("/")
        self.origin = require_env("TWENTY_ORIGIN")
        self.email = require_env("TWENTY_BOOTSTRAP_EMAIL")
        self.password = require_env("TWENTY_BOOTSTRAP_PASSWORD")
        self.client = httpx.Client(timeout=180)
        self.access_token: str | None = None

    def close(self) -> None:
        self.client.close()

    def graphql(
        self,
        query: str,
        variables: JsonObject,
        *,
        bearer: str | None = None,
    ) -> JsonObject:
        headers = {"Origin": self.origin}
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        deadline = time.monotonic() + DEFERRED_SCHEMA_ACTIONS_SECONDS
        while True:
            response = self.client.post(
                f"{self.base_url}/metadata",
                json={"query": query, "variables": variables},
                headers=headers,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise SeedError("Twenty GraphQL returned no JSON object")
            errors = payload.get("errors")
            if not errors:
                break
            messages = [
                str(item.get("message", "unknown GraphQL error"))
                for item in errors
                if isinstance(item, dict)
            ]
            if (
                any(deferred_schema_actions_running(item) for item in errors)
                and time.monotonic() < deadline
            ):
                time.sleep(0.5)
                continue
            raise SeedError(f"Twenty GraphQL: {'; '.join(messages)}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise SeedError("Twenty GraphQL returned no data")
        return data

    @staticmethod
    def token_from(value: Any, label: str) -> str:
        if not isinstance(value, dict):
            raise SeedError(f"Twenty {label} missing")
        token = value.get("token")
        if not isinstance(token, str) or not token:
            raise SeedError(f"Twenty {label}.token missing")
        return token

    def credentials_login_token(self) -> str:
        login = self.graphql(
            """
            mutation Login(
              $email: String!,
              $password: String!,
              $origin: String!
            ) {
              getLoginTokenFromCredentials(
                email: $email,
                password: $password,
                origin: $origin
              ) {
                loginToken { token }
              }
            }
            """,
            {
                "email": self.email,
                "password": self.password,
                "origin": self.origin,
            },
        )
        login_result = login.get("getLoginTokenFromCredentials")
        if not isinstance(login_result, dict):
            raise SeedError("Twenty login response missing")
        return self.token_from(login_result.get("loginToken"), "loginToken")

    def exchange_login_token(self, login_token: str) -> str:
        exchanged = self.graphql(
            """
            mutation Exchange($loginToken: String!, $origin: String!) {
              getAuthTokensFromLoginToken(
                loginToken: $loginToken,
                origin: $origin
              ) {
                tokens {
                  accessOrWorkspaceAgnosticToken { token }
                }
              }
            }
            """,
            {"loginToken": login_token, "origin": self.origin},
        )
        exchange_result = exchanged.get("getAuthTokensFromLoginToken")
        if not isinstance(exchange_result, dict):
            raise SeedError("Twenty token exchange response missing")
        exchange_tokens = exchange_result.get("tokens")
        if not isinstance(exchange_tokens, dict):
            raise SeedError("Twenty access tokens missing")
        return self.token_from(
            exchange_tokens.get("accessOrWorkspaceAgnosticToken"),
            "accessToken",
        )

    def authenticate(self) -> None:
        check = self.graphql(
            """
            query CheckUser($email: String!) {
              checkUserExists(email: $email) { exists }
            }
            """,
            {"email": self.email},
        )
        user_state = check.get("checkUserExists")
        if not isinstance(user_state, dict):
            raise SeedError("Twenty checkUserExists missing")

        if user_state.get("exists") is True:
            login_token = self.credentials_login_token()
        else:
            signup = self.graphql(
                """
                mutation SignUp($email: String!, $password: String!) {
                  signUp(email: $email, password: $password) {
                    tokens {
                      accessOrWorkspaceAgnosticToken { token }
                    }
                  }
                }
                """,
                {"email": self.email, "password": self.password},
            )
            signup_result = signup.get("signUp")
            if not isinstance(signup_result, dict):
                raise SeedError("Twenty sign-up response missing")
            tokens = signup_result.get("tokens")
            if not isinstance(tokens, dict):
                raise SeedError("Twenty workspace-agnostic tokens missing")
            user_token = self.token_from(
                tokens.get("accessOrWorkspaceAgnosticToken"),
                "workspaceAgnosticToken",
            )
            workspace = self.graphql(
                """
                mutation CreateWorkspace($input: SignUpInNewWorkspaceInput) {
                  signUpInNewWorkspace(input: $input) {
                    loginToken { token }
                    workspace { id }
                  }
                }
                """,
                {"input": {"displayName": "LeonAid Golden CRM"}},
                bearer=user_token,
            )
            workspace_result = workspace.get("signUpInNewWorkspace")
            if not isinstance(workspace_result, dict):
                raise SeedError("Twenty workspace response missing")
            login_token = self.token_from(
                workspace_result.get("loginToken"),
                "loginToken",
            )

        self.access_token = self.exchange_login_token(login_token)
        activation = self.graphql(
            """
            mutation Activate($data: ActivateWorkspaceInput!) {
              activateWorkspace(data: $data) {
                id
                activationStatus
              }
            }
            """,
            {"data": {}},
            bearer=self.access_token,
        )
        if not isinstance(activation.get("activateWorkspace"), dict):
            raise SeedError("Twenty workspace activation missing")
        self.access_token = self.exchange_login_token(self.credentials_login_token())

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: JsonObject | None = None,
    ) -> httpx.Response:
        if self.access_token is None:
            raise SeedError("Twenty client is not authenticated")
        return self.client.request(
            method,
            f"{self.base_url}{path}",
            headers={"Authorization": f"Bearer {self.access_token}"},
            json=json_body,
        )

    @staticmethod
    def response_data(response: httpx.Response) -> JsonObject:
        if response.is_error:
            try:
                error_payload = response.json()
            except ValueError:
                error_payload = response.text[:500]
            raise SeedError(
                f"Twenty Data API HTTP {response.status_code}: {error_payload}"
            )
        payload = response.json()
        if not isinstance(payload, dict):
            raise SeedError("Twenty Data API returned no JSON object")
        data = payload.get("data", payload)
        if not isinstance(data, dict):
            raise SeedError("Twenty Data API returned no object in data")
        if len(data) == 1:
            nested = next(iter(data.values()))
            if isinstance(nested, dict):
                return nested
        return data

    def get_record(self, collection: str, record_id: str) -> JsonObject | None:
        response = self.request("GET", f"/rest/{collection}/{record_id}")
        if response.status_code == 404:
            return None
        return self.response_data(response)

    def upsert(self, collection: str, record_id: str, fields: JsonObject) -> None:
        current = self.get_record(collection, record_id)
        if current is None:
            response = self.request(
                "POST",
                f"/rest/{collection}",
                json_body={"id": record_id, **fields},
            )
        else:
            response = self.request(
                "PATCH",
                f"/rest/{collection}/{record_id}",
                json_body=fields,
            )
        self.response_data(response)

    def wait_for_data_api(self) -> None:
        deadline = time.monotonic() + 120
        while True:
            response = self.request("GET", "/rest/companies?limit=1")
            if response.status_code == 200:
                return
            if response.status_code not in {400, 500, 502, 503, 504}:
                self.response_data(response)
            if time.monotonic() >= deadline:
                raise SeedError("Twenty Data API did not become ready in time")
            time.sleep(1)


def company_fields(company: JsonObject) -> JsonObject:
    return {
        "name": company["name"],
        "address": {
            "addressCity": company["city"],
            "addressPostcode": company["postalCode"],
        },
    }


def person_fields(person: JsonObject) -> JsonObject:
    return {
        "name": {
            "firstName": person["givenName"],
            "lastName": person["familyName"],
        },
        "emails": {
            "primaryEmail": person["email"],
            "additionalEmails": [],
        },
        "companyId": person["companyId"],
    }


def seed_twenty(client: TwentyClient, dataset: JsonObject) -> None:
    client.authenticate()
    client.wait_for_data_api()
    for company in dataset["companies"]:
        client.upsert("companies", str(company["id"]), company_fields(company))
    for person in dataset["persons"]:
        client.upsert("people", str(person["id"]), person_fields(person))


def normalize_company(record: JsonObject) -> JsonObject:
    address = record.get("address")
    if not isinstance(address, dict):
        address = {}
    return {
        "id": record.get("id"),
        "name": record.get("name"),
        "postalCode": address.get("addressPostcode"),
        "city": address.get("addressCity"),
    }


def normalize_person(record: JsonObject) -> JsonObject:
    name = record.get("name")
    emails = record.get("emails")
    if not isinstance(name, dict):
        name = {}
    if not isinstance(emails, dict):
        emails = {}
    return {
        "id": record.get("id"),
        "givenName": name.get("firstName"),
        "familyName": name.get("lastName"),
        "email": emails.get("primaryEmail"),
        "companyId": record.get("companyId"),
    }


def snapshot_twenty(client: TwentyClient, dataset: JsonObject) -> JsonObject:
    client.authenticate()
    client.wait_for_data_api()
    companies: list[JsonObject] = []
    people: list[JsonObject] = []
    for expected in dataset["companies"]:
        record = client.get_record("companies", str(expected["id"]))
        companies.append(
            {"id": expected["id"], "missing": True}
            if record is None
            else normalize_company(record)
        )
    for expected in dataset["persons"]:
        record = client.get_record("people", str(expected["id"]))
        people.append(
            {"id": expected["id"], "missing": True}
            if record is None
            else normalize_person(record)
        )
    return {
        "companies": sorted(companies, key=lambda item: str(item["id"])),
        "people": sorted(people, key=lambda item: str(item["id"])),
    }


def expected_twenty(dataset: JsonObject) -> JsonObject:
    companies = [
        {
            "id": company["id"],
            "name": company["name"],
            "postalCode": company["postalCode"],
            "city": company["city"],
        }
        for company in dataset["companies"]
    ]
    people = [
        {
            "id": person["id"],
            "givenName": person["givenName"],
            "familyName": person["familyName"],
            "email": person["email"],
            "companyId": person["companyId"],
        }
        for person in dataset["persons"]
    ]
    return {
        "companies": sorted(companies, key=lambda item: str(item["id"])),
        "people": sorted(people, key=lambda item: str(item["id"])),
    }


def s3_client() -> Any:
    return boto3.client(
        "s3",
        endpoint_url=require_env("RUSTFS_ENDPOINT_URL"),
        aws_access_key_id=require_env("RUSTFS_ACCESS_KEY"),
        aws_secret_access_key=require_env("RUSTFS_SECRET_KEY"),
        region_name="us-east-1",
    )


def ensure_bucket(client: Any, bucket: str) -> None:
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError as error:
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status != 404:
            raise
        client.create_bucket(Bucket=bucket)
    client.put_bucket_versioning(
        Bucket=bucket,
        VersioningConfiguration={"Status": "Enabled"},
    )
    if client.get_bucket_versioning(Bucket=bucket).get("Status") != "Enabled":
        raise SeedError("S3 bucket does not confirm active versioning")


def load_pdf(path: Path) -> tuple[bytes, str]:
    content = path.read_bytes()
    if (
        len(content) < 1_000
        or not content.startswith(b"%PDF-")
        or b"%%EOF" not in content[-1_024:]
    ):
        raise SeedError(f"Typst artifact is not a complete PDF: {path}")
    return content, hashlib.sha256(content).hexdigest()


def pdf_manifest(dataset: JsonObject, pdf_directory: Path) -> list[JsonObject]:
    manifest: list[JsonObject] = []
    for invoice in dataset["invoices"]:
        number = str(invoice["number"])
        path = pdf_directory / f"{number}.pdf"
        content, digest = load_pdf(path)
        manifest.append(
            {
                "invoiceId": invoice["id"],
                "invoiceNumber": number,
                "objectKey": f"{OBJECT_PREFIX}{number}.pdf",
                "sha256": digest,
                "size": len(content),
            }
        )
    return sorted(manifest, key=lambda item: str(item["invoiceId"]))


def seed_rustfs(dataset: JsonObject, pdf_directory: Path) -> list[JsonObject]:
    client = s3_client()
    bucket = require_env("RUSTFS_BUCKET")
    ensure_bucket(client, bucket)
    manifest = pdf_manifest(dataset, pdf_directory)
    expected_keys = {str(item["objectKey"]) for item in manifest}
    listed = client.list_objects_v2(Bucket=bucket, Prefix=OBJECT_PREFIX)
    for item in listed.get("Contents", []):
        key = item.get("Key")
        if isinstance(key, str) and key not in expected_keys:
            client.delete_object(Bucket=bucket, Key=key)
    for item in manifest:
        content = (pdf_directory / f"{item['invoiceNumber']}.pdf").read_bytes()
        metadata = {
            "sha256": item["sha256"],
            "dataset-version": DATASET_VERSION,
            "invoice-id": item["invoiceId"],
            "invoice-number": item["invoiceNumber"],
        }
        response: JsonObject | None = None
        try:
            existing = client.get_object(Bucket=bucket, Key=item["objectKey"])
        except ClientError as error:
            status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status != 404:
                raise
        else:
            existing_content = existing["Body"].read()
            if (
                existing_content == content
                and existing.get("ContentType") == "application/pdf"
                and existing.get("Metadata") == metadata
            ):
                response = existing
        if response is None:
            response = client.put_object(
                Bucket=bucket,
                Key=item["objectKey"],
                Body=content,
                ContentType="application/pdf",
                Metadata=metadata,
            )
        version_id = response.get("VersionId")
        if not isinstance(version_id, str) or version_id in {"", "null"}:
            raise SeedError("RustFS returned no immutable version ID")
        item["storageVersionId"] = version_id
    return manifest


def snapshot_rustfs(dataset: JsonObject) -> JsonObject:
    client = s3_client()
    bucket = require_env("RUSTFS_BUCKET")
    objects: list[JsonObject] = []
    for invoice in dataset["invoices"]:
        key = f"{OBJECT_PREFIX}{invoice['number']}.pdf"
        try:
            response = client.get_object(Bucket=bucket, Key=key)
        except ClientError as error:
            status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status == 404:
                objects.append({"objectKey": key, "missing": True})
                continue
            raise
        content = response["Body"].read()
        metadata = response.get("Metadata", {})
        objects.append(
            {
                "invoiceId": invoice["id"],
                "invoiceNumber": invoice["number"],
                "objectKey": key,
                "sha256": hashlib.sha256(content).hexdigest(),
                "storedSha256": metadata.get("sha256"),
                "contentType": response.get("ContentType"),
                "storageVersionId": response.get("VersionId"),
                "size": len(content),
                "isPdf": content.startswith(b"%PDF-") and b"%%EOF" in content[-1_024:],
            }
        )
    return {"objects": sorted(objects, key=lambda item: str(item["objectKey"]))}


# The active golden action runs around the day it is seeded: period from
# 60 days before to 75 days after that day, published from two months before
# the start until the day after the end (the shape of the dataset's
# 2026-07-01 / 2026-09-01 / 2026-11-15 / 2026-11-16 values). Fixed dates
# would close the public order page on 2026-11-16 and refuse every new
# delivery window or invoice service date after the period. Other actions
# (archived, draft) keep the dataset's dates.
ACTIVE_PERIOD_BEFORE = timedelta(days=60)
ACTIVE_PERIOD_AFTER = timedelta(days=75)
ACTIVE_PUBLICATION_LEAD = timedelta(days=62)


def action_schedule(
    action: JsonObject, *, today: date
) -> tuple[date, date, datetime | None, datetime | None]:
    """Period and publication window the seed writes for one action."""

    if action["status"] != "ACTIVE":
        return (
            date.fromisoformat(str(action["startsOn"])),
            date.fromisoformat(str(action["endsOn"])),
            (
                datetime.fromisoformat(str(action["publicationStartsAt"]))
                if action["publicationStartsAt"] is not None
                else None
            ),
            (
                datetime.fromisoformat(str(action["publicationEndsAt"]))
                if action["publicationEndsAt"] is not None
                else None
            ),
        )
    starts_on = today - ACTIVE_PERIOD_BEFORE
    ends_on = today + ACTIVE_PERIOD_AFTER
    midnight = datetime.min.time()
    return (
        starts_on,
        ends_on,
        datetime.combine(
            starts_on - ACTIVE_PUBLICATION_LEAD, midnight, INSTALLATION_TIME_ZONE
        ),
        datetime.combine(ends_on + timedelta(days=1), midnight, INSTALLATION_TIME_ZONE),
    )


def offer_window(
    offer: JsonObject, action: JsonObject, *, today: date
) -> tuple[datetime, datetime]:
    """Availability window the seed writes for one offer.

    Offers of the active action keep their dataset offsets to the action's
    publication window (2026-07-01 / 2026-11-16 in the dataset) and move with
    the seeded publication window, so they stay orderable on any seed day.
    """

    available_from = datetime.fromisoformat(str(offer["availableFrom"]))
    available_until = datetime.fromisoformat(str(offer["availableUntil"]))
    if action["status"] != "ACTIVE":
        return available_from, available_until
    _, _, seeded_start, seeded_end = action_schedule(action, today=today)
    dataset_start = datetime.fromisoformat(str(action["publicationStartsAt"]))
    dataset_end = datetime.fromisoformat(str(action["publicationEndsAt"]))
    if seeded_start is None or seeded_end is None:
        raise SeedError("active action without publication window")
    return (
        seeded_start + (available_from - dataset_start),
        seeded_end + (available_until - dataset_end),
    )


def seed_today() -> date:
    return local_day(datetime.now(timezone.utc))


async def clear_donations(connection: asyncpg.Connection[Any]) -> None:
    """Removes every donation of the installation with what hangs on it.

    A donation points at the legal configuration version that named its
    receiving body. The seed replaces that version, so the donations recorded
    against it go as well, in every action, and the numbers of the donation
    series start again.
    """

    documents = [
        row["id"]
        for row in await connection.fetch(
            "SELECT id FROM generated_document WHERE donation_id IS NOT NULL"
        )
    ]
    delivery_events = [
        row["outbox_event_id"]
        for row in await connection.fetch(
            "SELECT outbox_event_id FROM invoice_delivery WHERE donation_id IS NOT NULL"
        )
    ]
    await connection.execute(
        "DELETE FROM mail_delivery WHERE outbox_event_id = ANY($1::uuid[])",
        delivery_events,
    )
    await connection.execute(
        "DELETE FROM invoice_delivery WHERE donation_id IS NOT NULL"
    )
    await connection.execute(
        "DELETE FROM outbox_event WHERE id = ANY($1::uuid[])", delivery_events
    )
    await connection.execute(
        """
        DELETE FROM outbox_event
        WHERE aggregate_type = 'generated_document'
          AND aggregate_id = ANY($1::uuid[])
        """,
        documents,
    )
    await connection.execute(
        "DELETE FROM generated_document WHERE donation_id IS NOT NULL"
    )
    await connection.execute("DELETE FROM donation_receipt")
    await connection.execute("DELETE FROM donation")
    await connection.execute(
        "DELETE FROM document_series WHERE kind IN ('donation', 'donation_receipt')"
    )


async def seed_identity(
    connection: asyncpg.Connection[Any],
    dataset: JsonObject,
) -> None:
    action_status = {
        "DRAFT": "draft",
        "SCHEDULED": "scheduled",
        "ACTIVE": "active",
        "COMPLETED": "completed",
        "ARCHIVED": "archived",
    }
    account_status = {
        "INVITED": "invited",
        "ACTIVE": "active",
        "LOCKED": "suspended",
        "ARCHIVED": "archived",
    }
    membership_role = {
        "CHARITY_ADMIN": "charity_admin",
        "ACQUIRER": "acquirer",
        "FINANCE": "finance_reader",
        "DRIVER": "driver",
    }

    today = seed_today()
    for action in dataset["actions"]:
        starts_on, ends_on, publication_starts_at, publication_ends_at = (
            action_schedule(action, today=today)
        )
        goal_value = Decimal(int(action["goalAmountCents"])) / Decimal(100)
        actual_value = Decimal(int(action["actualAmountCents"])) / Decimal(100)
        await connection.execute(
            """
            INSERT INTO charity_action (
                id,
                carrier_name,
                name,
                purpose,
                status,
                starts_on,
                ends_on,
                publication_starts_at,
                publication_ends_at,
                archive_slug,
                goal_value,
                actual_value,
                goal_unit,
                currency
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, $7,
                $8, $9, $10, $11, $12, $13, $14
            )
            ON CONFLICT (id) DO UPDATE
            SET carrier_name = EXCLUDED.carrier_name,
                name = EXCLUDED.name,
                purpose = EXCLUDED.purpose,
                status = EXCLUDED.status,
                starts_on = EXCLUDED.starts_on,
                ends_on = EXCLUDED.ends_on,
                publication_starts_at = EXCLUDED.publication_starts_at,
                publication_ends_at = EXCLUDED.publication_ends_at,
                archive_slug = EXCLUDED.archive_slug,
                goal_value = EXCLUDED.goal_value,
                actual_value = EXCLUDED.actual_value,
                goal_unit = EXCLUDED.goal_unit,
                currency = EXCLUDED.currency,
                updated_at = CURRENT_TIMESTAMP
            """,
            action["id"],
            "Lions Club LeonAid Golden",
            action["name"],
            f"Synthetische Golden-Data-Aktion {action['kind']}",
            action_status[str(action["status"])],
            starts_on,
            ends_on,
            publication_starts_at,
            publication_ends_at,
            action["archiveSlug"],
            goal_value,
            actual_value,
            action["goalUnit"],
            action["currency"],
        )
    # Older schema revisions (seeded by migration proofs) have no theme column.
    if await connection.fetchval(
        """
        SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'charity_action'
              AND column_name = 'presentation_theme'
        )
        """
    ):
        # The golden campaign kind doubles as its public presentation theme.
        await connection.executemany(
            "UPDATE charity_action SET presentation_theme = $2 WHERE id = $1",
            [
                (action["id"], str(action["kind"]).lower().replace("_", "-"))
                for action in dataset["actions"]
            ],
        )

    golden_action_ids = [action["id"] for action in dataset["actions"]]
    await connection.execute(
        "DELETE FROM charity_action_capability WHERE action_id = ANY($1::uuid[])",
        golden_action_ids,
    )
    for action in dataset["actions"]:
        await connection.executemany(
            """
            INSERT INTO charity_action_capability (action_id, capability)
            VALUES ($1, $2)
            """,
            [(action["id"], capability) for capability in action["capabilities"]],
        )

    await connection.execute(
        "DELETE FROM beneficiary WHERE action_id = ANY($1::uuid[])",
        golden_action_ids,
    )
    beneficiary_groups: dict[str, list[JsonObject]] = {}
    for beneficiary in dataset["beneficiaries"]:
        beneficiary_groups.setdefault(str(beneficiary["actionId"]), []).append(
            beneficiary
        )
    for action_id, beneficiaries in beneficiary_groups.items():
        await connection.executemany(
            """
            INSERT INTO beneficiary (
                id, action_id, organization_name, public_description, sort_order
            )
            VALUES ($1, $2, $3, $4, $5)
            """,
            [
                (
                    beneficiary["id"],
                    action_id,
                    beneficiary["name"],
                    beneficiary["description"],
                    index,
                )
                for index, beneficiary in enumerate(beneficiaries)
            ],
        )

    for user in dataset["users"]:
        await connection.execute(
            """
            INSERT INTO user_account (id, email, display_name, status)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (id) DO UPDATE
            SET display_name = EXCLUDED.display_name,
                status = EXCLUDED.status,
                updated_at = CURRENT_TIMESTAMP
            """,
            user["id"],
            str(user["email"]).casefold(),
            f"{user['givenName']} {user['familyName']}",
            account_status[str(user["status"])],
        )

    golden_user_ids = [user["id"] for user in dataset["users"]]
    await connection.execute(
        "DELETE FROM user_global_role WHERE user_id = ANY($1::uuid[])",
        golden_user_ids,
    )
    # A user's primary role is global for these; action roles come from the
    # memberships, so one person can hold a global role and action roles.
    global_role = {
        "SYSTEM_ADMIN": "system_admin",
        "FINANCE_MANAGER": "finance_manager",
        "PRIVACY_OFFICER": "privacy_officer",
    }
    for user in dataset["users"]:
        if user["role"] in global_role:
            await connection.execute(
                """
                INSERT INTO user_global_role (user_id, role)
                VALUES ($1, $2)
                """,
                user["id"],
                global_role[str(user["role"])],
            )

    await connection.execute(
        """
        UPDATE legal_configuration_state
        SET revision = 1,
            draft_version_id = NULL,
            active_version_id = NULL,
            updated_by_user_id = NULL,
            updated_at = CURRENT_TIMESTAMP
        """
    )
    await connection.execute(
        """
        UPDATE invoice_profile
        SET legal_configuration_version_id = NULL
        WHERE legal_configuration_version_id IS NOT NULL
        """
    )
    await clear_donations(connection)
    await connection.execute("DELETE FROM legal_configuration_approval")
    await connection.execute("DELETE FROM legal_configuration_version")
    await connection.execute(
        "DELETE FROM audit_event WHERE entity_type = 'legal_configuration'"
    )
    await connection.execute(
        """
        INSERT INTO legal_configuration_version (
            id, version, legal_name, street_line_1, postal_code,
            city, country_code, tax_identifier, issuer_email,
            bank_account_holder, iban, bic, tax_treatment,
            tax_rate_basis_points, tax_note, number_prefix,
            number_width, payment_terms_days,
            public_order_legal_basis, public_order_notice_text,
            consent_text_version, privacy_contact_email,
            invoice_retention_days, commitment_retention_days,
            contact_retention_days, consent_evidence_retention_days,
            audit_retention_days, e_invoice_decision,
            tax_evidence_id, privacy_evidence_id,
            e_invoice_evidence_id, created_by_user_id, created_at,
            imprint_representatives, imprint_phone,
            imprint_register_court, imprint_register_number,
            imprint_content_responsible_name,
            imprint_content_responsible_address,
            privacy_policy_text, member_privacy_notice_text, legal_form,
            donations
        )
        VALUES (
            $1, 1, 'Lions Hilfswerk LeonAid Golden e.V.', 'Clubweg 1',
            '86150', 'Augsburg', 'DE', '103/999/99999',
            'finanzen@leonaid.invalid',
            'Lions Hilfswerk LeonAid Golden e.V.',
            'DE89370400440532013000', 'COBADEFFXXX',
            'small_business', 0,
            'Gemäß § 19 UStG wird keine Umsatzsteuer berechnet.',
            'KT26-', 4, 14,
            'Vertragserfüllung für die öffentliche Golden-Bestellung.',
            'Wir verarbeiten Ihre Angaben ausschließlich zur Durchführung, '
            'Abrechnung und Zustellung Ihrer Krapfentaxi-Bestellung.',
            'public-order-golden-v1', 'datenschutz@leonaid.invalid',
            3650, 3650, 730, 3650, 3650, 'not_required',
            'STEUER-GOLDEN-V1', 'DATENSCHUTZ-GOLDEN-V1',
            'ERECHNUNG-GOLDEN-V1', $2, $3,
            'Vorstand: Paula Golden (Präsidentin), Simone System '
            '(Schatzmeisterin)',
            '+49 30 23125 044',
            'Amtsgericht Augsburg', 'VR 0044',
            'Paula Golden', 'Clubweg 1, 86150 Augsburg',
            $4, $5, 'registered_association', $6::jsonb
        )
        """,
        GOLDEN_LEGAL_CONFIGURATION_ID,
        UUID("10000000-0000-4000-8000-000000000001"),
        GOLDEN_COMMITMENT_CREATED_AT,
        GOLDEN_PRIVACY_POLICY,
        GOLDEN_MEMBER_PRIVACY_NOTICE,
        json.dumps(GOLDEN_RECEIVING_BODY, ensure_ascii=False),
    )
    await connection.execute(
        """
        INSERT INTO legal_configuration_approval (
            version_id, approved_by_user_id, evidence_id, approved_at
        )
        VALUES ($1, $2, 'FREIGABE-GOLDEN-V1', $3)
        """,
        GOLDEN_LEGAL_CONFIGURATION_ID,
        UUID("10000000-0000-4000-8000-000000000002"),
        GOLDEN_COMMITMENT_CREATED_AT,
    )
    await connection.execute(
        """
        UPDATE legal_configuration_state
        SET revision = 3,
            draft_version_id = NULL,
            active_version_id = $1,
            updated_by_user_id = $2,
            updated_at = $3
        """,
        GOLDEN_LEGAL_CONFIGURATION_ID,
        UUID("10000000-0000-4000-8000-000000000001"),
        GOLDEN_COMMITMENT_CREATED_AT,
    )

    golden_feature_flag_ids = [
        feature_flag["id"] for feature_flag in dataset["featureFlags"]
    ]
    await connection.execute(
        """
        DELETE FROM audit_event
        WHERE entity_type = 'feature_flag'
          AND entity_id = ANY($1::uuid[])
        """,
        golden_feature_flag_ids,
    )
    for feature_flag in dataset["featureFlags"]:
        await connection.execute(
            """
            INSERT INTO feature_flag (
                id, key, enabled, revision,
                updated_by_user_id, updated_at
            )
            VALUES ($1, $2, $3, $4, NULL, CURRENT_TIMESTAMP)
            ON CONFLICT (id) DO UPDATE
            SET key = EXCLUDED.key,
                enabled = EXCLUDED.enabled,
                revision = EXCLUDED.revision,
                updated_by_user_id = NULL,
                updated_at = CURRENT_TIMESTAMP
            """,
            feature_flag["id"],
            feature_flag["key"],
            feature_flag["enabled"],
            feature_flag["revision"],
        )

    golden_membership_ids = [
        membership["id"] for membership in dataset["actionMemberships"]
    ]
    await connection.execute(
        "DELETE FROM action_membership WHERE id = ANY($1::uuid[])",
        golden_membership_ids,
    )
    for membership in dataset["actionMemberships"]:
        await connection.execute(
            """
            INSERT INTO action_membership (id, action_id, user_id, role)
            VALUES ($1, $2, $3, $4)
            """,
            membership["id"],
            membership["actionId"],
            membership["userId"],
            membership_role[str(membership["role"])],
        )

    await connection.execute(
        "DELETE FROM public_action_alias WHERE action_id = ANY($1::uuid[])",
        golden_action_ids,
    )
    for action in dataset["actions"]:
        if action["publicAlias"] is not None:
            await connection.execute(
                """
                INSERT INTO public_action_alias (alias, action_id)
                VALUES ($1, $2)
                ON CONFLICT (alias) DO UPDATE
                SET action_id = EXCLUDED.action_id,
                    switched_at = CURRENT_TIMESTAMP
                """,
                action["publicAlias"],
                action["id"],
            )

    current_action = next(
        action
        for action in dataset["actions"]
        if action["publicAlias"] == "krapfentaxi"
    )
    current_action_id = str(current_action["id"])
    form_id = uuid5(PUBLIC_ORDER_NAMESPACE, f"{current_action_id}:order-form")
    await connection.execute(
        "DELETE FROM order_form_configuration WHERE action_id = $1",
        current_action_id,
    )
    await connection.execute(
        "DELETE FROM action_template_snapshot WHERE action_id = $1",
        current_action_id,
    )
    snapshot = {
        "capabilities": current_action["capabilities"],
        "offerings": [
            {
                "code": "krapfenbox-24",
                "name": "Krapfenbox",
                "status": "active",
                "unit": "box",
                "piecesPerUnit": 24,
                "unitPriceMinor": 3600,
                "currency": "EUR",
            }
        ],
        "orderForm": {
            "formKey": "sponsor-bestellung",
            "title": "Krapfenboxen bestellen",
            "introduction": (
                "Bestellen Sie Krapfenboxen und unterstützen Sie die "
                "Begünstigten dieser Charity-Aktion."
            ),
            "submitLabel": "Bestellung verbindlich absenden",
            "requireCompanyName": False,
            "requireContactName": True,
            "requireEmail": True,
            "requirePhone": False,
            "requireDeliveryAddress": True,
            "requireBillingAddress": True,
            "allowMessage": True,
            # The dev tenant offers the extra donation (ADR-0016): the action
            # takes donations and the receiving body is configured.
            "allowDonation": "donations" in current_action["capabilities"],
        },
    }
    await connection.execute(
        """
        INSERT INTO action_template_snapshot (
            action_id, template_key, template_version, display_name,
            copied_from_action_id, configuration
        )
        VALUES ($1, 'krapfentaxi', 2, 'Krapfentaxi', NULL, $2::jsonb)
        """,
        current_action_id,
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
    )
    form = snapshot["orderForm"]
    assert isinstance(form, dict)
    await connection.execute(
        """
        INSERT INTO order_form_configuration (
            id, action_id, form_key, status, title, introduction,
            submit_label, require_company_name, require_contact_name,
            require_email, require_phone, require_delivery_address,
            require_billing_address, allow_message, allow_donation
        )
        VALUES (
            $1, $2, $3, 'active', $4, $5, $6,
            $7, $8, $9, $10, $11, $12, $13, $14
        )
        """,
        form_id,
        current_action_id,
        form["formKey"],
        form["title"],
        form["introduction"],
        form["submitLabel"],
        form["requireCompanyName"],
        form["requireContactName"],
        form["requireEmail"],
        form["requirePhone"],
        form["requireDeliveryAddress"],
        form["requireBillingAddress"],
        form["allowMessage"],
        form["allowDonation"],
    )


async def seed_operational_golden(
    connection: asyncpg.Connection[Any],
    dataset: JsonObject,
    documents: list[JsonObject],
) -> None:
    assignment_ids = [item["id"] for item in dataset["assignments"]]
    activity_ids = [item["id"] for item in dataset["activities"]]
    commitment_ids = [item["id"] for item in dataset["commitments"]]
    golden_action_ids = [item["id"] for item in dataset["actions"]]
    invoice_ids = await connection.fetch(
        "SELECT id FROM invoice WHERE action_id = ANY($1::uuid[])",
        golden_action_ids,
    )
    scoped_invoice_ids = [row["id"] for row in invoice_ids]
    document_ids = await connection.fetch(
        "SELECT id FROM generated_document WHERE invoice_id = ANY($1::uuid[])",
        scoped_invoice_ids,
    )
    scoped_document_ids = [row["id"] for row in document_ids]
    delivery_outbox_ids = await connection.fetch(
        """
        SELECT outbox_event_id
        FROM invoice_delivery
        WHERE invoice_id = ANY($1::uuid[])
        """,
        scoped_invoice_ids,
    )
    scoped_delivery_outbox_ids = [row["outbox_event_id"] for row in delivery_outbox_ids]
    privacy_emails = [str(item["email"]) for item in dataset["privacyRecords"]]
    privacy_hashes = [
        hashlib.sha256(f"leonaid-privacy-subject:v1:{email}".encode()).hexdigest()
        for email in privacy_emails
    ]

    await connection.execute(
        "DELETE FROM mail_delivery WHERE outbox_event_id = ANY($1::uuid[])",
        scoped_delivery_outbox_ids,
    )
    await connection.execute(
        "DELETE FROM invoice_delivery WHERE invoice_id = ANY($1::uuid[])",
        scoped_invoice_ids,
    )
    await connection.execute(
        "DELETE FROM outbox_event WHERE id = ANY($1::uuid[])",
        scoped_delivery_outbox_ids,
    )
    await connection.execute(
        "DELETE FROM payment_reversal WHERE invoice_id = ANY($1::uuid[])",
        scoped_invoice_ids,
    )
    await connection.execute(
        "DELETE FROM payment_record WHERE invoice_id = ANY($1::uuid[])",
        scoped_invoice_ids,
    )
    await connection.execute(
        "DELETE FROM invoice_cancellation WHERE invoice_id = ANY($1::uuid[])",
        scoped_invoice_ids,
    )
    await connection.execute(
        """
        DELETE FROM outbox_event
        WHERE aggregate_type = 'generated_document'
          AND aggregate_id = ANY($1::uuid[])
        """,
        scoped_document_ids,
    )
    await connection.execute(
        "DELETE FROM generated_document WHERE invoice_id = ANY($1::uuid[])",
        scoped_invoice_ids,
    )
    await connection.execute(
        "DELETE FROM invoice WHERE id = ANY($1::uuid[])",
        scoped_invoice_ids,
    )
    await connection.execute(
        "DELETE FROM acquisition_activity WHERE id = ANY($1::uuid[])",
        activity_ids,
    )
    await connection.execute(
        "DELETE FROM suppression_entry WHERE normalized_recipient = ANY($1::text[])",
        privacy_emails,
    )
    await connection.execute(
        "DELETE FROM privacy_erasure_case WHERE subject_hash = ANY($1::text[])",
        privacy_hashes,
    )
    await connection.execute(
        "DELETE FROM consent_record WHERE action_id = ANY($1::uuid[])",
        golden_action_ids,
    )
    await connection.execute(
        "DELETE FROM commitment WHERE id = ANY($1::uuid[])",
        commitment_ids,
    )
    await connection.execute(
        "DELETE FROM acquisition_assignment WHERE id = ANY($1::uuid[])",
        assignment_ids,
    )
    await connection.execute(
        "DELETE FROM invoice_profile WHERE action_id = ANY($1::uuid[])",
        golden_action_ids,
    )

    actions_by_id = {str(action["id"]): action for action in dataset["actions"]}
    today = seed_today()
    for offer in dataset["offers"]:
        available_from, available_until = offer_window(
            offer, actions_by_id[str(offer["actionId"])], today=today
        )
        await connection.execute(
            """
            INSERT INTO offering (
                id, action_id, code, name, status, unit,
                allowed_quantity_units, pieces_per_unit,
                unit_price_minor, currency,
                available_from, available_until
            )
            VALUES (
                $1, $2, $3, $4, $5, $6,
                $7::text[], $8, $9, $10, $11, $12
            )
            ON CONFLICT (id) DO UPDATE
            SET code = EXCLUDED.code,
                name = EXCLUDED.name,
                status = EXCLUDED.status,
                unit = EXCLUDED.unit,
                allowed_quantity_units = EXCLUDED.allowed_quantity_units,
                pieces_per_unit = EXCLUDED.pieces_per_unit,
                unit_price_minor = EXCLUDED.unit_price_minor,
                currency = EXCLUDED.currency,
                available_from = EXCLUDED.available_from,
                available_until = EXCLUDED.available_until,
                updated_at = CURRENT_TIMESTAMP
            """,
            offer["id"],
            offer["actionId"],
            offer["code"],
            offer["name"],
            "active" if offer["active"] else "inactive",
            str(offer["unit"]).casefold(),
            [str(value).casefold() for value in offer["allowedQuantityUnits"]],
            offer["piecesPerUnit"],
            offer["unitPriceCents"],
            offer["currency"],
            available_from,
            available_until,
        )

    assignment_lookup: dict[tuple[str, str, str], str] = {}
    for assignment in dataset["assignments"]:
        party_id = str(assignment["companyId"] or assignment["personId"])
        assignment_lookup[
            (
                str(assignment["actionId"]),
                party_id,
                str(assignment["acquirerId"]),
            )
        ] = str(assignment["id"])
        await connection.execute(
            """
            INSERT INTO acquisition_assignment (
                id,
                action_id,
                twenty_company_id,
                twenty_person_id,
                acquirer_user_id,
                status,
                priority
            )
            VALUES ($1, $2, $3, $4, $5, 'open', 0)
            """,
            assignment["id"],
            assignment["actionId"],
            assignment["companyId"],
            assignment["personId"],
            assignment["acquirerId"],
        )
        await connection.execute(
            """
            INSERT INTO acquisition_assignment_history (
                id,
                assignment_id,
                changed_by_user_id,
                previous_state,
                new_state,
                changed_at
            )
            VALUES ($1, $2, $3, '{}'::jsonb, $4::jsonb, $5)
            """,
            uuid5(
                ASSIGNMENT_HISTORY_NAMESPACE,
                f"golden-assignment:{assignment['id']}:initial",
            ),
            assignment["id"],
            assignment["acquirerId"],
            json.dumps(
                {
                    "status": "open",
                    "priority": 0,
                    "nextAction": None,
                    "dueAt": None,
                    "acquirerUserId": assignment["acquirerId"],
                },
                separators=(",", ":"),
            ),
            GOLDEN_ASSIGNMENT_CHANGED_AT,
        )

    offers = {str(item["id"]): item for item in dataset["offers"]}
    companies = {str(item["id"]): item for item in dataset["companies"]}
    persons = {str(item["id"]): item for item in dataset["persons"]}
    # The sponsor search index of the seeded assignments, as the worker's
    # sync would write it from the same Twenty records: name and city only.
    for assignment in dataset["assignments"]:
        party = companies.get(str(assignment["companyId"]))
        if party is not None:
            kind, name, city = "company", str(party["name"]), party["city"]
        else:
            party = persons[str(assignment["personId"])]
            kind = "person"
            name, city = f"{party['givenName']} {party['familyName']}", None
        await connection.execute(
            """
            INSERT INTO sponsor_search_entry (
                party_kind, twenty_id, display_name, city, synced_at
            )
            VALUES ($1, $2, $3, $4, CURRENT_TIMESTAMP)
            ON CONFLICT (party_kind, twenty_id) DO UPDATE
            SET display_name = EXCLUDED.display_name,
                city = EXCLUDED.city,
                synced_at = EXCLUDED.synced_at,
                erased_at = NULL
            """,
            kind,
            party["id"],
            name,
            city,
        )
    people_by_company: dict[str, list[JsonObject]] = {}
    for person in dataset["persons"]:
        company_id = person.get("companyId")
        if company_id is not None:
            people_by_company.setdefault(str(company_id), []).append(person)
    invoices_by_commitment = {
        str(item["commitmentId"]): item for item in dataset["invoices"]
    }
    source = {
        "ACQUISITION": "acquisition",
        "PUBLIC_FORM": "public_form",
        "ADMIN": "admin",
    }
    commitment_status = {
        "DRAFT": "draft",
        "REVIEW_READY": "review_ready",
        "PUBLIC_RECEIVED": "review_ready",
        "INVOICED": "invoiced",
    }
    commitments_by_id: dict[str, JsonObject] = {}
    for commitment_index, commitment in enumerate(dataset["commitments"]):
        commitments_by_id[str(commitment["id"])] = commitment
        total_minor = sum(
            int(line["quantity"]) * int(offers[str(line["offerId"])]["unitPriceCents"])
            for line in commitment["lines"]
        )
        invoice = invoices_by_commitment.get(str(commitment["id"]))
        company_id = commitment["companyId"]
        person_id = commitment["personId"]
        if company_id is not None:
            company = companies[str(company_id)]
            company_people = people_by_company.get(str(company_id), [])
            buyer_email = str(company_people[0]["email"]) if company_people else None
            customer_snapshot = {
                "partyKind": "company",
                "twentyId": str(company_id),
                "displayName": str(company["name"]),
                "email": buyer_email,
            }
        else:
            person = persons[str(person_id)]
            buyer_email = str(person["email"])
            customer_snapshot = {
                "partyKind": "person",
                "twentyId": str(person_id),
                "displayName": (
                    f"{person['givenName']} {person['familyName']}".strip()
                ),
                "email": buyer_email,
            }
        invoice_address = commitment.get("invoiceAddress")
        if isinstance(invoice_address, dict):
            address = invoice_address
            recipient_snapshot = {
                "recipientName": address["recipient"],
                "streetLine1": address["street"],
                "postalCode": address["postalCode"],
                "city": address["city"],
                "countryCode": address["country"],
                "email": buyer_email,
            }
        elif invoice is not None:
            address = invoice["addressSnapshot"]
            recipient_snapshot = {
                "recipientName": address["recipient"],
                "streetLine1": address["street"],
                "postalCode": address["postalCode"],
                "city": address["city"],
                "countryCode": address["country"],
                "email": buyer_email,
            }
        else:
            recipient_snapshot = None
        delivery = commitment.get("deliveryAddress")
        delivery_snapshot = (
            {
                "recipientName": delivery["recipient"],
                "streetLine1": delivery["street"],
                "postalCode": delivery["postalCode"],
                "city": delivery["city"],
                "countryCode": delivery["country"],
            }
            if isinstance(delivery, dict)
            else None
        )
        # Every order has an order number (migration 0063). The golden
        # public order keeps the long number of its time; orders that
        # members entered get the short one of today.
        public_reference = (
            f"LA-{str(commitment['id']).replace('-', '').upper()}"
            if source[str(commitment["source"])] == "public_form"
            else order_number(UUID(str(commitment["id"])))
        )
        created_at = GOLDEN_COMMITMENT_CREATED_AT + timedelta(minutes=commitment_index)
        await connection.execute(
            """
            INSERT INTO commitment (
                id,
                action_id,
                twenty_company_id,
                twenty_person_id,
                source,
                status,
                customer_snapshot,
                invoice_recipient_snapshot,
                delivery_recipient_snapshot,
                message_snapshot,
                public_reference,
                currency,
                total_minor,
                created_at,
                updated_at
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, $7::json, $8::json,
                $9::json, NULL, $10, 'EUR', $11, $12, $12
            )
            """,
            commitment["id"],
            commitment["actionId"],
            commitment["companyId"],
            commitment["personId"],
            source[str(commitment["source"])],
            commitment_status[str(commitment["status"])],
            json.dumps(customer_snapshot, separators=(",", ":")),
            (
                json.dumps(recipient_snapshot, separators=(",", ":"))
                if recipient_snapshot is not None
                else None
            ),
            (
                json.dumps(delivery_snapshot, separators=(",", ":"))
                if delivery_snapshot is not None
                else None
            ),
            public_reference,
            total_minor,
            created_at,
        )
        for line in commitment["lines"]:
            offer = offers[str(line["offerId"])]
            await connection.execute(
                """
                INSERT INTO commitment_line (
                    id, commitment_id, offering_id, description_snapshot,
                    quantity, unit_snapshot, pieces_per_unit_snapshot,
                    unit_price_minor, line_total_minor
                )
                VALUES (
                    $1, $2, $3, $4, $5, $6, $7, $8, $9
                )
                """,
                uuid5(
                    ASSIGNMENT_HISTORY_NAMESPACE,
                    f"golden-commitment-line:{commitment['id']}:{line['offerId']}",
                ),
                commitment["id"],
                line["offerId"],
                offer["name"],
                line["quantity"],
                str(offer["unit"]).casefold(),
                offer["piecesPerUnit"],
                offer["unitPriceCents"],
                int(line["quantity"]) * int(offer["unitPriceCents"]),
            )

    for record in dataset["privacyRecords"]:
        await connection.execute(
            """
            INSERT INTO consent_record (
                id, action_id, commitment_id,
                twenty_company_id, twenty_person_id,
                normalized_recipient, purpose, channel,
                text_version, source, evidence_kind, legal_basis_status,
                granted_at
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, $7, $8,
                $9, $10, $11, 'legal_review_pending', $12
            )
            """,
            record["id"],
            record["actionId"],
            record["commitmentId"],
            record["companyId"],
            record["personId"],
            str(record["email"]).casefold(),
            str(record["purpose"]).casefold(),
            record["channel"],
            record["textVersion"],
            record["source"],
            str(record["evidenceKind"]).casefold(),
            datetime.fromisoformat(str(record["recordedAt"])),
        )

    activity_origin = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)
    for index, activity in enumerate(dataset["activities"]):
        party_id = str(activity["companyId"] or activity.get("personId"))
        actor_id = activity["actorId"]
        assignment_id = (
            assignment_lookup.get(
                (
                    str(activity["actionId"]),
                    party_id,
                    str(actor_id),
                )
            )
            if actor_id is not None
            else None
        )
        await connection.execute(
            """
            INSERT INTO acquisition_activity (
                id,
                action_id,
                assignment_id,
                actor_user_id,
                commitment_id,
                twenty_company_id,
                twenty_person_id,
                occurred_at,
                channel,
                outcome,
                note
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, NULL)
            """,
            activity["id"],
            activity["actionId"],
            assignment_id,
            actor_id,
            activity["commitmentId"],
            activity["companyId"],
            activity.get("personId"),
            activity_origin + timedelta(minutes=index),
            (
                "public_form"
                if str(activity["kind"]).startswith("PUBLIC_")
                else "system"
            ),
            str(activity["kind"]).casefold(),
        )

    tax_treatment = {
        "STANDARD_VAT": "standard_vat",
        "SMALL_BUSINESS": "small_business",
        "TAX_EXEMPT": "tax_exempt",
    }
    for profile in dataset["invoiceProfiles"]:
        await connection.execute(
            """
            INSERT INTO invoice_profile (
                id, action_id, legal_name, street_line_1, postal_code, city,
                country_code, tax_identifier, email, tax_treatment,
                tax_rate_basis_points, tax_note, number_prefix, next_number,
                number_width, payment_terms_days, confirmed_at,
                legal_configuration_version_id,
                bank_account_holder, iban, bic
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, $7, $8, $9, $10,
                $11, $12, $13, $14, $15, $16, $17, $18,
                $19, $20, $21
            )
            """,
            profile["id"],
            profile["actionId"],
            profile["legalName"],
            profile["street"],
            profile["postalCode"],
            profile["city"],
            profile["country"],
            profile["taxIdentifier"],
            profile["email"],
            tax_treatment[str(profile["taxTreatment"])],
            profile["taxRateBasisPoints"],
            profile["taxNote"],
            profile["numberPrefix"],
            profile["nextNumber"],
            profile["numberWidth"],
            profile["paymentTermsDays"],
            datetime.fromisoformat(str(profile["confirmedAt"])),
            GOLDEN_LEGAL_CONFIGURATION_ID,
            "Lions Hilfswerk LeonAid Golden e.V.",
            "DE89370400440532013000",
            "COBADEFFXXX",
        )
        # The installation's invoice series (ADR-0015): the golden invoices
        # below carry the numbers before it. A re-seed deletes the invoices
        # issued since and puts the counter back.
        await connection.execute(
            """
            INSERT INTO document_series (kind, prefix, next_number, width)
            VALUES ('invoice', $1, $2, $3)
            ON CONFLICT (kind, prefix) DO UPDATE
            SET next_number = EXCLUDED.next_number,
                width = EXCLUDED.width,
                updated_at = CURRENT_TIMESTAMP
            """,
            profile["numberPrefix"],
            profile["nextNumber"],
            profile["numberWidth"],
        )

    invoice_status = {
        "OPEN": "issued",
        "PAID": "paid",
        "CANCELLED": "cancelled",
    }
    profiles_by_action = {
        str(item["actionId"]): item for item in dataset["invoiceProfiles"]
    }
    issued_at = datetime(2026, 6, 30, 12, tzinfo=timezone.utc)
    for invoice in dataset["invoices"]:
        commitment = commitments_by_id[str(invoice["commitmentId"])]
        profile = profiles_by_action[str(commitment["actionId"])]
        amount = int(invoice["amountCents"])
        issuer_snapshot = {
            "legalName": profile["legalName"],
            "streetLine1": profile["street"],
            "postalCode": profile["postalCode"],
            "city": profile["city"],
            "countryCode": profile["country"],
            "taxIdentifier": profile["taxIdentifier"],
            "email": profile["email"],
        }
        recipient_source = invoice["addressSnapshot"]
        recipient_snapshot = {
            "recipientName": recipient_source["recipient"],
            "streetLine1": recipient_source["street"],
            "postalCode": recipient_source["postalCode"],
            "city": recipient_source["city"],
            "countryCode": recipient_source["country"],
            "email": None,
        }
        payment_details_snapshot = {
            "accountHolder": "Lions Hilfswerk LeonAid Golden e.V.",
            "iban": "DE89370400440532013000",
            "bic": "COBADEFFXXX",
        }
        line_snapshot = [
            {
                "description": offers[str(line["offerId"])]["name"],
                "quantity": int(line["quantity"]),
                "unit": str(offers[str(line["offerId"])]["unit"]).casefold(),
                "unitPriceGrossMinor": int(
                    offers[str(line["offerId"])]["unitPriceCents"]
                ),
                "taxRateBasisPoints": 0,
                "netMinor": int(line["quantity"])
                * int(offers[str(line["offerId"])]["unitPriceCents"]),
                "taxMinor": 0,
                "grossMinor": int(line["quantity"])
                * int(offers[str(line["offerId"])]["unitPriceCents"]),
                "currency": invoice["currency"],
            }
            for line in commitment["lines"]
        ]
        await connection.execute(
            """
            INSERT INTO invoice (
                id, action_id, commitment_id, number, status, issued_at,
                service_on, due_on, currency, net_minor, tax_minor,
                gross_minor, issuer_snapshot, payment_details_snapshot,
                recipient_snapshot,
                line_snapshot, tax_treatment, tax_rate_basis_points,
                tax_note, payment_reference, approved_by_user_id,
                document_version, issued_on
            )
            VALUES (
                $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 0, $10,
                $11::jsonb, $12::jsonb, $13::json, $14::json, $15, 0,
                $16, $4, $17, 2, $18
            )
            """,
            invoice["id"],
            commitment["actionId"],
            invoice["commitmentId"],
            invoice["number"],
            invoice_status[str(invoice["status"])],
            issued_at,
            date.fromisoformat(
                str(
                    next(
                        action["endsOn"]
                        for action in dataset["actions"]
                        if action["id"] == commitment["actionId"]
                    )
                )
            ),
            local_day(issued_at) + timedelta(days=14),
            invoice["currency"],
            amount,
            json.dumps(issuer_snapshot, separators=(",", ":")),
            json.dumps(payment_details_snapshot, separators=(",", ":")),
            json.dumps(recipient_snapshot, separators=(",", ":")),
            json.dumps(line_snapshot, separators=(",", ":")),
            tax_treatment[str(profile["taxTreatment"])],
            profile["taxNote"],
            "10000000-0000-4000-8000-000000000002",
            local_day(issued_at),
        )
        payment = invoice.get("payment")
        if isinstance(payment, dict):
            await connection.execute(
                """
                INSERT INTO payment_record (
                    id, invoice_id, amount_minor, currency, received_on,
                    recorded_by_user_id, reference, created_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                """,
                payment["id"],
                invoice["id"],
                payment["amountCents"],
                invoice["currency"],
                date.fromisoformat(str(payment["receivedOn"])),
                payment["recordedByUserId"],
                payment["reference"],
                datetime.fromisoformat(str(payment["recordedAt"])),
            )
        cancellation = invoice.get("cancellation")
        if isinstance(cancellation, dict):
            await connection.execute(
                """
                INSERT INTO invoice_cancellation (
                    id, action_id, invoice_id, original_status,
                    reason_snapshot, requested_by_user_id, idempotency_key,
                    requested_at, created_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $8)
                """,
                cancellation["id"],
                commitment["actionId"],
                invoice["id"],
                invoice_status[str(cancellation["originalStatus"])],
                cancellation["reason"],
                cancellation["requestedByUserId"],
                f"golden:cancellation:{invoice['id']}",
                datetime.fromisoformat(str(cancellation["requestedAt"])),
            )

    document_by_invoice = {str(item["invoiceId"]): item for item in documents}
    for invoice in dataset["invoices"]:
        commitment = commitments_by_id[str(invoice["commitmentId"])]
        document = document_by_invoice.get(str(invoice["id"]))
        if document is None:
            continue
        await connection.execute(
            """
            INSERT INTO generated_document (
                id,
                action_id,
                commitment_id,
                invoice_id,
                twenty_company_id,
                twenty_person_id,
                document_type,
                media_type,
                filename,
                storage_bucket,
                object_key,
                storage_version_id,
                size_bytes,
                sha256,
                render_version,
                version,
                status,
                available_at,
                updated_at
            )
            VALUES (
                $1, $2, $3, $1, $4, $5,
                'invoice_pdf', 'application/pdf', $6, $7,
                $8, $9, $10, $11, $12, 2, 'available',
                $13, $13
            )
            """,
            invoice["id"],
            commitment["actionId"],
            commitment["id"],
            commitment["companyId"],
            commitment["personId"],
            f"Rechnung-{invoice['number']}.pdf",
            require_env("RUSTFS_BUCKET"),
            document["objectKey"],
            document["storageVersionId"],
            document["size"],
            document["sha256"],
            RENDER_VERSION,
            issued_at,
        )


async def seed_core(
    dataset: JsonObject,
    expected: JsonObject,
    dataset_digest: str,
    documents: list[JsonObject],
) -> None:
    connection = await asyncpg.connect(require_env("CORE_DATABASE_URL"), timeout=10)
    try:
        async with connection.transaction():
            await seed_identity(connection, dataset)
            await seed_operational_golden(connection, dataset, documents)
            await connection.execute(
                """
                CREATE TABLE IF NOT EXISTS golden_seed_snapshot (
                    dataset_version text PRIMARY KEY,
                    schema_version integer NOT NULL,
                    dataset_sha256 char(64) NOT NULL,
                    dataset_payload jsonb NOT NULL,
                    expected_payload jsonb NOT NULL,
                    document_manifest jsonb NOT NULL
                )
                """
            )
            await connection.execute(
                "DELETE FROM golden_seed_snapshot WHERE dataset_version <> $1",
                DATASET_VERSION,
            )
            await connection.execute(
                """
                INSERT INTO golden_seed_snapshot (
                    dataset_version,
                    schema_version,
                    dataset_sha256,
                    dataset_payload,
                    expected_payload,
                    document_manifest
                )
                VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6::jsonb)
                ON CONFLICT (dataset_version) DO UPDATE
                SET schema_version = EXCLUDED.schema_version,
                    dataset_sha256 = EXCLUDED.dataset_sha256,
                    dataset_payload = EXCLUDED.dataset_payload,
                    expected_payload = EXCLUDED.expected_payload,
                    document_manifest = EXCLUDED.document_manifest
                """,
                DATASET_VERSION,
                int(dataset["schemaVersion"]),
                dataset_digest,
                json.dumps(dataset, ensure_ascii=False, separators=(",", ":")),
                json.dumps(expected, ensure_ascii=False, separators=(",", ":")),
                json.dumps(documents, ensure_ascii=False, separators=(",", ":")),
            )
    finally:
        await connection.close()


async def snapshot_core() -> JsonObject:
    connection = await asyncpg.connect(require_env("CORE_DATABASE_URL"), timeout=10)
    try:
        count = await connection.fetchval("SELECT count(*) FROM golden_seed_snapshot")
        row = await connection.fetchrow(
            """
            SELECT
                schema_version,
                dataset_sha256,
                dataset_payload::text,
                expected_payload::text,
                document_manifest::text
            FROM golden_seed_snapshot
            WHERE dataset_version = $1
            """,
            DATASET_VERSION,
        )
    finally:
        await connection.close()
    if row is None:
        return {"rowCount": count, "missing": True}
    dataset = json.loads(row["dataset_payload"])
    expected = json.loads(row["expected_payload"])
    collections = {
        name: {
            "count": len(items),
            "ids": sorted(str(item["id"]) for item in items),
        }
        for name, items in dataset.items()
        if isinstance(items, list)
        and all(isinstance(item, dict) and "id" in item for item in items)
    }
    return {
        "rowCount": count,
        "schemaVersion": row["schema_version"],
        "datasetSha256": str(row["dataset_sha256"]).strip(),
        "collections": collections,
        "expectedCounts": expected.get("counts"),
        "documentManifest": json.loads(row["document_manifest"]),
    }


def mailpit_request(method: str, path: str) -> httpx.Response:
    response = httpx.request(
        method,
        f"{require_env('MAIL_TEST_API_URL').rstrip('/')}{path}",
        timeout=20,
    )
    response.raise_for_status()
    return response


def clear_mailpit() -> None:
    mailpit_request("DELETE", "/api/v1/messages")


def snapshot_mailpit() -> JsonObject:
    payload = mailpit_request("GET", "/api/v1/messages").json()
    if not isinstance(payload, dict):
        raise SeedError("Mailpit Messages API returned no JSON object")
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise SeedError("Mailpit Messages API returned no messages list")
    return {
        "total": payload.get("total"),
        "messageIds": sorted(
            str(message.get("ID"))
            for message in messages
            if isinstance(message, dict) and message.get("ID") is not None
        ),
    }


async def seed(fixture: Path, pdf_directory: Path) -> JsonObject:
    dataset, expected, dataset_digest = load_fixture(fixture)
    twenty = TwentyClient()
    try:
        seed_twenty(twenty, dataset)
    finally:
        twenty.close()
    documents = seed_rustfs(dataset, pdf_directory)
    await seed_core(dataset, expected, dataset_digest, documents)
    clear_mailpit()
    value = await snapshot(fixture)
    verify_seed_snapshot(value, dataset, expected, dataset_digest, documents)
    return value


def verify_seed_snapshot(
    value: JsonObject,
    dataset: JsonObject,
    expected: JsonObject,
    dataset_digest: str,
    documents: list[JsonObject],
) -> None:
    core = value.get("core")
    if not isinstance(core, dict):
        raise SeedError("core snapshot missing")
    if core.get("rowCount") != 1 or core.get("datasetSha256") != dataset_digest:
        raise SeedError("core PostgreSQL does not match Golden Data v1")
    if core.get("expectedCounts") != expected.get("counts"):
        raise SeedError("core PostgreSQL has unexpected business counts")
    if core.get("documentManifest") != documents:
        raise SeedError("core document mappings differ from the PDF manifest")
    if value.get("twenty") != expected_twenty(dataset):
        raise SeedError(
            "Twenty does not contain exactly the golden companies and contacts"
        )
    rustfs = value.get("rustfs")
    if not isinstance(rustfs, dict):
        raise SeedError("RustFS snapshot missing")
    objects = rustfs.get("objects")
    if not isinstance(objects, list) or len(objects) != len(documents):
        raise SeedError("RustFS does not contain exactly the golden PDFs")
    if any(
        not isinstance(item, dict)
        or item.get("isPdf") is not True
        or item.get("sha256") != item.get("storedSha256")
        for item in objects
    ):
        raise SeedError("RustFS PDF or stored SHA-256 checksum is invalid")
    if value.get("mailpit") != {"total": 0, "messageIds": []}:
        raise SeedError("Mailpit was not reset to the empty golden state")


async def snapshot(fixture: Path) -> JsonObject:
    dataset, _expected, dataset_digest = load_fixture(fixture)
    twenty = TwentyClient()
    try:
        crm = snapshot_twenty(twenty, dataset)
    finally:
        twenty.close()
    value = {
        "datasetVersion": DATASET_VERSION,
        "expectedDatasetSha256": dataset_digest,
        "core": await snapshot_core(),
        "twenty": crm,
        "rustfs": snapshot_rustfs(dataset),
        "mailpit": snapshot_mailpit(),
    }
    value["snapshotSha256"] = canonical_hash(value)
    return value


async def mutate(fixture: Path) -> None:
    dataset, _expected, _digest = load_fixture(fixture)
    connection = await asyncpg.connect(require_env("CORE_DATABASE_URL"), timeout=10)
    try:
        await connection.execute(
            """
            UPDATE golden_seed_snapshot
            SET dataset_sha256 = $1
            WHERE dataset_version = $2
            """,
            "0" * 64,
            DATASET_VERSION,
        )
    finally:
        await connection.close()

    twenty = TwentyClient()
    try:
        twenty.authenticate()
        company = dataset["companies"][0]
        response = twenty.request(
            "PATCH",
            f"/rest/companies/{company['id']}",
            json_body={"name": "ABSICHTLICH MUTIERT"},
        )
        TwentyClient.response_data(response)
    finally:
        twenty.close()

    first_invoice = dataset["invoices"][0]
    content = b"%PDF-1.4\nabsichtlich mutiert\n%%EOF\n"
    s3_client().put_object(
        Bucket=require_env("RUSTFS_BUCKET"),
        Key=f"{OBJECT_PREFIX}{first_invoice['number']}.pdf",
        Body=content,
        ContentType="application/pdf",
        Metadata={"sha256": hashlib.sha256(content).hexdigest()},
    )

    message = EmailMessage()
    message["From"] = "mutation-test@leonaid.invalid"
    message["To"] = "reset-proof@leonaid.invalid"
    message["Subject"] = "Absichtliche POC-012-Mutation"
    message.set_content("Diese Nachricht muss durch Reset verschwinden.")
    with smtplib.SMTP(
        require_env("MAIL_SMTP_HOST"),
        int(require_env("MAIL_SMTP_PORT")),
        timeout=20,
    ) as smtp:
        smtp.send_message(message)


def write_snapshot(value: JsonObject, output: Path | None) -> None:
    encoded = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if output is None:
        sys.stdout.write(encoded)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(encoded, encoding="utf-8")
    print(f"golden-snapshot: OK: {output} sha256={value['snapshotSha256']}")


async def run(arguments: argparse.Namespace) -> None:
    fixture = arguments.fixture.resolve()
    if arguments.command == "seed-core":
        dataset, expected, dataset_digest = load_fixture(fixture)
        await seed_core(dataset, expected, dataset_digest, [])
        print("golden-seed-core: OK: identities and actions set in PostgreSQL")
    elif arguments.command == "seed-twenty":
        dataset, _expected, _dataset_digest = load_fixture(fixture)
        twenty = TwentyClient()
        try:
            seed_twenty(twenty, dataset)
        finally:
            twenty.close()
        print("golden-seed-twenty: OK: companies and people set via Data API")
    elif arguments.command == "seed":
        value = await seed(fixture, arguments.pdf_directory.resolve())
        print(
            "golden-seed: OK: "
            f"Dataset {DATASET_VERSION} sha256={value['snapshotSha256']}"
        )
    elif arguments.command == "snapshot":
        write_snapshot(await snapshot(fixture), arguments.output)
    else:
        await mutate(fixture)
        print("golden-mutate: OK: four real systems changed on purpose")


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("seed", "seed-core", "seed-twenty", "snapshot", "mutate"):
        command = subparsers.add_parser(name)
        command.add_argument("fixture", type=Path)
        if name == "seed":
            command.add_argument("pdf_directory", type=Path)
        if name == "snapshot":
            command.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    try:
        require_non_production_environment()
        asyncio.run(run(arguments))
    except (
        OSError,
        SeedError,
        asyncpg.PostgresError,
        httpx.HTTPError,
        ClientError,
    ) as error:
        print(f"golden-{arguments.command}: ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
