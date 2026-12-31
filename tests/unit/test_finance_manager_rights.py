"""The club-wide finance manager does the finance work of every action:
it releases invoices and reads what the order list needs for that, but does
not manage the action (may_manage_finances)."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest

from leonaid.application.commitments import CommitmentService
from leonaid.application.delivery import DeliveryService
from leonaid.application.errors import PermissionDenied
from leonaid.application.invoices import InvoiceService
from leonaid.domain.identity import (
    AccountStatus,
    ActionMembership,
    ActionRole,
    GlobalRole,
    IdentityPrincipal,
    UserAccount,
)

ACTION_ID = UUID("20000000-0000-4000-8000-000000000001")
USER_ID = UUID("10000000-0000-4000-8000-000000000077")
NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)


def principal(
    *,
    global_roles: frozenset[GlobalRole] = frozenset(),
    action_role: ActionRole | None = None,
) -> IdentityPrincipal:
    return IdentityPrincipal(
        account=UserAccount(
            id=USER_ID,
            email="treasurer@leonaid.invalid",
            display_name="Treasurer",
            status=AccountStatus.ACTIVE,
        ),
        global_roles=global_roles,
        action_memberships=(
            ()
            if action_role is None
            else (
                ActionMembership(
                    id=uuid4(),
                    action_id=ACTION_ID,
                    action_name="Krapfentaxi 2027",
                    user_id=USER_ID,
                    role=action_role,
                    active_from=NOW,
                ),
            )
        ),
    )


FINANCE_MANAGER = principal(global_roles=frozenset({GlobalRole.FINANCE_MANAGER}))
REFUSED = (
    principal(global_roles=frozenset({GlobalRole.FINANCE_READER})),
    principal(action_role=ActionRole.FINANCE_READER),
    principal(action_role=ActionRole.ACQUIRER),
)
REFUSED_IDS = ("global-finance-reader", "finance-reader", "acquirer")


class Recorder:
    """Answers every repository call with a marker and records it."""

    def __init__(self, result: Any = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._result = result

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, {"args": args, **kwargs}))
            return self._result

        return call


def release(service: InvoiceService, actor: IdentityPrincipal) -> Any:
    return asyncio.run(
        service.issue(
            actor,
            ACTION_ID,
            uuid4(),
            service_on=date(2027, 2, 3),
            idempotency_key="invoice-release:test",
            request_id="test",
        )
    )


def test_finance_manager_releases_an_invoice() -> None:
    repository = Recorder()
    release(InvoiceService(repository), FINANCE_MANAGER)  # type: ignore[arg-type]
    [(name, arguments)] = repository.calls
    assert name == "issue"
    assert arguments["actor_user_id"] == USER_ID


@pytest.mark.parametrize("actor", REFUSED, ids=REFUSED_IDS)
def test_other_roles_do_not_release(actor: IdentityPrincipal) -> None:
    repository = Recorder()
    with pytest.raises(PermissionDenied) as error:
        release(InvoiceService(repository), actor)  # type: ignore[arg-type]
    assert error.value.code == "invoice_issue_required"
    assert repository.calls == []


def test_finance_manager_reads_the_order_list_and_delivery_settings() -> None:
    orders = Recorder(result=())
    listing = asyncio.run(
        CommitmentService(orders).list_for_action(  # type: ignore[arg-type]
            FINANCE_MANAGER, ACTION_ID
        )
    )
    assert listing.records == ()
    delivery = Recorder(result="configuration")
    assert (
        asyncio.run(
            DeliveryService(delivery).get(  # type: ignore[arg-type]
                FINANCE_MANAGER, ACTION_ID
            )
        )
        == "configuration"
    )


@pytest.mark.parametrize("actor", REFUSED, ids=REFUSED_IDS)
def test_other_roles_do_not_read_the_order_list(actor: IdentityPrincipal) -> None:
    with pytest.raises(PermissionDenied):
        asyncio.run(
            CommitmentService(Recorder(result=())).list_for_action(  # type: ignore[arg-type]
                actor, ACTION_ID
            )
        )
    with pytest.raises(PermissionDenied):
        asyncio.run(
            DeliveryService(Recorder()).get(actor, ACTION_ID)  # type: ignore[arg-type]
        )
