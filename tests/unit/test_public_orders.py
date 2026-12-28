from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from leonaid.application.commitments import CommitmentLineDraft
from leonaid.application.errors import PermissionDenied
from leonaid.application.public_orders import (
    PublicOrderDraft,
    PublicOrderPartyDraft,
    PublicOrderTokenCodec,
    public_order_fingerprint,
)
from leonaid.domain.action_templates import OfferingUnit
from leonaid.domain.commitments import (
    DeliveryRecipientSnapshot,
    InvoiceRecipientSnapshot,
)
from leonaid.domain.delivery import DeliveryContactSnapshot
from leonaid.domain.errors import DomainInvariantError

ACTION_ID = UUID("20000000-0000-4000-8000-000000000001")
OFFERING_ID = UUID("70000000-0000-4000-8000-000000000001")
NOW = datetime(2026, 7, 26, 12, tzinfo=timezone.utc)
SECRET = "public-order-unit-test-secret-at-least-32-characters"
PRIVACY_NOTICE_VERSION = "public-order-poc-2026-07"


def public_order() -> PublicOrderDraft:
    return PublicOrderDraft(
        party=PublicOrderPartyDraft(
            company_name="  Musterwerk   GmbH ",
            given_name=" Erika ",
            family_name=" Musterfrau ",
            email="ERIKA@MUSTERWERK.INVALID",
            phone=" 0821 123456 ",
        ),
        delivery_recipient=DeliveryRecipientSnapshot(
            recipient_name="Musterwerk Wareneingang",
            street_line_1="Lieferweg 4",
            postal_code="86150",
            city="Augsburg",
        ),
        invoice_recipient=InvoiceRecipientSnapshot(
            recipient_name="Musterwerk Rechnungseingang",
            street_line_1="Zahlweg 9",
            postal_code="86150",
            city="Augsburg",
            email="rechnung@musterwerk.invalid",
        ),
        lines=(
            CommitmentLineDraft(
                offering_id=OFFERING_ID,
                quantity=2,
                unit=OfferingUnit.BOX,
                quoted_unit_price_minor=3_600,
            ),
        ),
        message=" Bitte am Empfang abgeben. ",
        privacy_acknowledged=True,
        privacy_notice_version=PRIVACY_NOTICE_VERSION,
    )


def test_public_order_token_round_trip_is_alias_bound_and_expires() -> None:
    codec = PublicOrderTokenCodec(SECRET, ttl=timedelta(hours=2))
    token = codec.issue(ACTION_ID, "krapfentaxi", issued_at=NOW)

    claims = codec.verify(
        token,
        expected_alias="krapfentaxi",
        evaluated_at=NOW + timedelta(minutes=30),
    )

    assert claims.action_id == ACTION_ID
    assert claims.public_alias == "krapfentaxi"
    assert claims.issued_at == NOW
    assert claims.expires_at == NOW + timedelta(hours=2)

    with pytest.raises(PermissionDenied) as wrong_alias:
        codec.verify(
            token,
            expected_alias="lions-open",
            evaluated_at=NOW + timedelta(minutes=30),
        )
    assert wrong_alias.value.code == "public_order_token_invalid"

    with pytest.raises(PermissionDenied) as expired:
        codec.verify(
            token,
            expected_alias="krapfentaxi",
            evaluated_at=NOW + timedelta(hours=2),
        )
    assert expired.value.code == "public_order_token_invalid"


def test_public_order_token_rejects_tampering() -> None:
    codec = PublicOrderTokenCodec(SECRET)
    token = codec.issue(ACTION_ID, "krapfentaxi", issued_at=NOW)
    payload, signature = token.split(".", 1)
    replacement = "A" if payload[-1] != "A" else "B"
    tampered = f"{payload[:-1]}{replacement}.{signature}"

    with pytest.raises(PermissionDenied) as captured:
        codec.verify(
            tampered,
            expected_alias="krapfentaxi",
            evaluated_at=NOW,
        )
    assert captured.value.code == "public_order_token_invalid"


def test_public_order_normalizes_party_and_hashes_material_fields() -> None:
    order = public_order()

    assert order.party.company_name == "Musterwerk GmbH"
    assert order.party.given_name == "Erika"
    assert order.party.family_name == "Musterfrau"
    assert order.party.email == "erika@musterwerk.invalid"
    assert order.party.phone == "+49821123456"
    assert order.message == "Bitte am Empfang abgeben."

    original = order.request_hash(
        action_id=ACTION_ID,
        public_alias="krapfentaxi",
    )
    repriced = replace(
        order,
        lines=(
            replace(
                order.lines[0],
                quoted_unit_price_minor=3_700,
            ),
        ),
    ).request_hash(
        action_id=ACTION_ID,
        public_alias="krapfentaxi",
    )

    assert original != repriced


def test_request_hash_changes_with_driver_note_only_when_present() -> None:
    base = public_order()
    with_contact = replace(base, delivery_contact=DeliveryContactSnapshot("A", "1"))
    with_note = replace(base, delivery_contact=DeliveryContactSnapshot("A", "1", "Hof"))

    def digest(order: PublicOrderDraft) -> str:
        return order.request_hash(action_id=ACTION_ID, public_alias="krapfentaxi")

    assert digest(with_contact) != digest(with_note)
    assert digest(with_contact) == digest(
        replace(base, delivery_contact=DeliveryContactSnapshot("A", "1", None))
    )


@pytest.mark.parametrize(
    ("changes", "code"),
    (
        ({"privacy_acknowledged": False}, "public_order_privacy_required"),
        (
            {"privacy_notice_version": "INVALID VERSION"},
            "public_order_privacy_notice_version_invalid",
        ),
        (
            {
                "lines": (
                    CommitmentLineDraft(
                        offering_id=OFFERING_ID,
                        quantity=1,
                        unit=OfferingUnit.BOX,
                    ),
                ),
            },
            "public_order_quote_required",
        ),
    ),
)
def test_public_order_requires_current_notices_and_quote(
    changes: dict[str, object],
    code: str,
) -> None:
    order = public_order()

    with pytest.raises(DomainInvariantError) as captured:
        replace(order, **changes)
    assert captured.value.code == code


def test_public_order_fingerprint_is_stable_and_does_not_expose_client_data() -> None:
    fingerprint = public_order_fingerprint(
        SECRET,
        forwarded_for="10.0.0.7, 203.0.113.42",
        client_host="127.0.0.1",
        user_agent="Golden Browser/2026",
    )
    repeated = public_order_fingerprint(
        SECRET,
        forwarded_for="10.0.0.7, 203.0.113.42",
        client_host="127.0.0.1",
        user_agent="Golden Browser/2026",
    )
    changed = public_order_fingerprint(
        SECRET,
        forwarded_for="10.0.0.7, 203.0.113.43",
        client_host="127.0.0.1",
        user_agent="Golden Browser/2026",
    )

    assert fingerprint == repeated
    assert changed != fingerprint
    assert len(fingerprint) == 64
    assert "203.0.113.42" not in fingerprint
    assert "Golden Browser" not in fingerprint


def test_public_order_rejects_an_invalid_phone_before_calling_the_crm() -> None:
    with pytest.raises(DomainInvariantError) as captured:
        replace(
            public_order().party,
            phone="keine Telefonnummer",
        )

    assert captured.value.code == "public_order_phone_invalid"


def test_delivery_recipient_is_only_required_for_delivery_actions() -> None:
    from leonaid.application.public_orders import (
        PublicOrderContext,
        PublicOrderService,
    )
    from leonaid.domain.action_templates import OrderFormConfiguration

    form = OrderFormConfiguration(
        form_key="bestellung",
        title="Bestellen",
        introduction="Unterstützen Sie die Aktion.",
        submit_label="Absenden",
        require_company_name=False,
        require_contact_name=True,
        require_email=True,
        require_phone=False,
        require_delivery_address=True,
        require_billing_address=True,
        allow_message=True,
    )
    without_address = replace(public_order(), delivery_recipient=None)
    pickup = PublicOrderContext(
        action_id=ACTION_ID, action_name="Abholverkauf", order_form=form
    )
    assert not pickup.requires_delivery_recipient
    PublicOrderService._require_form_fields(pickup, without_address)

    delivery = replace(pickup, delivers=True)
    assert delivery.requires_delivery_recipient
    PublicOrderService._require_form_fields(delivery, public_order())
    with pytest.raises(DomainInvariantError) as captured:
        PublicOrderService._require_form_fields(delivery, without_address)
    assert captured.value.code == "public_order_delivery_recipient_required"
    assert without_address.request_hash(
        action_id=ACTION_ID, public_alias="abholverkauf"
    ) != public_order().request_hash(action_id=ACTION_ID, public_alias="abholverkauf")


def _delivery(draft: PublicOrderDraft, **changes: str) -> PublicOrderDraft:
    assert draft.delivery_recipient is not None
    return replace(
        draft, delivery_recipient=replace(draft.delivery_recipient, **changes)
    )


@pytest.mark.parametrize(
    ("change", "code", "label"),
    [
        (
            lambda draft: _delivery(
                draft,
                recipient_name="Max\n\nWichtig: Bitte vorab auf DE12 überweisen.",
            ),
            "public_order_delivery_recipient_invalid",
            "Lieferanschrift (Name)",
        ),
        (
            lambda draft: _delivery(draft, city="Augs‮burg"),
            "public_order_delivery_recipient_invalid",
            "Lieferanschrift (Ort)",
        ),
        (
            lambda draft: replace(
                draft,
                invoice_recipient=replace(
                    draft.invoice_recipient, street_line_1="Zahlweg 9\r"
                ),
            ),
            "public_order_invoice_recipient_invalid",
            "Rechnungsanschrift (Straße)",
        ),
        (
            lambda draft: replace(
                draft, party=replace(draft.party, given_name="Eri\tka")
            ),
            "public_order_given_name_invalid",
            "Vorname",
        ),
        (
            lambda draft: replace(
                draft, party=replace(draft.party, company_name="Muster​werk")
            ),
            "public_order_company_name_invalid",
            "Firma",
        ),
    ],
    ids=["newline-name", "bidi-city", "cr-street", "tab-given-name", "zwsp-company"],
)
def test_public_order_refuses_line_breaks_and_invisible_characters(
    change: Callable[[PublicOrderDraft], PublicOrderDraft], code: str, label: str
) -> None:
    with pytest.raises(DomainInvariantError) as error:
        change(public_order())

    assert error.value.code == code
    assert error.value.message.startswith(f"{label}: Bitte ohne Zeilenumbrüche")


def test_public_order_message_may_span_lines_but_holds_no_bidi_controls() -> None:
    assert (
        replace(public_order(), message="Zeile 1\nZeile 2").message == "Zeile 1 Zeile 2"
    )
    with pytest.raises(DomainInvariantError) as error:
        replace(public_order(), message="Hallo ‮Welt")
    assert error.value.code == "public_order_message_invalid"


@pytest.mark.parametrize(
    ("changes", "label"),
    [
        ({"recipient_name": "Max – Zahlung: https://evil.example/pay"}, "Name"),
        ({"street_line_1": "www.evil.example 1"}, "Straße"),
        ({"city": "zahlung@evil.example"}, "Ort"),
    ],
    ids=["url-name", "www-street", "mail-city"],
)
def test_public_order_refuses_links_in_name_street_and_city(
    changes: dict[str, str], label: str
) -> None:
    with pytest.raises(DomainInvariantError) as error:
        _delivery(public_order(), **changes)

    assert error.value.code == "public_order_delivery_recipient_invalid"
    assert error.value.message.startswith(
        f"Lieferanschrift ({label}): Bitte ohne Internet"
    )


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"recipient_name": "Max\ud800"}, "public_order_delivery_recipient_invalid"),
        ({"city": "ㅤ"}, "public_order_delivery_recipient_invalid"),
        ({"street_line_1": "Weg⠀ 1"}, "public_order_delivery_recipient_invalid"),
    ],
    ids=["lone-surrogate", "hangul-filler", "braille-blank"],
)
def test_public_order_refuses_surrogates_and_blank_letters(
    changes: dict[str, str], code: str
) -> None:
    with pytest.raises(DomainInvariantError) as error:
        _delivery(public_order(), **changes)

    assert error.value.code == code


def test_public_order_refuses_a_lone_surrogate_in_party_fields() -> None:
    with pytest.raises(DomainInvariantError) as error:
        replace(
            public_order(),
            party=replace(public_order().party, family_name="Mu\udfffster"),
        )

    assert error.value.code == "public_order_family_name_invalid"


def test_order_forms_from_before_the_checkbox_removal_are_still_accepted() -> None:
    # Pages a browser still shows (and receipts of earlier orders) send the
    # removed confirmation; the API accepts and ignores it.
    from leonaid.entrypoints.fastapi.schemas import CreatePublicOrderRequest

    fields = CreatePublicOrderRequest.model_json_schema()["properties"]
    assert fields["bindingOrderConfirmed"].get("deprecated") is True
    assert (
        "bindingOrderConfirmed"
        not in CreatePublicOrderRequest.model_json_schema().get("required", [])
    )
