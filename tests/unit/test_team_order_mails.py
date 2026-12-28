"""The club's mail on a new order (``application.team_order_mails``)."""

from __future__ import annotations

import json
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from leonaid.application.order_mails import (
    OrderMailError,
    OrderMailFacts,
    OrderMailKind,
)
from leonaid.application.team_order_mails import (
    ORDER_TEAM_MAIL,
    TeamOrderMailHandler,
    TeamRecipients,
    render_team_order_mail,
    team_order_mail_event,
)
from leonaid.domain.buyer_mails import BuyerMailConfiguration
from leonaid.domain.commitments import CommitmentSource, CommitmentStatus
from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.outbox import ClaimedOutboxEvent
from tests.unit.test_order_mails import ACTION_ID, ORDER_ID, facts, order

ORDERS_URL = f"https://app.leonaid.invalid/admin/orders?action={ACTION_ID}"


def claimed(commitment_id: UUID = ORDER_ID, **payload: object) -> ClaimedOutboxEvent:
    event = team_order_mail_event(
        action_id=ACTION_ID, commitment_id=commitment_id, orders_url=ORDERS_URL
    )
    return ClaimedOutboxEvent(
        id=event.id,
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id,
        event_type=event.event_type,
        idempotency_key=event.idempotency_key,
        payload={**json.loads(json.dumps(event.payload)), **payload},
        attempts=1,
        claim_token=uuid4(),
        claimed_by="unit",
    )


class Reader:
    def __init__(
        self, recipients: TeamRecipients, order_facts: OrderMailFacts | None
    ) -> None:
        self.recipients = recipients
        self.order_facts = order_facts

    async def facts(
        self, commitment_id: UUID, kind: OrderMailKind
    ) -> OrderMailFacts | None:
        assert commitment_id == ORDER_ID
        return self.order_facts

    async def team_recipients(self, action_id: UUID) -> TeamRecipients:
        assert action_id == ACTION_ID
        return self.recipients


class Sender:
    def __init__(self) -> None:
        self.sent: list[ClaimedOutboxEvent] = []

    async def handle(self, event: ClaimedOutboxEvent) -> None:
        self.sent.append(event)


TEAM = TeamRecipients(
    to=("hilfswerk@example.org", "ralf@example.org"), cc=("christine@example.org",)
)


def test_settings_normalize_the_lists_and_need_a_to_for_cc() -> None:
    configuration = BuyerMailConfiguration(
        action_id=ACTION_ID,
        team_order_to=(" Hilfswerk@Example.org ", "hilfswerk@example.org"),
        team_order_cc=("ralf@example.org", "HILFSWERK@example.org"),
    )
    assert configuration.team_order_to == ("hilfswerk@example.org",)
    assert configuration.team_order_cc == ("ralf@example.org",)
    with pytest.raises(DomainInvariantError) as missing_to:
        BuyerMailConfiguration(action_id=ACTION_ID, team_order_cc=("a@example.org",))
    assert missing_to.value.code == "buyer_mail_team_to_required"
    with pytest.raises(DomainInvariantError) as too_many:
        BuyerMailConfiguration(
            action_id=ACTION_ID,
            team_order_to=tuple(f"m{index}@example.org" for index in range(11)),
        )
    assert too_many.value.code == "buyer_mail_team_recipients_too_many"


@pytest.mark.parametrize(
    "address",
    [
        "kein-at",
        "a@b",
        "a@@example.org",
        "@example.org",
        "a@.example.org",
        "a@example.org.",
        "a b@example.org",
        "a@example.org\nBcc: x@evil.invalid",
        "a@exa​mple.org",
        "x" * 250 + "@example.org",
    ],
)
def test_settings_refuse_what_is_no_address(address: str) -> None:
    with pytest.raises(DomainInvariantError) as error:
        BuyerMailConfiguration(action_id=ACTION_ID, team_order_to=(address,))
    assert error.value.code == "buyer_mail_team_recipient_invalid"


def test_the_job_is_one_per_order_and_holds_no_address() -> None:
    event = team_order_mail_event(
        action_id=ACTION_ID, commitment_id=ORDER_ID, orders_url=ORDERS_URL
    )
    assert event.event_type == ORDER_TEAM_MAIL
    assert event.idempotency_key == f"order-team-mail:{ORDER_ID}"
    assert event.payload == {
        "actionId": str(ACTION_ID),
        "commitmentId": str(ORDER_ID),
        "ordersUrl": ORDERS_URL,
    }
    again = team_order_mail_event(
        action_id=ACTION_ID, commitment_id=ORDER_ID, orders_url=ORDERS_URL
    )
    assert again.id == event.id


def test_the_mail_names_the_order_and_keeps_contact_data_in_leonaid() -> None:
    mail = render_team_order_mail(facts(), recipients=TEAM, orders_url=ORDERS_URL)
    commitment = order()
    assert mail.subject == (
        f"Neue Bestellung {commitment.public_reference} · "
        "CRM Musterwerk Holding GmbH & Co. KG"
    )
    for expected in (
        "Neue Bestellung bei der Aktion „Krapfentaxi 2026“.",
        f"Bestellnummer: {commitment.public_reference}",
        "Eingegangen: 10.02.2026, 09:30 Uhr",
        "Herkunft: Bestellformular",
        "Besteller: CRM Musterwerk Holding GmbH & Co. KG",
        "- Krapfen-Box: 3 Boxen (72 Stück) × 36,00 € = 108,00 €",
        "Gesamtbetrag: 120,50 €",
        "Lieferfenster: Samstag, 14.02.2026, 09:00–11:00 Uhr",
        "Der Besteller hat eine Nachricht hinterlassen.",
        f"In LeonAid ansehen: {ORDERS_URL}",
    ):
        assert expected in mail.text, expected
    for forbidden in (
        "einkauf@musterwerk.invalid",
        "Lieferstraße",
        "Rechnungsweg",
        "999999",
        "Pforte",
        "Hofeinfahrt",
        "Code 4711",
    ):
        assert forbidden not in mail.text, forbidden


def test_an_internal_order_without_window_or_message() -> None:
    commitment = order(
        source=CommitmentSource.ACQUISITION,
        delivery_window_id=None,
        delivery_window_snapshot=None,
        message=None,
    )
    mail = render_team_order_mail(
        facts(commitment), recipients=TEAM, orders_url=ORDERS_URL
    )
    assert "Herkunft: Akquise" in mail.text
    assert "Lieferfenster" not in mail.text
    assert "hinterlassen" not in mail.text


@pytest.mark.asyncio
async def test_one_mail_goes_to_the_current_to_and_cc_lists() -> None:
    sender = Sender()
    event = claimed()
    await TeamOrderMailHandler(reader=Reader(TEAM, facts()), sender=sender).handle(
        event
    )
    assert len(sender.sent) == 1
    mail = sender.sent[0]
    assert mail.id == event.id
    assert mail.idempotency_key == f"order-team-mail:{ORDER_ID}"
    assert mail.payload["to"] == "hilfswerk@example.org, ralf@example.org"
    assert mail.payload["cc"] == "christine@example.org"
    assert set(mail.payload) == {"to", "cc", "subject", "text"}


@pytest.mark.asyncio
async def test_without_cc_the_mail_has_no_cc_field() -> None:
    sender = Sender()
    reader = Reader(TeamRecipients(to=("hilfswerk@example.org",)), facts())
    await TeamOrderMailHandler(reader=reader, sender=sender).handle(claimed())
    assert "cc" not in sender.sent[0].payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("recipients", "order_facts"),
    [
        (TeamRecipients(to=()), facts()),
        (TEAM, None),
        (TEAM, facts(order(status=CommitmentStatus.CANCELLED))),
    ],
    ids=["lists emptied", "order gone", "order cancelled"],
)
async def test_nothing_goes_out_when_nothing_is_due(
    recipients: TeamRecipients, order_facts: OrderMailFacts | None
) -> None:
    sender = Sender()
    await TeamOrderMailHandler(
        reader=Reader(recipients, order_facts), sender=sender
    ).handle(claimed())
    assert sender.sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"ordersUrl": "javascript:alert(1)"},
        {"ordersUrl": None},
        {"actionId": "kein-uuid"},
    ],
)
async def test_a_broken_payload_dead_letters(payload: dict[str, object]) -> None:
    handler = TeamOrderMailHandler(reader=Reader(TEAM, facts()), sender=Sender())
    with pytest.raises(OrderMailError) as error:
        await handler.handle(claimed(**payload))
    assert error.value.retryable is False


@pytest.mark.asyncio
async def test_a_payload_for_another_order_dead_letters() -> None:
    handler = TeamOrderMailHandler(reader=Reader(TEAM, facts()), sender=Sender())
    with pytest.raises(OrderMailError):
        await handler.handle(replace(claimed(), aggregate_id=uuid4()))


def test_the_smtp_handler_reads_an_optional_cc() -> None:
    from typing import Any, cast

    from leonaid.adapters.mail.smtp import SmtpMailHandler

    handler = SmtpMailHandler(cast(Any, None), transport=cast(Any, None))
    base = claimed(**{"to": "a@example.org", "subject": "S", "text": "T"})
    assert handler._mail_fields(base) == {
        "to": "a@example.org",
        "subject": "S",
        "text": "T",
    }
    with_cc = replace(base, payload={**base.payload, "cc": "c@example.org"})
    assert handler._mail_fields(with_cc)["cc"] == "c@example.org"
    blank = replace(base, payload={**base.payload, "cc": " "})
    with pytest.raises(ValueError):
        handler._mail_fields(blank)
