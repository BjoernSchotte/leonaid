"""Legal configuration service rules.

An admin app from before the Impressum fields must not clear them, and one
system admin may approve and activate her own draft (ADR-0018).
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from leonaid.application.legal_configuration import (
    LegalConfigurationService,
    generated_evidence_id,
)
from leonaid.domain.document_logos import DocumentLogo
from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.identity import (
    AccountStatus,
    GlobalRole,
    IdentityPrincipal,
    UserAccount,
)
from leonaid.domain.legal_configuration import (
    LegalConfigurationApproval,
    LegalConfigurationDraft,
    LegalConfigurationState,
    LegalConfigurationVersion,
)

from leonaid.entrypoints.fastapi.routes.legal_configuration import omitted_draft_fields
from leonaid.entrypoints.fastapi.schemas import (
    ApproveLegalConfigurationRequest,
    SaveLegalConfigurationDraftRequest,
)

from .test_donations import body as receiving_body
from .test_legal_configuration import valid_draft

NOW = datetime(2026, 11, 7, tzinfo=timezone.utc)


class Repository:
    def __init__(self, active: LegalConfigurationDraft | None) -> None:
        self.active = (
            LegalConfigurationVersion(
                id=uuid4(),
                version=1,
                configuration=active,
                created_by_user_id=uuid4(),
                created_by_display_name="Simone System",
                created_at=NOW,
            )
            if active is not None
            else None
        )
        self.saved: LegalConfigurationDraft | None = None

    async def state(self) -> LegalConfigurationState:
        return LegalConfigurationState(
            revision=2, draft=None, active=self.active, draft_approval=None
        )

    async def save_draft(
        self, *, configuration: LegalConfigurationDraft, **_: object
    ) -> LegalConfigurationState:
        self.saved = configuration
        return await self.state()


def admin() -> IdentityPrincipal:
    user_id: UUID = uuid4()
    return IdentityPrincipal(
        account=UserAccount(
            user_id, f"{user_id}@example.test", "Klara", AccountStatus.ACTIVE
        ),
        global_roles=frozenset({GlobalRole.SYSTEM_ADMIN}),
        action_memberships=(),
    )


def without_imprint() -> LegalConfigurationDraft:
    return replace(
        valid_draft(),
        legal_form=None,
        imprint_representatives=None,
        imprint_phone=None,
        imprint_email=None,
        imprint_register_court=None,
        imprint_register_number=None,
        imprint_vat_id=None,
        privacy_policy_text=None,
        member_privacy_notice_text=None,
    )


@pytest.mark.asyncio
async def test_omitted_later_fields_keep_the_previous_values() -> None:
    previous = replace(
        valid_draft(),
        imprint_vat_id="DE123456789",
        imprint_email="vorstand@lions-musterstadt.de",
    )
    repository = Repository(previous)
    service = LegalConfigurationService(repository, production=False)  # type: ignore[arg-type]

    await service.save_draft(
        admin(),
        configuration=without_imprint(),
        expected_revision=2,
        request_id="req-legal-carry",
        omitted_fields=frozenset(
            {
                "legal_form",
                "imprint_representatives",
                "imprint_phone",
                "imprint_email",
                "imprint_register_court",
                "imprint_register_number",
                "imprint_vat_id",
                "privacy_policy_text",
                "member_privacy_notice_text",
                # Not a later field: never carried over.
                "bic",
            }
        ),
    )

    saved = repository.saved
    assert saved is not None
    assert saved.legal_form == previous.legal_form is not None
    assert saved.imprint_representatives == previous.imprint_representatives
    assert saved.imprint_phone == previous.imprint_phone
    assert saved.imprint_email == previous.imprint_email is not None
    assert saved.imprint_register_number == "VR 1234"
    assert saved.imprint_vat_id == "DE123456789"
    assert saved.privacy_policy_text == previous.privacy_policy_text
    assert saved.member_privacy_notice_text == previous.member_privacy_notice_text


@pytest.mark.asyncio
async def test_sent_empty_values_clear_the_fields() -> None:
    repository = Repository(valid_draft())
    service = LegalConfigurationService(repository, production=False)  # type: ignore[arg-type]

    await service.save_draft(
        admin(),
        configuration=without_imprint(),
        expected_revision=2,
        request_id="req-legal-clear",
    )

    saved = repository.saved
    assert saved is not None
    assert saved.imprint_representatives is None
    assert saved.privacy_policy_text is None


def test_the_route_reports_omitted_fields_not_null_ones() -> None:
    body = draft_request_body()
    request = SaveLegalConfigurationDraftRequest.model_validate(body)
    omitted = set(type(request).model_fields) - request.model_fields_set
    assert "imprint_phone" in omitted
    assert "privacy_policy_text" in omitted
    assert "imprint_vat_id" not in omitted


def receiving_body_request(**changes: object) -> dict[str, object]:
    value = receiving_body()
    payload = {
        key: value
        for key, value in value.payload().items()
        if key not in {"logo", "legalNameAddition"}
    }
    return {**payload, **changes}


@pytest.mark.parametrize(
    ("donations", "expected"),
    (
        # An admin app from before the field: keep the previous line.
        (receiving_body_request(), {"donations.legal_name_addition"}),
        # Sent as null or as a value: the client decides.
        (receiving_body_request(legalNameAddition=None), set()),
        (receiving_body_request(legalNameAddition="das Hilfswerk"), set()),
    ),
)
def test_the_route_reports_an_omitted_legal_name_addition(
    donations: dict[str, object], expected: set[str]
) -> None:
    request = SaveLegalConfigurationDraftRequest.model_validate(
        {**draft_request_body(), "donations": donations}
    )
    omitted = omitted_draft_fields(request)
    assert "donations.logo" in omitted and "issuer.logo" in omitted
    assert omitted & {"donations.legal_name_addition"} == expected
    assert request.donations is not None
    if "legalNameAddition" in donations:
        assert request.donations.legal_name_addition == donations["legalNameAddition"]


def test_the_legal_name_addition_is_at_most_200_characters() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SaveLegalConfigurationDraftRequest.model_validate(
            {
                **draft_request_body(),
                "donations": receiving_body_request(legalNameAddition="x" * 201),
            }
        )


def draft_request_body() -> dict[str, object]:
    return {
        "expectedRevision": 2,
        "issuer": {
            "legalName": "Lions Hilfswerk Augsburg e.V.",
            "streetLine1": "Löwenweg 12",
            "postalCode": "86150",
            "city": "Augsburg",
            "taxIdentifier": "103/123/45678",
            "email": "rechnung@hilfswerk.test",
        },
        "bankAccountHolder": "Lions Hilfswerk Augsburg e.V.",
        "iban": "DE89370400440532013000",
        "taxTreatment": "tax_exempt",
        "taxRateBasisPoints": 0,
        "taxNote": "Steuerbefreit laut Prüfung.",
        "numberPrefix": "KT",
        "numberWidth": 5,
        "paymentTermsDays": 14,
        "publicOrderLegalBasis": "Vertragserfüllung der Bestellung.",
        "publicOrderNoticeText": "Wir verarbeiten die Daten nur zur Bestellung.",
        "consentTextVersion": "public-order-v1",
        "privacyContactEmail": "datenschutz@hilfswerk.test",
        "retention": {
            "invoiceDays": 3650,
            "commitmentDays": 3650,
            "contactDays": 730,
            "consentEvidenceDays": 3650,
            "auditDays": 3650,
        },
        "eInvoiceDecision": "pending",
        "taxEvidenceId": "STEUER-1",
        "privacyEvidenceId": "DATENSCHUTZ-1",
        # Sent explicitly as null: clear it.
        "imprintVatId": None,
    }


def logo(seed: str) -> DocumentLogo:
    return DocumentLogo(
        sha256=hashlib.sha256(seed.encode()).hexdigest(),
        media_type="image/png",
        width=480,
        height=120,
        size_bytes=1_234,
    )


def with_logos(
    issuer: DocumentLogo | None, body: DocumentLogo | None
) -> LegalConfigurationDraft:
    draft = valid_draft()
    return replace(
        draft,
        issuer=replace(draft.issuer, logo=issuer),
        donations=receiving_body(logo=body),
    )


@pytest.mark.asyncio
async def test_omitted_logos_keep_the_previous_ones() -> None:
    previous = with_logos(logo("verein"), logo("empfaenger"))
    repository = Repository(previous)
    service = LegalConfigurationService(repository, production=False)  # type: ignore[arg-type]

    await service.save_draft(
        admin(),
        configuration=with_logos(None, None),
        expected_revision=2,
        request_id="req-legal-logo-carry",
        omitted_fields=frozenset({"issuer.logo", "donations.logo"}),
    )

    saved = repository.saved
    assert saved is not None and saved.donations is not None
    assert saved.issuer.logo == logo("verein")
    assert saved.donations.logo == logo("empfaenger")


@pytest.mark.asyncio
async def test_sent_logos_replace_or_remove_the_previous_ones() -> None:
    repository = Repository(with_logos(logo("verein"), logo("empfaenger")))
    service = LegalConfigurationService(repository, production=False)  # type: ignore[arg-type]

    await service.save_draft(
        admin(),
        configuration=with_logos(logo("neu"), None),
        expected_revision=2,
        request_id="req-legal-logo-replace",
    )

    saved = repository.saved
    assert saved is not None and saved.donations is not None
    assert saved.issuer.logo == logo("neu")
    assert saved.donations.logo is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "code"),
    (
        ("issuer", "legal_iban_checksum_invalid"),
        ("donations", "donation_body_iban_checksum_invalid"),
    ),
)
async def test_a_new_draft_refuses_an_iban_with_a_wrong_check_digit(
    field: str, code: str
) -> None:
    repository = Repository(None)
    service = LegalConfigurationService(repository, production=False)  # type: ignore[arg-type]
    draft = with_logos(None, None)
    wrong = "DE02120300000000202052"
    if field == "issuer":
        draft = replace(draft, iban=wrong)
    else:
        assert draft.donations is not None
        draft = replace(draft, donations=replace(draft.donations, iban=wrong))

    with pytest.raises(DomainInvariantError) as error:
        await service.save_draft(
            admin(),
            configuration=draft,
            expected_revision=2,
            request_id="req-legal-iban",
        )

    assert error.value.code == code
    assert repository.saved is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sent", "omitted", "kept"),
    (
        # An admin app from before the field: the previous line stays.
        (None, frozenset({"donations.legal_name_addition"}), "das Hilfswerk"),
        # Sent: replaced; sent as null or empty: removed.
        ("die Stiftung", frozenset(), "die Stiftung"),
        (None, frozenset(), None),
        ("  ", frozenset(), None),
    ),
)
async def test_the_legal_name_addition_is_carried_only_when_omitted(
    sent: str | None, omitted: frozenset[str], kept: str | None
) -> None:
    previous = replace(
        valid_draft(), donations=receiving_body(legal_name_addition="das Hilfswerk")
    )
    repository = Repository(previous)
    service = LegalConfigurationService(repository, production=False)  # type: ignore[arg-type]

    await service.save_draft(
        admin(),
        configuration=replace(
            valid_draft(), donations=receiving_body(legal_name_addition=sent)
        ),
        expected_revision=2,
        request_id="req-legal-name-addition",
        omitted_fields=omitted,
    )

    saved = repository.saved
    assert saved is not None and saved.donations is not None
    assert saved.donations.legal_name_addition == kept
    assert saved.donations.legal_name == previous.donations.legal_name  # type: ignore[union-attr]


def test_the_route_reports_omitted_logos() -> None:
    from leonaid.entrypoints.fastapi.schemas import (
        LegalIssuerRequest,
        ReceivingBodyRequest,
    )

    assert "logo" in LegalIssuerRequest.model_fields
    assert "logo" in ReceivingBodyRequest.model_fields
    assert "legal_name_addition" in ReceivingBodyRequest.model_fields


class DraftRepository:
    """One open draft by `author`; approve and activate record their actor."""

    def __init__(self, author: IdentityPrincipal) -> None:
        self.draft = LegalConfigurationVersion(
            id=uuid4(),
            version=7,
            configuration=valid_draft(),
            created_by_user_id=author.account.id,
            created_by_display_name=author.account.display_name,
            created_at=NOW,
        )
        self.approval: LegalConfigurationApproval | None = None
        self.approve_calls: list[dict[str, object]] = []
        self.activated_by: UUID | None = None

    async def state(self) -> LegalConfigurationState:
        return LegalConfigurationState(
            revision=3, draft=self.draft, active=None, draft_approval=self.approval
        )

    async def approve(self, **call: object) -> LegalConfigurationState:
        self.approve_calls.append(call)
        self.approval = LegalConfigurationApproval(
            version_id=self.draft.id,
            approved_by_user_id=call["actor_user_id"],  # type: ignore[arg-type]
            approved_by_display_name="Klara",
            evidence_id=call["evidence_id"],  # type: ignore[arg-type]
            approved_at=call["occurred_at"],  # type: ignore[arg-type]
        )
        return await self.state()

    async def activate(
        self, *, actor_user_id: UUID, **_: object
    ) -> LegalConfigurationState:
        self.activated_by = actor_user_id
        return await self.state()


@pytest.mark.asyncio
async def test_the_author_approves_and_activates_alone() -> None:
    author = admin()
    repository = DraftRepository(author)
    service = LegalConfigurationService(repository, production=False)  # type: ignore[arg-type]

    await service.approve(
        author,
        version_id=repository.draft.id,
        evidence_id=None,
        expected_revision=3,
        request_id="req-legal-self",
    )
    await service.activate(
        author,
        version_id=repository.draft.id,
        expected_revision=4,
        request_id="req-legal-self",
    )

    (call,) = repository.approve_calls
    assert call["actor_user_id"] == author.account.id
    occurred_at = call["occurred_at"]
    assert isinstance(occurred_at, datetime)
    assert call["evidence_id"] == generated_evidence_id(7, occurred_at)
    assert repository.activated_by == author.account.id


@pytest.mark.asyncio
async def test_an_explicit_evidence_id_is_kept() -> None:
    author = admin()
    repository = DraftRepository(author)
    service = LegalConfigurationService(repository, production=False)  # type: ignore[arg-type]

    await service.approve(
        author,
        version_id=repository.draft.id,
        evidence_id="FREIGABE-2026-01",
        expected_revision=3,
        request_id="req-legal-explicit",
    )

    assert repository.approve_calls[0]["evidence_id"] == "FREIGABE-2026-01"


def test_the_generated_evidence_id_uses_the_berlin_date() -> None:
    # 23:30 UTC on 31 December is already 1 January in Berlin.
    late = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)
    assert generated_evidence_id(2, late) == "EVID-LEG-002-20270101"
    assert generated_evidence_id(12, NOW) == "EVID-LEG-012-20261107"


def test_the_approval_request_may_omit_the_evidence_id() -> None:
    request = ApproveLegalConfigurationRequest.model_validate({"expectedRevision": 3})
    assert request.evidence_id is None
