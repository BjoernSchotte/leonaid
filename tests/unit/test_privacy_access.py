"""Who may run data-subject requests: system admins and the privacy officer."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest

from leonaid.application.errors import Conflict, PermissionDenied, ResourceNotFound
from leonaid.application.identity import ROLE_LABELS
from leonaid.application.policies import require_privacy_access
from leonaid.application.privacy import PrivacyService
from leonaid.domain.identity import (
    AccountStatus,
    ActionMembership,
    ActionRole,
    GlobalRole,
    IdentityPrincipal,
    UserAccount,
)
from leonaid.domain.policies import may_manage_action

NOW = datetime(2026, 12, 28, tzinfo=timezone.utc)
USER = UUID("10000000-0000-4000-8000-000000000099")
ACTION = UUID("20000000-0000-4000-8000-000000000001")
EMAIL = "mara.muster@musterwerk.leonaid.invalid"


def principal(
    *action_roles: ActionRole,
    global_roles: frozenset[GlobalRole] = frozenset(),
    status: AccountStatus = AccountStatus.ACTIVE,
) -> IdentityPrincipal:
    return IdentityPrincipal(
        account=UserAccount(
            id=USER,
            email="dora.datenschutz@leonaid.invalid",
            display_name="Dora Datenschutz",
            status=status,
        ),
        global_roles=global_roles,
        action_memberships=tuple(
            ActionMembership(
                id=uuid4(),
                action_id=ACTION,
                action_name="Krapfentaxi 2026",
                user_id=USER,
                role=role,
                active_from=NOW,
            )
            for role in action_roles
        ),
    )


OFFICER = principal(global_roles=frozenset({GlobalRole.PRIVACY_OFFICER}))
ADMIN = principal(global_roles=frozenset({GlobalRole.SYSTEM_ADMIN}))
DENIED = (
    principal(global_roles=frozenset({GlobalRole.FINANCE_MANAGER})),
    principal(global_roles=frozenset({GlobalRole.FINANCE_READER})),
    principal(ActionRole.CHARITY_ADMIN),
    principal(ActionRole.ACQUIRER),
    principal(ActionRole.FINANCE_READER),
    principal(ActionRole.DRIVER),
    principal(),
)


def test_role_has_its_label() -> None:
    assert GlobalRole("privacy_officer") is GlobalRole.PRIVACY_OFFICER
    assert ROLE_LABELS[GlobalRole.PRIVACY_OFFICER] == "Datenschutz"


@pytest.mark.parametrize("allowed", (OFFICER, ADMIN))
def test_privacy_officer_and_system_admin_pass(allowed: IdentityPrincipal) -> None:
    require_privacy_access(allowed)


@pytest.mark.parametrize("member", DENIED)
def test_other_roles_are_refused(member: IdentityPrincipal) -> None:
    with pytest.raises(PermissionDenied) as captured:
        require_privacy_access(member)
    assert captured.value.code == "privacy_access_required"


@pytest.mark.parametrize(
    "status", (AccountStatus.SUSPENDED, AccountStatus.ARCHIVED, AccountStatus.INVITED)
)
def test_a_blocked_officer_is_refused(status: AccountStatus) -> None:
    with pytest.raises(PermissionDenied):
        require_privacy_access(
            principal(
                global_roles=frozenset({GlobalRole.PRIVACY_OFFICER}), status=status
            )
        )


def test_privacy_officer_is_no_system_admin() -> None:
    assert OFFICER.may_use_privacy
    assert not OFFICER.is_system_admin
    assert not may_manage_action(OFFICER, ACTION)


def test_one_account_holds_global_and_action_roles_at_once() -> None:
    member = principal(
        ActionRole.CHARITY_ADMIN,
        ActionRole.ACQUIRER,
        global_roles=frozenset(
            {GlobalRole.FINANCE_MANAGER, GlobalRole.PRIVACY_OFFICER}
        ),
    )
    assert member.roles_for(ACTION) == {ActionRole.CHARITY_ADMIN, ActionRole.ACQUIRER}
    assert member.global_roles == {
        GlobalRole.FINANCE_MANAGER,
        GlobalRole.PRIVACY_OFFICER,
    }
    assert member.may_use_privacy
    assert may_manage_action(member, ACTION)
    assert not member.is_system_admin


class RecordingRepository:
    """Records the erasure call; every other call is not expected here."""

    def __init__(self) -> None:
        self.erasures: list[dict[str, Any]] = []

    async def erase_subject(self, **kwargs: Any) -> None:
        self.erasures.append(kwargs)
        return None

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected repository call: {name}")


def test_service_refuses_before_reading_any_data() -> None:
    repository = RecordingRepository()
    service = PrivacyService(repository)  # type: ignore[arg-type]
    for member in DENIED:
        with pytest.raises(PermissionDenied):
            asyncio.run(service.lookup(member, email=EMAIL))
        with pytest.raises(PermissionDenied):
            asyncio.run(service.export(member, email=EMAIL))
        with pytest.raises(PermissionDenied):
            asyncio.run(
                service.revoke(
                    member, consent_id=uuid4(), reason="Widerspruch", request_id="r"
                )
            )
        with pytest.raises(PermissionDenied):
            asyncio.run(
                service.erase(member, email=EMAIL, confirmation=EMAIL, request_id="r")
            )
    assert repository.erasures == []


def test_officer_erasure_keeps_the_confirmation_and_names_the_actor() -> None:
    repository = RecordingRepository()
    service = PrivacyService(repository)  # type: ignore[arg-type]
    with pytest.raises(Conflict) as captured:
        asyncio.run(
            service.erase(OFFICER, email=EMAIL, confirmation=EMAIL[:-1], request_id="r")
        )
    assert captured.value.code == "privacy_erasure_confirmation_mismatch"
    assert repository.erasures == []

    # The repository finds nothing here; the call itself carries the actor.
    with pytest.raises(ResourceNotFound):
        asyncio.run(
            service.erase(OFFICER, email=EMAIL, confirmation=EMAIL, request_id="req-1")
        )
    assert [
        (call["actor_user_id"], call["normalized_email"], call["request_id"])
        for call in repository.erasures
    ] == [(USER, EMAIL, "req-1")]
