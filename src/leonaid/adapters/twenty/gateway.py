"""Twenty 2.77.0 adapter for LeonAid's semantic CRM port."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Self
from urllib.parse import urlparse
from uuid import UUID

import httpx
from pydantic import SecretStr

from leonaid.application.crm import (
    CompanyData,
    CompanyRecord,
    CompanyUpdate,
    CrmGatewayError,
    CrmPartyKind,
    CrmSyncReceipt,
    CrmSyncStatus,
    MatchKeyFieldStatus,
    MatchKeyRepairReport,
    PersonData,
    PersonRecord,
    PersonUpdate,
    PostalAddress,
)
from leonaid.application.sponsor_search import (
    PartyKey,
    SponsorParty,
    SponsorPartyPage,
)
from leonaid.application.crm_matching import (
    MATCH_KEY_MAX_LENGTH,
    company_match_key,
    normalize_match_name,
    person_match_key,
)

JsonObject = dict[str, Any]
OperationKind = Literal["read", "write"]
logger = logging.getLogger(__name__)

TWENTY_RATE_LIMIT_PER_MINUTE = 100
# Twenty 2.77 caps batch mutations at 60 records and REST list pages at 200.
TWENTY_BATCH_LIMIT = 60
TWENTY_PAGE_LIMIT = 200
# Keeps `id[in]:[...]` filters well below common URL length limits.
TWENTY_ID_FILTER_CHUNK = 50
# Provisioned custom field (infra/twenty/schema.json) holding the match key.
MATCH_KEY_FIELD = "leonaidMatchKey"


@dataclass(frozen=True, slots=True)
class TwentyGatewaySettings:
    base_url: str
    api_key: SecretStr
    timeout_seconds: float = 5.0
    page_size: int = TWENTY_PAGE_LIMIT
    requests_per_minute: int = TWENTY_RATE_LIMIT_PER_MINUTE
    max_rate_limit_retries: int = 2
    max_retry_after_seconds: float = 60.0

    def __post_init__(self) -> None:
        parsed = urlparse(self.base_url)
        if parsed.scheme not in {"http", "https"} or parsed.hostname is None:
            raise ValueError("Twenty base_url muss eine absolute HTTP(S)-URL sein.")
        if not self.api_key.get_secret_value():
            raise ValueError("Twenty API-Key darf nicht leer sein.")
        if self.timeout_seconds <= 0:
            raise ValueError("Twenty Timeout muss positiv sein.")
        if not 1 <= self.page_size <= TWENTY_PAGE_LIMIT:
            raise ValueError(
                f"Twenty page_size muss zwischen 1 und {TWENTY_PAGE_LIMIT} liegen."
            )
        if not 1 <= self.requests_per_minute <= TWENTY_RATE_LIMIT_PER_MINUTE:
            raise ValueError(
                "Twenty requests_per_minute muss zwischen 1 und 100 liegen."
            )
        if self.max_rate_limit_retries < 0:
            raise ValueError("Twenty Rate-Limit-Retries dürfen nicht negativ sein.")
        if self.max_retry_after_seconds <= 0:
            raise ValueError("Twenty Retry-After-Obergrenze muss positiv sein.")


class _SlidingWindowRateLimiter:
    def __init__(self, requests_per_minute: int) -> None:
        self._limit = requests_per_minute
        self._timestamps: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                cutoff = now - 60.0
                while self._timestamps and self._timestamps[0] <= cutoff:
                    self._timestamps.popleft()
                if len(self._timestamps) < self._limit:
                    self._timestamps.append(now)
                    return
                await asyncio.sleep(max(0.01, 60.0 - (now - self._timestamps[0])))


class TwentyCrmGateway:
    """No Twenty wire field escapes this adapter."""

    def __init__(self, settings: TwentyGatewaySettings) -> None:
        self._settings = settings
        timeout = httpx.Timeout(
            settings.timeout_seconds,
            connect=settings.timeout_seconds,
            read=settings.timeout_seconds,
            write=settings.timeout_seconds,
            pool=settings.timeout_seconds,
        )
        self._client = httpx.AsyncClient(
            base_url=settings.base_url.rstrip("/"),
            timeout=timeout,
            headers={
                "Authorization": (f"Bearer {settings.api_key.get_secret_value()}"),
                "Accept": "application/json",
                "User-Agent": "LeonAid/0.0.0 TwentyGateway/2.77.0",
            },
        )
        self._rate_limiter = _SlidingWindowRateLimiter(settings.requests_per_minute)
        # HTTP requests sent since construction, retries included.
        self.requests_sent = 0
        # Status of the last answer, and how many answers were a 429.
        self.last_status_code: int | None = None
        self.rate_limited_responses = 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: object | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def list_companies(
        self,
        *,
        correlation_id: str,
    ) -> tuple[CompanyRecord, ...]:
        """List every company; for imports and maintenance, never request paths."""

        records = await self._list_collection(
            "companies",
            filter_expression=None,
            correlation_id=correlation_id,
            operation="list_companies",
        )
        return tuple(_company_from_wire(record) for record in records)

    async def search_companies(
        self,
        name_query: str,
        *,
        correlation_id: str,
    ) -> tuple[CompanyRecord, ...]:
        query = _search_text(name_query, "Firmen-Suchbegriff")
        records = await self._list_collection(
            "companies",
            filter_expression=_contains_filter("name", query),
            correlation_id=correlation_id,
            operation="search_companies",
        )
        return tuple(_company_from_wire(record) for record in records)

    async def find_companies_by_match_key(
        self,
        match_key: str,
        *,
        correlation_id: str,
    ) -> tuple[CompanyRecord, ...]:
        records = await self._list_collection(
            "companies",
            filter_expression=_equals_filter(MATCH_KEY_FIELD, _match_key(match_key)),
            correlation_id=correlation_id,
            operation="find_companies_by_match_key",
        )
        return tuple(_company_from_wire(record) for record in records)

    async def find_companies_by_match_key_prefix(
        self,
        match_key: str,
        *,
        correlation_id: str,
    ) -> tuple[CompanyRecord, ...]:
        records = await self._list_collection(
            "companies",
            filter_expression=_next_word_filter(MATCH_KEY_FIELD, _match_key(match_key)),
            correlation_id=correlation_id,
            operation="find_companies_by_match_key_prefix",
        )
        return tuple(_company_from_wire(record) for record in records)

    async def get_companies(
        self,
        twenty_ids: tuple[UUID, ...],
        *,
        correlation_id: str,
    ) -> tuple[CompanyRecord, ...]:
        records = await self._list_by_values(
            "companies",
            "id",
            twenty_ids,
            correlation_id=correlation_id,
            operation="get_companies",
        )
        return tuple(_company_from_wire(record) for record in records)

    async def get_company(
        self,
        twenty_id: UUID,
        *,
        correlation_id: str,
    ) -> CompanyRecord | None:
        response = await self._request(
            "GET",
            f"/rest/companies/{twenty_id}",
            operation="get_company",
            operation_kind="read",
            correlation_id=correlation_id,
            twenty_id=twenty_id,
        )
        if response.status_code == 404:
            return None
        return _company_from_wire(_single_record(response, "company"))

    async def create_company(
        self,
        leonaid_id: UUID,
        company: CompanyData,
        *,
        correlation_id: str,
    ) -> tuple[CompanyRecord, CrmSyncReceipt]:
        response = await self._request(
            "POST",
            "/rest/companies",
            operation="create_company",
            operation_kind="write",
            correlation_id=correlation_id,
            leonaid_id=leonaid_id,
            json_body={
                "id": str(leonaid_id),
                **_company_to_wire(company),
            },
        )
        record = _company_from_wire(_single_record(response, "company"))
        return record, _receipt(
            leonaid_id,
            record.twenty_id,
            CrmPartyKind.COMPANY,
            correlation_id,
        )

    async def create_companies(
        self,
        companies: tuple[tuple[UUID, CompanyData], ...],
        *,
        correlation_id: str,
    ) -> tuple[tuple[CompanyRecord, CrmSyncReceipt], ...]:
        _correlation_id(correlation_id)
        if not companies:
            return ()
        completed: list[tuple[CompanyRecord, CrmSyncReceipt]] = []
        for index in range(0, len(companies), TWENTY_BATCH_LIMIT):
            chunk = companies[index : index + TWENTY_BATCH_LIMIT]
            try:
                wire_records = await self._graphql_batch(
                    "createCompanies",
                    "CompanyCreateInput",
                    [_company_to_wire(company) for _, company in chunk],
                    _company_selection(),
                    operation="create_companies",
                    correlation_id=correlation_id,
                )
            except CrmGatewayError as error:
                raise _with_completed(error, tuple(item[1] for item in completed))
            if len(wire_records) != len(chunk):
                raise CrmGatewayError(
                    "crm_batch_response_invalid",
                    "Twenty lieferte nicht für jede Firma ein Batch-Ergebnis.",
                    operation="create_companies",
                    correlation_id=correlation_id,
                    retryable=False,
                    outcome_unknown=True,
                    completed=tuple(item[1] for item in completed),
                )
            for (leonaid_id, _), wire in zip(chunk, wire_records, strict=True):
                record = _company_from_wire(wire)
                completed.append(
                    (
                        record,
                        _receipt(
                            leonaid_id,
                            record.twenty_id,
                            CrmPartyKind.COMPANY,
                            correlation_id,
                        ),
                    )
                )
        return tuple(completed)

    async def update_company(
        self,
        leonaid_id: UUID,
        twenty_id: UUID,
        update: CompanyUpdate,
        *,
        correlation_id: str,
    ) -> tuple[CompanyRecord, CrmSyncReceipt]:
        response = await self._request(
            "PATCH",
            f"/rest/companies/{twenty_id}",
            operation="update_company",
            operation_kind="write",
            correlation_id=correlation_id,
            leonaid_id=leonaid_id,
            twenty_id=twenty_id,
            json_body=_company_update_to_wire(update),
        )
        wire = await self._ensure_match_key(
            "companies",
            _single_record(response, "company"),
            leonaid_id=leonaid_id,
            correlation_id=correlation_id,
            operation="update_company",
        )
        record = _company_from_wire(wire)
        return record, _receipt(
            leonaid_id,
            record.twenty_id,
            CrmPartyKind.COMPANY,
            correlation_id,
        )

    async def list_people(
        self,
        *,
        correlation_id: str,
    ) -> tuple[PersonRecord, ...]:
        """List every person; for imports and maintenance, never request paths."""

        records = await self._list_collection(
            "people",
            filter_expression=None,
            correlation_id=correlation_id,
            operation="list_people",
        )
        return tuple(_person_from_wire(record) for record in records)

    async def search_people(
        self,
        *,
        given_name: str,
        family_name: str,
        correlation_id: str,
    ) -> tuple[PersonRecord, ...]:
        given = _search_text(given_name, "Vorname")
        family = _search_text(family_name, "Nachname")
        filter_expression = ",".join(
            (
                _contains_filter("name.firstName", given),
                _contains_filter("name.lastName", family),
            )
        )
        records = await self._list_collection(
            "people",
            filter_expression=filter_expression,
            correlation_id=correlation_id,
            operation="search_people",
        )
        return tuple(_person_from_wire(record) for record in records)

    async def find_people_by_match_key(
        self,
        match_key: str,
        *,
        correlation_id: str,
    ) -> tuple[PersonRecord, ...]:
        records = await self._list_collection(
            "people",
            filter_expression=_equals_filter(MATCH_KEY_FIELD, _match_key(match_key)),
            correlation_id=correlation_id,
            operation="find_people_by_match_key",
        )
        return tuple(_person_from_wire(record) for record in records)

    async def get_people(
        self,
        twenty_ids: tuple[UUID, ...],
        *,
        correlation_id: str,
    ) -> tuple[PersonRecord, ...]:
        records = await self._list_by_values(
            "people",
            "id",
            twenty_ids,
            correlation_id=correlation_id,
            operation="get_people",
        )
        return tuple(_person_from_wire(record) for record in records)

    async def list_company_contacts(
        self,
        company_twenty_ids: tuple[UUID, ...],
        *,
        correlation_id: str,
    ) -> tuple[PersonRecord, ...]:
        records = await self._list_by_values(
            "people",
            "companyId",
            company_twenty_ids,
            correlation_id=correlation_id,
            operation="list_company_contacts",
        )
        return tuple(_person_from_wire(record) for record in records)

    async def get_person(
        self,
        twenty_id: UUID,
        *,
        correlation_id: str,
    ) -> PersonRecord | None:
        response = await self._request(
            "GET",
            f"/rest/people/{twenty_id}",
            operation="get_person",
            operation_kind="read",
            correlation_id=correlation_id,
            twenty_id=twenty_id,
        )
        if response.status_code == 404:
            return None
        return _person_from_wire(_single_record(response, "person"))

    async def create_person(
        self,
        leonaid_id: UUID,
        person: PersonData,
        *,
        correlation_id: str,
    ) -> tuple[PersonRecord, CrmSyncReceipt]:
        response = await self._request(
            "POST",
            "/rest/people",
            operation="create_person",
            operation_kind="write",
            correlation_id=correlation_id,
            leonaid_id=leonaid_id,
            json_body={
                "id": str(leonaid_id),
                **_person_to_wire(
                    person,
                    email_in_use=await self._email_in_use(
                        person.email,
                        correlation_id=correlation_id,
                        operation="create_person",
                    ),
                ),
            },
        )
        record = _person_from_wire(_single_record(response, "person"))
        return record, _receipt(
            leonaid_id,
            record.twenty_id,
            CrmPartyKind.PERSON,
            correlation_id,
        )

    async def create_people(
        self,
        people: tuple[tuple[UUID, PersonData], ...],
        *,
        correlation_id: str,
    ) -> tuple[tuple[PersonRecord, CrmSyncReceipt], ...]:
        _correlation_id(correlation_id)
        if not people:
            return ()
        completed: list[tuple[PersonRecord, CrmSyncReceipt]] = []
        # Twenty keeps each primary e-mail on one person only: an address
        # already in the CRM, or repeated in this batch, becomes additional.
        claimed = await self._emails_in_use(
            tuple(person.email for _, person in people if person.email),
            correlation_id=correlation_id,
            operation="create_people",
        )
        wires: list[JsonObject] = []
        for _, person in people:
            key = _email_key(person.email)
            wires.append(_person_to_wire(person, email_in_use=key in claimed))
            if key:
                claimed.add(key)
        for index in range(0, len(people), TWENTY_BATCH_LIMIT):
            chunk = people[index : index + TWENTY_BATCH_LIMIT]
            try:
                wire_records = await self._graphql_batch(
                    "createPeople",
                    "PersonCreateInput",
                    wires[index : index + TWENTY_BATCH_LIMIT],
                    _person_selection(),
                    operation="create_people",
                    correlation_id=correlation_id,
                )
            except CrmGatewayError as error:
                raise _with_completed(error, tuple(item[1] for item in completed))
            if len(wire_records) != len(chunk):
                raise CrmGatewayError(
                    "crm_batch_response_invalid",
                    "Twenty lieferte nicht für jede Person ein Batch-Ergebnis.",
                    operation="create_people",
                    correlation_id=correlation_id,
                    retryable=False,
                    outcome_unknown=True,
                    completed=tuple(item[1] for item in completed),
                )
            for (leonaid_id, _), wire in zip(chunk, wire_records, strict=True):
                record = _person_from_wire(wire)
                completed.append(
                    (
                        record,
                        _receipt(
                            leonaid_id,
                            record.twenty_id,
                            CrmPartyKind.PERSON,
                            correlation_id,
                        ),
                    )
                )
        return tuple(completed)

    async def update_person(
        self,
        leonaid_id: UUID,
        twenty_id: UUID,
        update: PersonUpdate,
        *,
        correlation_id: str,
    ) -> tuple[PersonRecord, CrmSyncReceipt]:
        response = await self._request(
            "PATCH",
            f"/rest/people/{twenty_id}",
            operation="update_person",
            operation_kind="write",
            correlation_id=correlation_id,
            leonaid_id=leonaid_id,
            twenty_id=twenty_id,
            json_body=_person_update_to_wire(
                update,
                email_in_use=await self._email_in_use(
                    update.email,
                    correlation_id=correlation_id,
                    operation="update_person",
                    other_than=twenty_id,
                ),
            ),
        )
        wire = await self._ensure_match_key(
            "people",
            _single_record(response, "person"),
            leonaid_id=leonaid_id,
            correlation_id=correlation_id,
            operation="update_person",
        )
        record = _person_from_wire(wire)
        return record, _receipt(
            leonaid_id,
            record.twenty_id,
            CrmPartyKind.PERSON,
            correlation_id,
        )

    async def sponsor_parties_by_id(
        self,
        kind: CrmPartyKind,
        twenty_ids: tuple[UUID, ...],
        *,
        correlation_id: str,
    ) -> tuple[SponsorParty, ...]:
        """Name and city of up to 50 parties, in one request (worker only)."""

        if not 1 <= len(twenty_ids) <= TWENTY_ID_FILTER_CHUNK:
            raise ValueError(
                f"Ein ID-Batch muss 1 bis {TWENTY_ID_FILTER_CHUNK} IDs enthalten."
            )
        collection = _collection(kind)
        operation = f"sponsor_parties_by_id_{collection}"
        page, next_cursor = await self._list_page(
            collection,
            filter_expression=_in_filter("id", sorted(set(twenty_ids), key=str)),
            cursor=None,
            correlation_id=correlation_id,
            operation=operation,
        )
        if next_cursor is not None:
            # The caller deletes what is missing from the answer; a cut
            # page (small page size, a lower cap in Twenty) must not pass.
            raise CrmGatewayError(
                "crm_pagination_invalid",
                "Twenty lieferte den ID-Batch nicht auf einer Seite.",
                operation=operation,
                correlation_id=correlation_id,
                retryable=False,
                outcome_unknown=False,
            )
        return _sponsor_parties(kind, page)

    async def sponsor_parties_changed_since(
        self,
        kind: CrmPartyKind,
        updated_since: datetime,
        *,
        cursor: str | None,
        correlation_id: str,
    ) -> SponsorPartyPage:
        """One page of the parties changed since then (worker only)."""

        collection = _collection(kind)
        page, next_cursor = await self._list_page(
            collection,
            filter_expression=_greater_or_equal_filter(
                "updatedAt", _instant(updated_since)
            ),
            cursor=cursor,
            correlation_id=correlation_id,
            operation=f"sponsor_parties_changed_since_{collection}",
        )
        return SponsorPartyPage(
            parties=_sponsor_parties(kind, page), next_cursor=next_cursor
        )

    async def repair_match_keys(
        self,
        *,
        updated_since: datetime | None,
        correlation_id: str,
    ) -> tuple[MatchKeyRepairReport, ...]:
        """Backfill or correct stored match keys in an idempotent maintenance run.

        Records created or renamed outside LeonAid (Twenty UI, native CSV
        import, older LeonAid versions) carry no or a stale key. The run walks
        both collections page by page and patches only records whose stored key
        differs from the key of their current name. ``updated_since`` limits a
        run to records changed since an earlier run.
        """

        filter_expression = (
            None
            if updated_since is None
            else _greater_or_equal_filter("updatedAt", _instant(updated_since))
        )
        reports: list[MatchKeyRepairReport] = []
        collections: tuple[tuple[Literal["companies", "people"], CrmPartyKind], ...] = (
            ("companies", CrmPartyKind.COMPANY),
            ("people", CrmPartyKind.PERSON),
        )
        for collection, kind in collections:
            operation = f"repair_match_keys_{collection}"
            records = await self._list_collection(
                collection,
                filter_expression=filter_expression,
                correlation_id=correlation_id,
                operation=operation,
            )
            repaired = 0
            for record in records:
                if _stored_match_key(record) != _expected_match_key(collection, record):
                    await self._ensure_match_key(
                        collection,
                        record,
                        leonaid_id=None,
                        correlation_id=correlation_id,
                        operation=operation,
                    )
                    repaired += 1
            reports.append(
                MatchKeyRepairReport(
                    party_kind=kind,
                    scanned=len(records),
                    repaired=repaired,
                )
            )
        return tuple(reports)

    async def match_key_field_status(
        self,
        *,
        correlation_id: str,
    ) -> tuple[MatchKeyFieldStatus, ...]:
        """Prove that Twenty has the match key field and count unkeyed records.

        Two cheap reads per collection: the total and the records whose key is
        empty. Twenty rejects a filter on an unknown field with 400, which is
        reported as ``crm_match_key_field_missing``.
        """

        statuses: list[MatchKeyFieldStatus] = []
        collections: tuple[tuple[Literal["companies", "people"], CrmPartyKind], ...] = (
            ("companies", CrmPartyKind.COMPANY),
            ("people", CrmPartyKind.PERSON),
        )
        for collection, kind in collections:
            operation = f"match_key_field_status_{collection}"
            total = await self._total_count(
                collection,
                filter_expression=None,
                correlation_id=correlation_id,
                operation=operation,
            )
            try:
                unkeyed = await self._total_count(
                    collection,
                    filter_expression=f"{MATCH_KEY_FIELD}[is]:NULL",
                    correlation_id=correlation_id,
                    operation=operation,
                )
            except CrmGatewayError as error:
                if error.http_status != 400:
                    raise
                raise CrmGatewayError(
                    "crm_match_key_field_missing",
                    f"Twenty has no {MATCH_KEY_FIELD} field on {collection}.",
                    operation=operation,
                    correlation_id=error.correlation_id,
                    retryable=False,
                    outcome_unknown=False,
                    http_status=400,
                ) from None
            statuses.append(
                MatchKeyFieldStatus(party_kind=kind, total=total, unkeyed=unkeyed)
            )
        return tuple(statuses)

    async def _total_count(
        self,
        collection: Literal["companies", "people"],
        *,
        filter_expression: str | None,
        correlation_id: str,
        operation: str,
    ) -> int:
        params: dict[str, str | int] = {"limit": 1}
        if filter_expression is not None:
            params["filter"] = filter_expression
        response = await self._request(
            "GET",
            f"/rest/{collection}",
            operation=operation,
            operation_kind="read",
            correlation_id=correlation_id,
            params=params,
        )
        total = _json_object(response, "Listen-Response").get("totalCount")
        if not isinstance(total, int) or isinstance(total, bool) or total < 0:
            raise CrmGatewayError(
                "crm_response_invalid",
                "Twenty returned no valid totalCount.",
                operation=operation,
                correlation_id=correlation_id,
                retryable=False,
                outcome_unknown=False,
                http_status=response.status_code,
            )
        return total

    async def _ensure_match_key(
        self,
        collection: Literal["companies", "people"],
        record: JsonObject,
        *,
        leonaid_id: UUID | None,
        correlation_id: str,
        operation: str,
    ) -> JsonObject:
        """Return the record after making its stored key match its current name."""

        expected = _expected_match_key(collection, record)
        if _stored_match_key(record) == expected:
            return record
        twenty_id = _uuid(record.get("id"), f"{collection}.id")
        response = await self._request(
            "PATCH",
            f"/rest/{collection}/{twenty_id}",
            operation=f"{operation}_match_key",
            operation_kind="write",
            correlation_id=correlation_id,
            leonaid_id=leonaid_id,
            twenty_id=twenty_id,
            json_body={MATCH_KEY_FIELD: expected},
        )
        updated = _single_record(
            response, "company" if collection == "companies" else "person"
        )
        if _stored_match_key(updated) != expected:
            raise CrmGatewayError(
                "crm_match_key_not_persisted",
                "Twenty hat den Match-Schlüssel nicht gespeichert.",
                operation=f"{operation}_match_key",
                correlation_id=correlation_id,
                retryable=True,
                outcome_unknown=False,
                leonaid_id=leonaid_id,
                twenty_id=twenty_id,
            )
        return updated

    async def _emails_in_use(
        self,
        emails: tuple[str, ...],
        *,
        correlation_id: str,
        operation: str,
        other_than: UUID | None = None,
    ) -> set[str]:
        """Primary e-mails (normalized) another CRM person already holds."""
        keys = sorted({_email_key(email) for email in emails if _email_key(email)})
        variants = sorted(
            {variant for email in emails if email for variant in (email, email.lower())}
        )
        if not keys:
            return set()
        taken: set[str] = set()
        for index in range(0, len(variants), TWENTY_ID_FILTER_CHUNK):
            chunk = variants[index : index + TWENTY_ID_FILTER_CHUNK]
            for record in await self._list_collection(
                "people",
                filter_expression=_in_text_filter("emails.primaryEmail", chunk),
                correlation_id=correlation_id,
                operation=f"{operation}:email_in_use",
            ):
                if other_than is not None and record.get("id") == str(other_than):
                    continue
                emails_value = record.get("emails")
                if isinstance(emails_value, Mapping):
                    key = _email_key(_wire_optional(emails_value.get("primaryEmail")))
                    if key:
                        taken.add(key)
        return taken

    async def _email_in_use(
        self,
        email: str | None,
        *,
        correlation_id: str,
        operation: str,
        other_than: UUID | None = None,
    ) -> bool:
        if not email:
            return False
        return _email_key(email) in await self._emails_in_use(
            (email,),
            correlation_id=correlation_id,
            operation=operation,
            other_than=other_than,
        )

    async def _list_by_values(
        self,
        collection: Literal["companies", "people"],
        field_name: Literal["id", "companyId"],
        values: tuple[UUID, ...],
        *,
        correlation_id: str,
        operation: str,
    ) -> tuple[JsonObject, ...]:
        unique = sorted(set(values), key=str)
        records: list[JsonObject] = []
        seen: set[UUID] = set()
        for index in range(0, len(unique), TWENTY_ID_FILTER_CHUNK):
            chunk = unique[index : index + TWENTY_ID_FILTER_CHUNK]
            for record in await self._list_collection(
                collection,
                filter_expression=_in_filter(field_name, chunk),
                correlation_id=correlation_id,
                operation=operation,
            ):
                record_id = _uuid(record.get("id"), f"{collection}.id")
                if record_id not in seen:
                    seen.add(record_id)
                    records.append(record)
        return tuple(records)

    async def _list_collection(
        self,
        collection: Literal["companies", "people"],
        *,
        filter_expression: str | None,
        correlation_id: str,
        operation: str,
    ) -> tuple[JsonObject, ...]:
        cursor: str | None = None
        seen_cursors: set[str] = set()
        seen_ids: set[UUID] = set()
        records: list[JsonObject] = []
        page_number = 0
        while True:
            page_number += 1
            if page_number > 10_000:
                raise CrmGatewayError(
                    "crm_pagination_invalid",
                    "Twenty-Pagination überschritt die Sicherheitsgrenze.",
                    operation=operation,
                    correlation_id=correlation_id,
                    retryable=False,
                    outcome_unknown=False,
                )
            page, next_cursor = await self._list_page(
                collection,
                filter_expression=filter_expression,
                cursor=cursor,
                correlation_id=correlation_id,
                operation=operation,
            )
            for record in page:
                record_id = _uuid(record.get("id"), f"{collection}.id")
                if record_id in seen_ids:
                    raise CrmGatewayError(
                        "crm_pagination_duplicate",
                        "Twenty-Pagination lieferte einen Datensatz doppelt.",
                        operation=operation,
                        correlation_id=correlation_id,
                        retryable=False,
                        outcome_unknown=False,
                        twenty_id=record_id,
                    )
                seen_ids.add(record_id)
                records.append(record)
            if next_cursor is None:
                return tuple(records)
            if next_cursor in seen_cursors:
                raise CrmGatewayError(
                    "crm_pagination_loop",
                    "Twenty-Pagination wiederholt denselben Cursor.",
                    operation=operation,
                    correlation_id=correlation_id,
                    retryable=False,
                    outcome_unknown=False,
                )
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    async def _list_page(
        self,
        collection: Literal["companies", "people"],
        *,
        filter_expression: str | None,
        cursor: str | None,
        correlation_id: str,
        operation: str,
    ) -> tuple[list[JsonObject], str | None]:
        """One list request: the page and the cursor of the next one, if any."""

        params: dict[str, str | int] = {"limit": self._settings.page_size}
        if filter_expression is not None:
            params["filter"] = filter_expression
        if cursor is not None:
            params["starting_after"] = cursor
        response = await self._request(
            "GET",
            f"/rest/{collection}",
            operation=operation,
            operation_kind="read",
            correlation_id=correlation_id,
            params=params,
        )
        payload = _json_object(response, "Listen-Response")
        data = _mapping(payload.get("data"), "Listen-Response.data")
        page = _object_list(data.get(collection), f"data.{collection}")
        page_info = _mapping(payload.get("pageInfo"), "Listen-Response.pageInfo")
        if page_info.get("hasNextPage") is not True:
            return page, None
        next_cursor = page_info.get("endCursor")
        if not isinstance(next_cursor, str) or not next_cursor:
            raise CrmGatewayError(
                "crm_pagination_invalid",
                "Twenty-Pagination enthält keinen Folgecursor.",
                operation=operation,
                correlation_id=correlation_id,
                retryable=False,
                outcome_unknown=False,
            )
        return page, next_cursor

    async def _graphql_batch(
        self,
        mutation_name: Literal["createCompanies", "createPeople"],
        input_name: Literal["CompanyCreateInput", "PersonCreateInput"],
        values: list[JsonObject],
        selection: str,
        *,
        operation: str,
        correlation_id: str,
    ) -> list[JsonObject]:
        if not 1 <= len(values) <= TWENTY_BATCH_LIMIT:
            raise ValueError(
                f"Twenty-Batch muss 1 bis {TWENTY_BATCH_LIMIT} Einträge enthalten."
            )
        query = (
            f"mutation Batch($data: [{input_name}!]!) {{ "
            f"{mutation_name}(data: $data) {{ {selection} }} }}"
        )
        response = await self._request(
            "POST",
            "/graphql",
            operation=operation,
            operation_kind="write",
            correlation_id=correlation_id,
            json_body={"query": query, "variables": {"data": values}},
        )
        payload = _json_object(response, "GraphQL-Batch")
        if payload.get("errors"):
            raise CrmGatewayError(
                "crm_request_rejected",
                "Twenty hat den CRM-Batch abgewiesen.",
                operation=operation,
                correlation_id=correlation_id,
                retryable=False,
                outcome_unknown=False,
                http_status=response.status_code,
            )
        data = _mapping(payload.get("data"), "GraphQL-Batch.data")
        return _object_list(data.get(mutation_name), mutation_name)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        operation: str,
        operation_kind: OperationKind,
        correlation_id: str,
        leonaid_id: UUID | None = None,
        twenty_id: UUID | None = None,
        params: Mapping[str, str | int] | None = None,
        json_body: JsonObject | None = None,
    ) -> httpx.Response:
        request_id = _correlation_id(correlation_id)
        for attempt in range(self._settings.max_rate_limit_retries + 1):
            await self._rate_limiter.acquire()
            self.requests_sent += 1
            started_at = time.monotonic()
            logger.info(
                "twenty_crm_request_started",
                extra={
                    "operation": operation,
                    "correlationId": request_id,
                    "attempt": attempt + 1,
                    "leonaidId": str(leonaid_id) if leonaid_id else None,
                    "twentyId": str(twenty_id) if twenty_id else None,
                },
            )
            try:
                response = await self._client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers={
                        "X-Request-ID": request_id,
                        "X-Correlation-ID": request_id,
                    },
                )
            except httpx.TimeoutException:
                _log_failure(
                    "crm_timeout",
                    operation,
                    request_id,
                    leonaid_id,
                    twenty_id,
                )
                raise CrmGatewayError(
                    "crm_timeout",
                    "Twenty hat nicht innerhalb des konfigurierten Timeouts geantwortet.",
                    operation=operation,
                    correlation_id=request_id,
                    retryable=True,
                    outcome_unknown=operation_kind == "write",
                    leonaid_id=leonaid_id,
                    twenty_id=twenty_id,
                ) from None
            except httpx.RequestError:
                _log_failure(
                    "crm_unavailable",
                    operation,
                    request_id,
                    leonaid_id,
                    twenty_id,
                )
                raise CrmGatewayError(
                    "crm_unavailable",
                    "Twenty ist derzeit nicht erreichbar.",
                    operation=operation,
                    correlation_id=request_id,
                    retryable=True,
                    outcome_unknown=operation_kind == "write",
                    leonaid_id=leonaid_id,
                    twenty_id=twenty_id,
                ) from None

            logger.info(
                "twenty_crm_request_finished",
                extra={
                    "operation": operation,
                    "correlationId": request_id,
                    "attempt": attempt + 1,
                    "statusCode": response.status_code,
                    "durationMs": round((time.monotonic() - started_at) * 1000),
                    "leonaidId": str(leonaid_id) if leonaid_id else None,
                    "twentyId": str(twenty_id) if twenty_id else None,
                },
            )
            self.last_status_code = response.status_code
            if response.status_code == 429:
                self.rate_limited_responses += 1
                if attempt >= self._settings.max_rate_limit_retries:
                    raise CrmGatewayError(
                        "crm_rate_limited",
                        "Twenty hat das Anfrage-Limit erreicht.",
                        operation=operation,
                        correlation_id=request_id,
                        retryable=True,
                        outcome_unknown=False,
                        leonaid_id=leonaid_id,
                        twenty_id=twenty_id,
                        http_status=429,
                    )
                await asyncio.sleep(self._retry_after(response))
                continue
            if response.status_code == 404:
                return response
            if response.status_code in {401, 403}:
                raise CrmGatewayError(
                    "crm_permission_denied",
                    "Twenty hat den Zugriff verweigert.",
                    operation=operation,
                    correlation_id=request_id,
                    retryable=False,
                    outcome_unknown=False,
                    leonaid_id=leonaid_id,
                    twenty_id=twenty_id,
                    http_status=response.status_code,
                )
            if 400 <= response.status_code < 500:
                raise CrmGatewayError(
                    "crm_request_rejected",
                    "Twenty hat die CRM-Anfrage abgewiesen.",
                    operation=operation,
                    correlation_id=request_id,
                    retryable=False,
                    outcome_unknown=False,
                    leonaid_id=leonaid_id,
                    twenty_id=twenty_id,
                    http_status=response.status_code,
                )
            if response.status_code >= 500:
                raise CrmGatewayError(
                    "crm_unavailable",
                    "Twenty konnte die CRM-Anfrage nicht verarbeiten.",
                    operation=operation,
                    correlation_id=request_id,
                    retryable=True,
                    outcome_unknown=operation_kind == "write",
                    leonaid_id=leonaid_id,
                    twenty_id=twenty_id,
                    http_status=response.status_code,
                )
            return response
        raise AssertionError("Rate-Limit-Schleife muss terminieren.")

    def _retry_after(self, response: httpx.Response) -> float:
        return rate_limit_wait_seconds(
            response.headers,
            now=time.time(),
            cap=self._settings.max_retry_after_seconds,
        )


def rate_limit_wait_seconds(
    headers: Mapping[str, str], *, now: float, cap: float
) -> float:
    """Seconds to wait after a Twenty 429.

    Twenty sends ``Retry-After: 1`` for both of its buckets, also when the
    per-minute bucket (100 requests per key) is spent. Then only
    ``X-RateLimit-Reset`` (epoch seconds) tells when requests pass again, so
    an exhausted bucket waits until that reset, capped at ``cap``.
    """
    try:
        seconds = float(headers.get("Retry-After", "1"))
    except ValueError:
        seconds = 1.0
    if headers.get("X-RateLimit-Remaining", "").strip() == "0":
        try:
            seconds = max(seconds, float(headers.get("X-RateLimit-Reset", "")) - now)
        except ValueError:
            pass
    return min(max(seconds, 0.1), cap)


def _correlation_id(value: str) -> str:
    normalized = value.strip()
    if not normalized or len(normalized) > 128:
        raise ValueError("correlation_id muss 1 bis 128 Zeichen enthalten.")
    if any(character.isspace() or ord(character) < 32 for character in normalized):
        raise ValueError(
            "correlation_id darf keine Leer- oder Steuerzeichen enthalten."
        )
    return normalized


def _search_text(value: str, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label} darf nicht leer sein.")
    if len(normalized) > 200:
        raise ValueError(f"{label} darf höchstens 200 Zeichen enthalten.")
    return normalized


def _contains_filter(field_name: str, value: str) -> str:
    return f"{field_name}[ilike]:{json.dumps(f'%{value}%', ensure_ascii=False)}"


def _next_word_filter(field_name: str, value: str) -> str:
    # Match keys hold only a-z, 0-9 and spaces: no LIKE wildcard to escape.
    return f"{field_name}[ilike]:{json.dumps(f'{value} %')}"


def _equals_filter(field_name: str, value: str) -> str:
    return f"{field_name}[eq]:{json.dumps(value, ensure_ascii=False)}"


def _greater_or_equal_filter(field_name: str, value: str) -> str:
    return f"{field_name}[gte]:{json.dumps(value)}"


def _in_filter(field_name: str, values: Sequence[UUID]) -> str:
    # Twenty splits the list at commas and rejects items with whitespace.
    encoded = json.dumps([str(value) for value in values], separators=(",", ":"))
    return f"{field_name}[in]:{encoded}"


def _in_text_filter(field_name: str, values: Sequence[str]) -> str:
    # Same wire form as _in_filter; e-mail addresses carry no comma or space.
    encoded = json.dumps(list(values), separators=(",", ":"), ensure_ascii=False)
    return f"{field_name}[in]:{encoded}"


def _email_key(email: str | None) -> str:
    return (email or "").strip().lower()


def _instant(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("updated_since muss eine Zeitzone besitzen.")
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def _match_key(value: str) -> str:
    if not value or len(value) > MATCH_KEY_MAX_LENGTH:
        raise ValueError(
            f"Match-Schlüssel muss 1 bis {MATCH_KEY_MAX_LENGTH} Zeichen enthalten."
        )
    if normalize_match_name(value) != value:
        raise ValueError("Match-Schlüssel ist nicht normalisiert.")
    return value


def _stored_match_key(record: Mapping[str, Any]) -> str | None:
    return _wire_optional(record.get(MATCH_KEY_FIELD))


def _expected_match_key(
    collection: Literal["companies", "people"],
    record: Mapping[str, Any],
) -> str | None:
    """Return the key of the record's current name, or None for an empty name."""

    if collection == "companies":
        name = record.get("name")
        key = company_match_key(name if isinstance(name, str) else "")
    else:
        name_value = record.get("name")
        name_parts = name_value if isinstance(name_value, Mapping) else {}
        given = name_parts.get("firstName")
        family = name_parts.get("lastName")
        key = person_match_key(
            given if isinstance(given, str) else "",
            family if isinstance(family, str) else "",
        )
    return key or None


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CrmGatewayError(
            "crm_response_invalid",
            f"Twenty lieferte ein ungültiges Format für {label}.",
            operation="parse_response",
            correlation_id="internal:response",
            retryable=False,
            outcome_unknown=False,
        )
    return value


def _json_object(response: httpx.Response, label: str) -> JsonObject:
    try:
        value = response.json()
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise CrmGatewayError(
            "crm_response_invalid",
            f"Twenty lieferte kein JSON-Objekt für {label}.",
            operation="parse_response",
            correlation_id="internal:response",
            retryable=False,
            outcome_unknown=False,
            http_status=response.status_code,
        )
    return value


def _object_list(value: object, label: str) -> list[JsonObject]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise CrmGatewayError(
            "crm_response_invalid",
            f"Twenty lieferte keine Liste für {label}.",
            operation="parse_response",
            correlation_id="internal:response",
            retryable=False,
            outcome_unknown=False,
        )
    result: list[JsonObject] = []
    for item in value:
        if not isinstance(item, dict):
            raise CrmGatewayError(
                "crm_response_invalid",
                f"Twenty lieferte einen ungültigen Datensatz für {label}.",
                operation="parse_response",
                correlation_id="internal:response",
                retryable=False,
                outcome_unknown=False,
            )
        result.append(item)
    return result


def _single_record(response: httpx.Response, singular_name: str) -> JsonObject:
    payload = _json_object(response, f"{singular_name}-Response")
    data = _mapping(payload.get("data", payload), f"{singular_name}-Response.data")
    nested = data.get(singular_name)
    if isinstance(nested, dict):
        return nested
    if len(data) == 1:
        only_value = next(iter(data.values()))
        if isinstance(only_value, dict):
            return only_value
    return dict(data)


def _uuid(value: object, label: str) -> UUID:
    try:
        return UUID(str(value))
    except (AttributeError, ValueError):
        raise CrmGatewayError(
            "crm_response_invalid",
            f"Twenty lieferte keine gültige UUID für {label}.",
            operation="parse_response",
            correlation_id="internal:response",
            retryable=False,
            outcome_unknown=False,
        ) from None


def _company_to_wire(company: CompanyData) -> JsonObject:
    return {
        "name": company.name,
        "address": _address_to_wire(company.address),
        MATCH_KEY_FIELD: company_match_key(company.name) or None,
    }


def _company_update_to_wire(update: CompanyUpdate) -> JsonObject:
    result: JsonObject = {}
    if update.name is not None:
        result["name"] = update.name
        result[MATCH_KEY_FIELD] = company_match_key(update.name) or None
    if update.address is not None:
        result["address"] = _address_to_wire(update.address)
    return result


def _address_to_wire(address: PostalAddress) -> JsonObject:
    return {
        "addressStreet1": address.street_line_1 or "",
        "addressStreet2": address.street_line_2 or "",
        "addressPostcode": address.postal_code or "",
        "addressCity": address.city or "",
        "addressState": address.state or "",
        "addressCountry": address.country or "",
    }


def _emails_to_wire(email: str | None, *, email_in_use: bool) -> JsonObject:
    """Twenty holds each primary e-mail on one person only (unique index).

    An address another person already holds is kept as an additional e-mail,
    so the person is created and keeps it; the buyer snapshot and all mails
    use the address as entered.
    """
    if email and email_in_use:
        return {"primaryEmail": "", "additionalEmails": [email]}
    return {"primaryEmail": email or "", "additionalEmails": []}


def _person_to_wire(person: PersonData, *, email_in_use: bool = False) -> JsonObject:
    result: JsonObject = {
        "name": {
            "firstName": person.given_name,
            "lastName": person.family_name,
        },
        "emails": _emails_to_wire(person.email, email_in_use=email_in_use),
        MATCH_KEY_FIELD: (
            person_match_key(person.given_name, person.family_name) or None
        ),
    }
    if person.company_twenty_id is not None:
        result["companyId"] = str(person.company_twenty_id)
    if person.phone is not None:
        result["phones"] = {
            "primaryPhoneNumber": person.phone,
            "additionalPhones": [],
        }
    return result


def _person_update_to_wire(
    update: PersonUpdate, *, email_in_use: bool = False
) -> JsonObject:
    result: JsonObject = {}
    if update.given_name is not None or update.family_name is not None:
        name: JsonObject = {}
        if update.given_name is not None:
            name["firstName"] = update.given_name
        if update.family_name is not None:
            name["lastName"] = update.family_name
        result["name"] = name
        if update.given_name is not None and update.family_name is not None:
            # A partial rename is completed by the follow-up key check.
            result[MATCH_KEY_FIELD] = (
                person_match_key(update.given_name, update.family_name) or None
            )
    if update.email is not None:
        result["emails"] = _emails_to_wire(update.email, email_in_use=email_in_use)
    if update.company_twenty_id is not None:
        result["companyId"] = str(update.company_twenty_id)
    if update.phone is not None:
        result["phones"] = {
            "primaryPhoneNumber": update.phone,
            "additionalPhones": [],
        }
    return result


def _collection(kind: CrmPartyKind) -> Literal["companies", "people"]:
    return "companies" if kind is CrmPartyKind.COMPANY else "people"


def _sponsor_parties(
    kind: CrmPartyKind, records: Sequence[Mapping[str, Any]]
) -> tuple[SponsorParty, ...]:
    """Name and city per record; a record without a name is left out.

    Read from the wire, not through ``CompanyData``/``PersonData``: one
    record with an empty name must not fail the whole page.
    """

    parties: list[SponsorParty] = []
    for record in records:
        city: str | None = None
        if kind is CrmPartyKind.COMPANY:
            name_value = record.get("name")
            name = name_value if isinstance(name_value, str) else ""
            address = record.get("address")
            if isinstance(address, Mapping):
                city = _wire_optional(address.get("addressCity"))
        else:
            parts_value = record.get("name")
            parts = parts_value if isinstance(parts_value, Mapping) else {}
            name = " ".join(
                part
                for part in (parts.get("firstName"), parts.get("lastName"))
                if isinstance(part, str)
            )
        if not name.strip():
            continue
        parties.append(
            SponsorParty(
                key=PartyKey(kind, _uuid(record.get("id"), f"{kind.value}.id")),
                display_name=name,
                city=city,
            )
        )
    return tuple(parties)


def _company_from_wire(value: Mapping[str, Any]) -> CompanyRecord:
    address_value = value.get("address")
    address = address_value if isinstance(address_value, Mapping) else {}
    return CompanyRecord(
        twenty_id=_uuid(value.get("id"), "company.id"),
        data=CompanyData(
            name=str(value.get("name", "")),
            address=PostalAddress(
                street_line_1=_wire_optional(address.get("addressStreet1")),
                street_line_2=_wire_optional(address.get("addressStreet2")),
                postal_code=_wire_optional(address.get("addressPostcode")),
                city=_wire_optional(address.get("addressCity")),
                state=_wire_optional(address.get("addressState")),
                country=_wire_optional(address.get("addressCountry")),
            ),
        ),
    )


def _person_from_wire(value: Mapping[str, Any]) -> PersonRecord:
    name_value = value.get("name")
    name = name_value if isinstance(name_value, Mapping) else {}
    emails_value = value.get("emails")
    emails = emails_value if isinstance(emails_value, Mapping) else {}
    phones_value = value.get("phones")
    phones = phones_value if isinstance(phones_value, Mapping) else {}
    company_id = value.get("companyId")
    if company_id is None:
        company_value = value.get("company")
        if isinstance(company_value, Mapping):
            company_id = company_value.get("id")
    return PersonRecord(
        twenty_id=_uuid(value.get("id"), "person.id"),
        data=PersonData(
            given_name=str(name.get("firstName", "")),
            family_name=str(name.get("lastName", "")),
            email=_email_from_wire(emails),
            company_twenty_id=(
                None
                if company_id in {None, ""}
                else _uuid(company_id, "person.company")
            ),
            phone=_phone_from_wire(phones),
        ),
    )


def _email_from_wire(value: Mapping[str, Any]) -> str | None:
    primary = _wire_optional(value.get("primaryEmail"))
    if primary is not None:
        return primary
    additional = value.get("additionalEmails")
    if isinstance(additional, list):
        for item in additional:
            email = _wire_optional(item)
            if email is not None:
                return email
    return None


def _phone_from_wire(value: Mapping[str, Any]) -> str | None:
    number = _wire_optional(value.get("primaryPhoneNumber"))
    if number is None:
        return None
    if number.startswith("+"):
        return number
    calling_code = _wire_optional(value.get("primaryPhoneCallingCode"))
    if calling_code is None or not calling_code.startswith("+"):
        return None
    return f"{calling_code}{number.lstrip('0')}"


def _wire_optional(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _receipt(
    leonaid_id: UUID,
    twenty_id: UUID,
    kind: CrmPartyKind,
    correlation_id: str,
) -> CrmSyncReceipt:
    receipt = CrmSyncReceipt(
        leonaid_id=leonaid_id,
        twenty_id=twenty_id,
        party_kind=kind,
        status=CrmSyncStatus.SYNCED,
        correlation_id=_correlation_id(correlation_id),
    )
    logger.info(
        "twenty_crm_sync_succeeded",
        extra={
            "correlationId": receipt.correlation_id,
            "leonaidId": str(receipt.leonaid_id),
            "twentyId": str(receipt.twenty_id),
            "partyKind": receipt.party_kind.value,
            "syncStatus": receipt.status.value,
        },
    )
    return receipt


def _log_failure(
    code: str,
    operation: str,
    correlation_id: str,
    leonaid_id: UUID | None,
    twenty_id: UUID | None,
) -> None:
    logger.warning(
        "twenty_crm_request_failed",
        extra={
            "errorCode": code,
            "operation": operation,
            "correlationId": correlation_id,
            "leonaidId": str(leonaid_id) if leonaid_id else None,
            "twentyId": str(twenty_id) if twenty_id else None,
        },
    )


def _with_completed(
    error: CrmGatewayError,
    completed: tuple[CrmSyncReceipt, ...],
) -> CrmGatewayError:
    return CrmGatewayError(
        error.code,
        error.message,
        operation=error.operation,
        correlation_id=error.correlation_id,
        retryable=error.retryable,
        outcome_unknown=error.outcome_unknown,
        leonaid_id=error.leonaid_id,
        twenty_id=error.twenty_id,
        http_status=error.http_status,
        completed=completed,
    )


def _company_selection() -> str:
    return (
        "id name address { addressStreet1 addressStreet2 addressPostcode "
        "addressCity addressState addressCountry }"
    )


def _person_selection() -> str:
    return (
        "id name { firstName lastName } emails { primaryEmail additionalEmails } "
        "companyId"
    )
