"""The one landing rule of the admin host (specs/multi-domain §6.7).

Björn, 2026-11-03: any acquirer role → acquisition app, even next to other
roles; otherwise system admin → /admin/system, charity admin → /admin/,
finance roles → /admin/invoices, the data protection officer →
/admin/privacy. A chosen start area wins while the member
has a role for it. Members without back-office roles start in the PWA.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from leonaid.application.identity import (
    PreferredSurface,
    landing_path,
    navigation_for,
)
from leonaid.domain.identity import (
    AccountStatus,
    ActionMembership,
    ActionRole,
    GlobalRole,
    IdentityPrincipal,
    UserAccount,
)
from leonaid.platform.base_paths import ADMIN_BASE, PWA_BASE
from leonaid.platform.navigation import NavigationItem

NOW = datetime(2026, 11, 7, tzinfo=timezone.utc)
USER = UUID("10000000-0000-4000-8000-000000000042")
ACTION = UUID("30000000-0000-4000-8000-000000000001")
# Module pages every member gets in both apps.
MODULES = (
    NavigationItem("tasks", "Aufgaben", ADMIN_BASE + "tasks", "web"),
    NavigationItem("tasks", "Aufgaben", PWA_BASE + "tasks", "pwa"),
)


def principal(
    *roles: ActionRole, global_roles: frozenset[GlobalRole] = frozenset()
) -> IdentityPrincipal:
    return IdentityPrincipal(
        account=UserAccount(
            id=USER,
            email="member@leonaid.org",
            display_name="Member",
            status=AccountStatus.ACTIVE,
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
            for role in roles
        ),
    )


def land(
    member: IdentityPrincipal,
    preferred: PreferredSurface | None = None,
    *,
    delivery: bool = False,
) -> str:
    return landing_path(
        member, navigation_for(member, MODULES, delivery=delivery), preferred
    )


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (principal(ActionRole.ACQUIRER), PWA_BASE),
        # An acquirer role wins over every back-office role (new rule).
        (principal(ActionRole.ACQUIRER, ActionRole.CHARITY_ADMIN), PWA_BASE),
        (
            principal(
                ActionRole.ACQUIRER, global_roles=frozenset({GlobalRole.SYSTEM_ADMIN})
            ),
            PWA_BASE,
        ),
        (
            principal(global_roles=frozenset({GlobalRole.SYSTEM_ADMIN})),
            ADMIN_BASE + "system",
        ),
        (principal(ActionRole.CHARITY_ADMIN), ADMIN_BASE),
        (principal(ActionRole.FINANCE_READER), ADMIN_BASE + "invoices"),
        (
            principal(global_roles=frozenset({GlobalRole.FINANCE_MANAGER})),
            ADMIN_BASE + "invoices",
        ),
        (
            principal(global_roles=frozenset({GlobalRole.FINANCE_READER})),
            ADMIN_BASE + "invoices",
        ),
        (
            principal(global_roles=frozenset({GlobalRole.PRIVACY_OFFICER})),
            ADMIN_BASE + "privacy",
        ),
        # Finance work comes first; the privacy area stays in the rail.
        (
            principal(
                global_roles=frozenset(
                    {GlobalRole.FINANCE_MANAGER, GlobalRole.PRIVACY_OFFICER}
                )
            ),
            ADMIN_BASE + "invoices",
        ),
        # Module pages alone open no back office: the PWA holds them too.
        (principal(), PWA_BASE),
    ],
)
def test_default_landing(member: IdentityPrincipal, expected: str) -> None:
    assert land(member) == expected


def test_driver_starts_in_the_pwa() -> None:
    assert land(principal(ActionRole.DRIVER), delivery=True) == PWA_BASE


def test_preference_wins_while_the_member_has_a_role_for_it() -> None:
    both = principal(ActionRole.ACQUIRER, ActionRole.CHARITY_ADMIN)
    assert land(both, PreferredSurface.WEB) == ADMIN_BASE
    assert land(both, PreferredSurface.PWA) == PWA_BASE
    admin = principal(global_roles=frozenset({GlobalRole.SYSTEM_ADMIN}))
    # No PWA work: the preference is ignored, never a dead end.
    assert land(admin, PreferredSurface.PWA) == ADMIN_BASE + "system"
    acquirer = principal(ActionRole.ACQUIRER)
    assert land(acquirer, PreferredSurface.WEB) == PWA_BASE


def test_landing_is_always_below_a_base_path() -> None:
    for member in (
        principal(ActionRole.ACQUIRER),
        principal(ActionRole.CHARITY_ADMIN),
        principal(global_roles=frozenset({GlobalRole.SYSTEM_ADMIN})),
        principal(),
    ):
        for preferred in (None, PreferredSurface.WEB, PreferredSurface.PWA):
            assert land(member, preferred).startswith((ADMIN_BASE, PWA_BASE))


def web_keys(member: IdentityPrincipal) -> set[str]:
    return {
        item.key
        for item in navigation_for(member, MODULES)
        if item.surface == "web" and item.key != "tasks"
    }


def test_privacy_officer_sees_the_privacy_area_and_nothing_else_new() -> None:
    officer = principal(global_roles=frozenset({GlobalRole.PRIVACY_OFFICER}))
    assert web_keys(officer) == {"privacy"}
    # The same account as a finance manager gets the finance areas beside it.
    both = principal(
        global_roles=frozenset({GlobalRole.FINANCE_MANAGER, GlobalRole.PRIVACY_OFFICER})
    )
    assert web_keys(both) == {"overview-web", "orders", "invoices", "privacy"}
    admin = principal(global_roles=frozenset({GlobalRole.SYSTEM_ADMIN}))
    assert "privacy" in web_keys(admin)
    for other in (
        principal(global_roles=frozenset({GlobalRole.FINANCE_MANAGER})),
        principal(global_roles=frozenset({GlobalRole.FINANCE_READER})),
        principal(ActionRole.CHARITY_ADMIN, ActionRole.ACQUIRER),
    ):
        assert "privacy" not in web_keys(other)


def test_privacy_officer_may_choose_the_admin_app_beside_acquisition() -> None:
    officer = principal(
        ActionRole.ACQUIRER, global_roles=frozenset({GlobalRole.PRIVACY_OFFICER})
    )
    assert land(officer) == PWA_BASE
    assert land(officer, PreferredSurface.WEB) == ADMIN_BASE + "privacy"


def test_finance_manager_gets_orders_to_release_and_cancel() -> None:
    manager = principal(global_roles=frozenset({GlobalRole.FINANCE_MANAGER}))
    keys = web_keys(manager)
    assert {"orders", "invoices"} <= keys
    # Release and cancellation only: no action, member or acquisition areas.
    assert not keys & {"actions", "members", "acquisition-web"}
    reader = principal(global_roles=frozenset({GlobalRole.FINANCE_READER}))
    assert "orders" not in web_keys(reader)
    # A charity admin who is also finance manager keeps one orders entry.
    both = principal(
        ActionRole.CHARITY_ADMIN,
        global_roles=frozenset({GlobalRole.FINANCE_MANAGER}),
    )
    orders = [item for item in navigation_for(both, MODULES) if item.key == "orders"]
    assert len(orders) == 1
