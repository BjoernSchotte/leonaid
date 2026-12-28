"""The action's switches for mails to buyers.

A settings row, not a capability: the club changes it while the action runs.
Mails for orders of the public form are not behind a switch. The row also
names the club members who hear of every new order (the team mail).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from uuid import UUID

from leonaid.domain.errors import DomainInvariantError

DEFAULT_DELIVERY_DAY_SEND_TIME = time(7, 0)
EARLIEST_DELIVERY_DAY_SEND_TIME = time(5, 0)
LATEST_DELIVERY_DAY_SEND_TIME = time(12, 0)
# The send time is a full or a half hour.
DELIVERY_DAY_SEND_MINUTES = (0, 30)
# Club members who get the team mail on a new order (0071).
MAX_TEAM_ORDER_RECIPIENTS = 10
MAX_EMAIL_LENGTH = 254


def team_order_recipient(value: str) -> str:
    """One address of the team mail, lowercase; refuses what is no address.

    A mail goes to it unattended, so the check is stricter than a form
    field's: one "@", a local part, a domain with a dot, no space or
    control character.
    """

    address = value.strip().casefold()
    local, separator, domain = address.rpartition("@")
    if (
        not separator
        or not local
        or "@" in local
        or "." not in domain.strip(".")
        or domain.startswith(".")
        or domain.endswith(".")
        or len(address) > MAX_EMAIL_LENGTH
        or any(
            character.isspace() or not character.isprintable() for character in address
        )
    ):
        raise DomainInvariantError(
            "buyer_mail_team_recipient_invalid",
            f"„{value.strip()}“ ist keine gültige E-Mail-Adresse.",
        )
    return address


def _team_addresses(values: tuple[str, ...]) -> tuple[str, ...]:
    addresses = tuple(dict.fromkeys(team_order_recipient(value) for value in values))
    if len(addresses) > MAX_TEAM_ORDER_RECIPIENTS:
        raise DomainInvariantError(
            "buyer_mail_team_recipients_too_many",
            f"Höchstens {MAX_TEAM_ORDER_RECIPIENTS} Adressen je Feld für die "
            "Meldung neuer Bestellungen.",
        )
    return addresses


@dataclass(frozen=True, slots=True)
class BuyerMailConfiguration:
    action_id: UUID
    # Confirmation and cancellation notice for orders that members and
    # acquirers enter.
    internal_order_mails: bool = False
    # The mail on the delivery day, for orders of every source.
    delivery_day_mail: bool = False
    # Local time of the action (its delivery configuration's zone).
    delivery_day_send_time: time = DEFAULT_DELIVERY_DAY_SEND_TIME
    # The club's mail on every new order, of every source: To and Cc.
    team_order_to: tuple[str, ...] = ()
    team_order_cc: tuple[str, ...] = ()
    revision: int = 1

    def __post_init__(self) -> None:
        to = _team_addresses(self.team_order_to)
        # An address in both lists gets the mail once, as To.
        cc = tuple(
            address
            for address in _team_addresses(self.team_order_cc)
            if address not in to
        )
        if cc and not to:
            raise DomainInvariantError(
                "buyer_mail_team_to_required",
                "Für die Meldung neuer Bestellungen braucht „Kopie (CC)“ "
                "mindestens eine Adresse unter „Empfänger (An)“.",
            )
        object.__setattr__(self, "team_order_to", to)
        object.__setattr__(self, "team_order_cc", cc)
        if isinstance(self.revision, bool) or self.revision < 1:
            raise DomainInvariantError(
                "buyer_mail_revision_invalid",
                "Bitte die Einstellungen neu laden.",
            )
        moment = self.delivery_day_send_time
        if (
            moment.tzinfo is not None
            or moment.second
            or moment.microsecond
            or moment.minute not in DELIVERY_DAY_SEND_MINUTES
            or not (
                EARLIEST_DELIVERY_DAY_SEND_TIME
                <= moment
                <= LATEST_DELIVERY_DAY_SEND_TIME
            )
        ):
            raise DomainInvariantError(
                "buyer_mail_send_time_invalid",
                "Die Uhrzeit der Liefertags-E-Mail muss eine volle oder halbe "
                "Stunde zwischen 05:00 und 12:00 Uhr sein.",
            )
