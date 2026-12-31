"""Every feed entry leads to a page its reader may open."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

import pytest

from leonaid.application.activity_feed import (
    ActivityEventType,
    ActivityFeedEvents,
    ActivityFeedService,
    StoredActivityFeedItem,
)
from leonaid.domain.identity import ActionRole

ACTION = UUID("20000000-0000-4000-8000-000000000001")
PARTY = UUID("40000000-0000-4000-8000-000000000001")
OWN = UUID("60000000-0000-4000-8000-000000000001")
OTHER = UUID("60000000-0000-4000-8000-000000000002")
ORDER = UUID("80000000-0000-4000-8000-000000000001")


class Actor:
    def __init__(self, *roles: ActionRole) -> None:
        self._roles = frozenset(roles)

    def roles_for(self, action_id: UUID) -> frozenset[ActionRole]:
        return self._roles if action_id == ACTION else frozenset()


def present(
    event_type: ActivityEventType,
    *roles: ActionRole,
    assignment_id: UUID | None = None,
) -> tuple[str, str]:
    payload: dict[str, object] = (
        {"assignmentId": str(OTHER), "channel": "phone", "outcome": "reached"}
        if event_type is ActivityEventType.CONTACT
        else {
            "commitmentId": str(ORDER),
            "publicReference": "LA-1",
            "totalMinor": 3600,
            "currency": "EUR",
            "totalBoxes": 1,
            "totalPieces": 24,
        }
    )
    item = ActivityFeedService._present(
        Actor(*roles),  # type: ignore[arg-type]
        StoredActivityFeedItem(
            id=UUID(int=1),
            action_id=ACTION,
            action_name="Krapfentaxi",
            event_type=event_type.value,
            party_kind="company",
            party_id=PARTY,
            payload=payload,
            assignment_id=assignment_id,
            occurred_at=datetime(2026, 12, 31, tzinfo=timezone.utc),
            read_at=None,
            party_display_name=None,
            actor_display_name=None,
        ),
    )
    # A name that is gone is said to be gone, not left empty.
    assert item.party_display_name == "Im CRM nicht mehr vorhanden"
    return item.next_action_label, item.next_action_href


@pytest.mark.parametrize("event_type", list(ActivityEventType))
def test_acquirer_opens_the_own_sponsor(event_type: ActivityEventType) -> None:
    _, href = present(event_type, ActionRole.ACQUIRER, assignment_id=OWN)
    assert href.endswith(
        f"activities?view=contacts&assignment={OWN}"
        if event_type is ActivityEventType.PUBLIC_ORDER
        else f"sponsors?action={ACTION}&assignment={OWN}"
    )


@pytest.mark.parametrize("event_type", list(ActivityEventType))
def test_acquirer_without_the_sponsor_never_lands_on_the_managers_page(
    event_type: ActivityEventType,
) -> None:
    _, href = present(event_type, ActionRole.ACQUIRER)
    assert href.endswith(f"sponsors?action={ACTION}")


def test_manager_opens_the_order_or_the_assignment() -> None:
    label, href = present(ActivityEventType.ORDER_RECORDED, ActionRole.CHARITY_ADMIN)
    assert label == "Bestellung prüfen"
    assert href.endswith(f"orders?commitment={ORDER}")
    label, href = present(ActivityEventType.CONTACT, ActionRole.CHARITY_ADMIN)
    assert label == "Sponsor öffnen"
    assert href.endswith(f"acquisition?action={ACTION}&open={OTHER}")


def test_a_filter_does_not_lower_the_unread_count() -> None:
    assert ActivityFeedEvents.CONTACTS.shown == (ActivityEventType.CONTACT,)
    assert set(ActivityFeedEvents.CONTACTS.counted) == set(ActivityEventType)
    # Clients that know public orders only count only those.
    assert ActivityFeedEvents.PUBLIC_ORDERS.counted == (ActivityEventType.PUBLIC_ORDER,)
