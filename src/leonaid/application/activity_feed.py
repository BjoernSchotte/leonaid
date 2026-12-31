"""Recipient-scoped activity feed: orders and contacts of an action."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal, Mapping, Protocol
from uuid import UUID

from leonaid.domain.action_templates import OfferingUnit
from leonaid.domain.commitments import UnitQuantity
from leonaid.application.activities import CRM_PARTY_GONE_LABEL
from leonaid.application.policies import concealed_resource
from leonaid.domain.identity import ActionRole, IdentityPrincipal
from leonaid.platform.base_paths import ADMIN_BASE, PWA_BASE


class ActivityEventType(StrEnum):
    """The stored events the feed shows."""

    PUBLIC_ORDER = "public_order_received"
    ORDER_RECORDED = "order_recorded"
    ORDER_CANCELLED = "commitment_cancelled"
    CONTACT = "contact_recorded"


class ActivityFeedEvents(StrEnum):
    """Which events a client asks for."""

    # What clients before the member-made events understand; their default.
    PUBLIC_ORDERS = "public_orders"
    ALL = "all"
    ORDERS = "orders"
    CONTACTS = "contacts"

    @property
    def shown(self) -> tuple[ActivityEventType, ...]:
        """The event types of the list."""
        if self is ActivityFeedEvents.PUBLIC_ORDERS:
            return (ActivityEventType.PUBLIC_ORDER,)
        if self is ActivityFeedEvents.CONTACTS:
            return (ActivityEventType.CONTACT,)
        if self is ActivityFeedEvents.ORDERS:
            return tuple(
                item
                for item in ActivityEventType
                if item is not ActivityEventType.CONTACT
            )
        return tuple(ActivityEventType)

    @property
    def counted(self) -> tuple[ActivityEventType, ...]:
        """The event types of the unread count: a filter does not lower it."""
        if self is ActivityFeedEvents.PUBLIC_ORDERS:
            return self.shown
        return tuple(ActivityEventType)


class ActivityFeedStatus(StrEnum):
    ALL = "all"
    UNREAD = "unread"


@dataclass(frozen=True, slots=True)
class StoredActivityFeedItem:
    id: UUID
    action_id: UUID
    action_name: str
    event_type: str
    party_kind: Literal["company", "person"]
    party_id: UUID
    payload: Mapping[str, object]
    assignment_id: UUID | None
    occurred_at: datetime
    read_at: datetime | None
    # Looked up when the feed is read; None once the name is gone.
    party_display_name: str | None
    actor_display_name: str | None


@dataclass(frozen=True, slots=True)
class ActivityFeedItem:
    id: UUID
    action_id: UUID
    action_name: str
    event_type: str
    party_kind: Literal["company", "person"]
    party_id: UUID
    party_display_name: str
    # The order's fields are None for a contact.
    commitment_id: UUID | None
    public_reference: str | None
    total_minor: int | None
    currency: str | None
    # Deprecated: boxes are one offering unit among others; use quantities.
    total_boxes: int | None
    total_pieces: int | None
    next_action_label: str
    next_action_href: str
    occurred_at: datetime
    read_at: datetime | None
    quantities: tuple[UnitQuantity, ...] = ()
    # Who did it; None for a public order.
    actor_display_name: str | None = None
    channel: str | None = None
    outcome: str | None = None

    @property
    def is_read(self) -> bool:
        return self.read_at is not None


@dataclass(frozen=True, slots=True)
class ActivityFeedPage:
    items: tuple[ActivityFeedItem, ...]
    total: int
    unread_count: int
    offset: int
    limit: int


class ActivityFeedRepository(Protocol):
    async def list_for_recipient(
        self,
        *,
        recipient_user_id: UUID,
        status: ActivityFeedStatus,
        events: ActivityFeedEvents,
        offset: int,
        limit: int,
        evaluated_at: datetime,
    ) -> tuple[tuple[StoredActivityFeedItem, ...], int, int]: ...

    async def set_read_state(
        self,
        *,
        event_id: UUID,
        recipient_user_id: UUID,
        read_at: datetime | None,
        evaluated_at: datetime,
    ) -> StoredActivityFeedItem | None: ...

    async def mark_all_read(
        self,
        *,
        recipient_user_id: UUID,
        events: ActivityFeedEvents,
        read_at: datetime,
        evaluated_at: datetime,
    ) -> int:
        """Marks every counted unread item the recipient may see; returns how many."""
        ...


class ActivityFeedService:
    def __init__(self, repository: ActivityFeedRepository) -> None:
        self._repository = repository

    async def list(
        self,
        actor: IdentityPrincipal,
        *,
        status: ActivityFeedStatus,
        offset: int,
        limit: int,
        events: ActivityFeedEvents = ActivityFeedEvents.PUBLIC_ORDERS,
    ) -> ActivityFeedPage:
        if not 0 <= offset:
            raise ValueError("Der Offset darf nicht negativ sein.")
        if not 1 <= limit <= 100:
            raise ValueError("Das Aktivitätslimit muss zwischen 1 und 100 liegen.")
        evaluated_at = datetime.now(timezone.utc)
        stored, total, unread_count = await self._repository.list_for_recipient(
            recipient_user_id=actor.account.id,
            status=status,
            events=events,
            offset=offset,
            limit=limit,
            evaluated_at=evaluated_at,
        )
        return ActivityFeedPage(
            items=tuple(self._present(actor, item) for item in stored),
            total=total,
            unread_count=unread_count,
            offset=offset,
            limit=limit,
        )

    async def set_read_state(
        self,
        actor: IdentityPrincipal,
        event_id: UUID,
        *,
        read: bool,
    ) -> ActivityFeedItem:
        evaluated_at = datetime.now(timezone.utc)
        stored = await self._repository.set_read_state(
            event_id=event_id,
            recipient_user_id=actor.account.id,
            read_at=evaluated_at if read else None,
            evaluated_at=evaluated_at,
        )
        if stored is None:
            raise concealed_resource()
        return self._present(actor, stored)

    async def mark_all_read(
        self,
        actor: IdentityPrincipal,
        *,
        events: ActivityFeedEvents = ActivityFeedEvents.PUBLIC_ORDERS,
    ) -> int:
        evaluated_at = datetime.now(timezone.utc)
        return await self._repository.mark_all_read(
            recipient_user_id=actor.account.id,
            events=events,
            read_at=evaluated_at,
            evaluated_at=evaluated_at,
        )

    @staticmethod
    def _present(
        actor: IdentityPrincipal,
        stored: StoredActivityFeedItem,
    ) -> ActivityFeedItem:
        roles = actor.roles_for(stored.action_id)
        if not roles.intersection({ActionRole.ACQUIRER, ActionRole.CHARITY_ADMIN}):
            raise concealed_resource()
        payload = stored.payload
        event_type = ActivityEventType(stored.event_type)
        base = ActivityFeedItem(
            id=stored.id,
            action_id=stored.action_id,
            action_name=stored.action_name,
            event_type=event_type,
            party_kind=stored.party_kind,
            party_id=stored.party_id,
            party_display_name=stored.party_display_name or CRM_PARTY_GONE_LABEL,
            commitment_id=None,
            public_reference=None,
            total_minor=None,
            currency=None,
            total_boxes=None,
            total_pieces=None,
            next_action_label="",
            next_action_href="",
            occurred_at=stored.occurred_at,
            read_at=stored.read_at,
            actor_display_name=stored.actor_display_name,
        )
        if event_type is ActivityEventType.CONTACT:
            item = replace(
                base,
                channel=ActivityFeedService._payload_string(payload, "channel"),
                outcome=ActivityFeedService._payload_string(payload, "outcome"),
            )
        else:
            item = replace(
                base,
                commitment_id=ActivityFeedService._payload_uuid(
                    payload, "commitmentId"
                ),
                public_reference=ActivityFeedService._payload_string(
                    payload, "publicReference"
                ),
                total_minor=ActivityFeedService._payload_non_negative_int(
                    payload, "totalMinor"
                ),
                currency=ActivityFeedService._payload_string(payload, "currency"),
                total_boxes=ActivityFeedService._payload_non_negative_int(
                    payload, "totalBoxes"
                ),
                total_pieces=ActivityFeedService._payload_non_negative_int(
                    payload, "totalPieces"
                ),
                quantities=ActivityFeedService._payload_quantities(payload),
            )
        label, href = ActivityFeedService._next_action(item, stored, roles)
        return replace(item, next_action_label=label, next_action_href=href)

    @staticmethod
    def _next_action(
        item: ActivityFeedItem,
        stored: StoredActivityFeedItem,
        roles: frozenset[ActionRole],
    ) -> tuple[str, str]:
        """The page this member can open for the event, and what to do there."""

        public_order = item.event_type == ActivityEventType.PUBLIC_ORDER
        if ActionRole.ACQUIRER in roles and stored.assignment_id is not None:
            if public_order:
                return (
                    "Kontakt und Bestellung abstimmen",
                    f"{PWA_BASE}activities?view=contacts"
                    f"&assignment={stored.assignment_id}",
                )
            return (
                "Sponsor öffnen",
                f"{PWA_BASE}sponsors?action={stored.action_id}"
                f"&assignment={stored.assignment_id}",
            )
        if ActionRole.CHARITY_ADMIN not in roles:
            # The sponsor went to someone else; orders are the managers' page.
            return (
                "Sponsoren öffnen",
                f"{PWA_BASE}sponsors?action={stored.action_id}",
            )
        if item.commitment_id is None:
            assignment = ActivityFeedService._payload_uuid(
                stored.payload, "assignmentId"
            )
            return (
                "Sponsor öffnen",
                f"{ADMIN_BASE}acquisition?action={stored.action_id}&open={assignment}",
            )
        label = {
            ActivityEventType.PUBLIC_ORDER.value: "Bestellung prüfen und zuordnen",
            ActivityEventType.ORDER_RECORDED.value: "Bestellung prüfen",
        }.get(item.event_type, "Bestellung ansehen")
        return label, f"{ADMIN_BASE}orders?commitment={item.commitment_id}"

    @staticmethod
    def _payload_quantities(
        payload: Mapping[str, object],
    ) -> tuple[UnitQuantity, ...]:
        raw = payload.get("quantities")
        if raw is None:
            # Events recorded before per-unit quantities only carried boxes.
            boxes = ActivityFeedService._payload_non_negative_int(payload, "totalBoxes")
            return UnitQuantity.summarize([(OfferingUnit.BOX, boxes)])
        if not isinstance(raw, list):
            raise RuntimeError("ActivityEvent enthält keine gültigen Mengen.")
        items: list[tuple[OfferingUnit, int]] = []
        for entry in raw:
            if not isinstance(entry, Mapping):
                raise RuntimeError("ActivityEvent enthält keine gültigen Mengen.")
            try:
                unit = OfferingUnit(str(entry.get("unit")))
            except ValueError as error:
                raise RuntimeError(
                    "ActivityEvent enthält eine unbekannte Mengeneinheit."
                ) from error
            items.append(
                (unit, ActivityFeedService._payload_non_negative_int(entry, "quantity"))
            )
        return UnitQuantity.summarize(items)

    @staticmethod
    def _payload_string(payload: Mapping[str, object], key: str) -> str:
        value = payload.get(key)
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError(f"ActivityEvent enthält kein gültiges Feld {key}.")
        return value

    @staticmethod
    def _payload_uuid(payload: Mapping[str, object], key: str) -> UUID:
        try:
            return UUID(ActivityFeedService._payload_string(payload, key))
        except ValueError as error:
            raise RuntimeError(
                f"ActivityEvent enthält keine gültige UUID in {key}."
            ) from error

    @staticmethod
    def _payload_non_negative_int(
        payload: Mapping[str, object],
        key: str,
    ) -> int:
        value = payload.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise RuntimeError(f"ActivityEvent enthält keinen gültigen Wert {key}.")
        return value
