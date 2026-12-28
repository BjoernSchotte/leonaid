"""The team mail on a new order: "Neue Bestellung eingegangen".

The action's buyer mail settings name its To and Cc addresses
(``BuyerMailConfiguration.team_order_to`` / ``team_order_cc``). They hear of
every order that becomes ``review_ready``: a public order when it is
recorded, an internal one at its creation or completion. One mail per order,
to all of them at once, so they see who else knows and can reply to all;
one outbox job, written in the order's transaction while the action has a To
address.

The job keeps ids and the admin link, never an address. The worker reads the
action's current lists when it sends: an address added or removed in between
counts as it is then, and an empty To list sends nothing. The mail carries only what the team needs to look: order number,
buyer name, items, total, window, donation and whether the buyer left a
message. Addresses, phone numbers and the message itself stay in LeonAid:
the recipients may read their mail at a private provider.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol
from uuid import UUID, uuid5

from leonaid.application.order_mails import (
    ORDER_MAIL_NAMESPACE,
    MailSender,
    OrderMailError,
    OrderMailFacts,
    OrderMailKind,
    _clean,
    _day,
    _lines,
    _local,
    _money,
    delivery_window_label,
)
from leonaid.domain.commitments import CommitmentSource, CommitmentStatus
from leonaid.domain.outbox import ClaimedOutboxEvent, PendingOutboxEvent

ORDER_TEAM_MAIL = "order.team.mail.v1"
TEAM_KEY_PREFIX = "order-team-mail:"

SOURCE_LABELS = {
    CommitmentSource.PUBLIC_FORM: "Bestellformular",
    CommitmentSource.ACQUISITION: "Akquise",
    CommitmentSource.ADMIN: "Verwaltung",
}


def team_order_mail_key(commitment_id: UUID) -> str:
    """``order-team-mail:{order id}``: one team mail per order."""

    return f"{TEAM_KEY_PREFIX}{commitment_id}"


def team_order_mail_event(
    *, action_id: UUID, commitment_id: UUID, orders_url: str
) -> PendingOutboxEvent:
    key = team_order_mail_key(commitment_id)
    return PendingOutboxEvent(
        id=uuid5(ORDER_MAIL_NAMESPACE, key),
        aggregate_type="commitment",
        aggregate_id=commitment_id,
        event_type=ORDER_TEAM_MAIL,
        idempotency_key=key,
        payload={
            "actionId": str(action_id),
            "commitmentId": str(commitment_id),
            "ordersUrl": orders_url,
        },
    )


@dataclass(frozen=True, slots=True)
class TeamRecipients:
    to: tuple[str, ...]
    cc: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RenderedTeamMail:
    recipients: TeamRecipients
    subject: str
    text: str


@dataclass(frozen=True, slots=True)
class TeamOrderMailJob:
    action_id: UUID
    commitment_id: UUID
    orders_url: str

    @classmethod
    def from_event(cls, event: ClaimedOutboxEvent) -> TeamOrderMailJob:
        payload = event.payload
        action = payload.get("actionId")
        commitment = payload.get("commitmentId")
        orders_url = payload.get("ordersUrl")
        if not (
            isinstance(action, str)
            and isinstance(commitment, str)
            and isinstance(orders_url, str)
            and orders_url.startswith("https://")
        ):
            raise OrderMailError("order_mail_payload_invalid", retryable=False)
        try:
            job = cls(UUID(action), UUID(commitment), orders_url)
        except ValueError as error:
            raise OrderMailError(
                "order_mail_payload_invalid", retryable=False
            ) from error
        if job.commitment_id != event.aggregate_id:
            raise OrderMailError("order_mail_payload_invalid", retryable=False)
        return job


def render_team_order_mail(
    facts: OrderMailFacts, *, recipients: TeamRecipients, orders_url: str
) -> RenderedTeamMail:
    commitment = facts.commitment
    reference = commitment.public_reference
    buyer = _clean(commitment.buyer.display_name)
    lines = [
        f"Neue Bestellung bei der Aktion „{_clean(facts.action_name)}“.",
        "",
        f"Bestellnummer: {reference}",
        f"Eingegangen: {_day(facts.ordered_at)}, {_local(facts.ordered_at):%H:%M} Uhr",
        f"Herkunft: {SOURCE_LABELS[commitment.source]}",
        f"Besteller: {buyer}",
        "",
        "Positionen",
        *_lines(commitment),
    ]
    if commitment.delivery_window_snapshot is not None:
        lines.extend(
            [
                "",
                "Lieferfenster: "
                + delivery_window_label(commitment.delivery_window_snapshot),
            ]
        )
    if facts.donation is not None:
        lines.extend(
            [
                "",
                f"Zusätzliche Spende: {_money(facts.donation.amount)} "
                f"({facts.donation.number})",
            ]
        )
    if commitment.message:
        lines.extend(["", "Der Besteller hat eine Nachricht hinterlassen."])
    lines.extend(
        [
            "",
            f"In LeonAid ansehen: {orders_url}",
            "",
            "-- ",
            "Diese Mail geht an die Adressen, die in der Aktion unter "
            "„E-Mails an Käufer“ › „Neue Bestellungen melden an“ stehen. "
            "Anschrift, Telefon und Nachricht stehen nur in LeonAid.",
        ]
    )
    return RenderedTeamMail(
        recipients=recipients,
        subject=f"Neue Bestellung {reference} · {buyer}",
        text="\n".join(lines) + "\n",
    )


class TeamOrderMailReader(Protocol):
    async def facts(
        self, commitment_id: UUID, kind: OrderMailKind
    ) -> OrderMailFacts | None: ...

    async def team_recipients(self, action_id: UUID) -> TeamRecipients:
        """The action's current lists; empty without a settings row."""
        ...


class TeamOrderMailHandler:
    """Outbox handler of ``order.team.mail.v1``, one mail per order."""

    def __init__(
        self,
        *,
        reader: TeamOrderMailReader,
        sender: MailSender,
    ) -> None:
        self._reader = reader
        self._sender = sender

    async def handle(self, event: ClaimedOutboxEvent) -> None:
        job = TeamOrderMailJob.from_event(event)
        recipients = await self._reader.team_recipients(job.action_id)
        if not recipients.to:
            # The action took its addresses off after the order.
            return
        facts = await self._reader.facts(job.commitment_id, OrderMailKind.CONFIRMATION)
        if facts is None or facts.commitment.status is CommitmentStatus.CANCELLED:
            # The order is gone or was cancelled before the mail went out.
            return
        mail = render_team_order_mail(
            facts, recipients=recipients, orders_url=job.orders_url
        )
        # The SMTP ledger skips a key it already sent (lost completion).
        await self._sender.handle(
            replace(
                event,
                payload={
                    "to": ", ".join(recipients.to),
                    **({"cc": ", ".join(recipients.cc)} if recipients.cc else {}),
                    "subject": mail.subject,
                    "text": mail.text,
                },
            )
        )
