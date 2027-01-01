"""The core HTTP API is split into one module per area (fastapi/routes/)."""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from uuid import UUID

from fastapi.routing import APIRoute
from starlette.routing import Match

from leonaid.entrypoints.fastapi import routes
from tests.unit.test_architecture_boundaries import imported_modules

PACKAGE = "leonaid.entrypoints.fastapi.routes"
DIRECTORY = Path(routes.__file__).parent
# Everyone may call these without a session: probes, metrics (the proxy keeps
# them inside the network), public pages, sign-in and links from e-mails.
PUBLIC = {
    "GET /health/live",
    "GET /health/ready",
    "GET /metrics",
    "GET /api/v1/platform",
    "GET /api/v1/public/legal-notice",
    "GET /api/v1/public/privacy-policy",
    "GET /api/v1/public/campaigns",
    "GET /api/v1/public/actions/alias/{public_alias}",
    "GET /api/v1/public/actions/archive/{archive_slug}",
    "GET /api/v1/public/actions/campaign/{archive_slug}",
    "POST /api/v1/public/actions/{public_alias}/orders",
    "POST /api/v1/auth/login",
    "POST /api/v1/auth/login/complete",
    "POST /api/v1/auth/logout",
    "POST /api/v1/invitations/accept",
    "POST /api/v1/email-changes/confirm",
}
# Every IdentityQueryService call that takes the session token refuses a request
# without a valid session.
SESSION_CHECK = re.compile(
    r"identity_service\(request\)\."
    r"(authenticate\w*|fresh_until|current_identity|set_preferred_surface)\("
)


def core_routes() -> list[APIRoute]:
    found = [route for router in routes.routers for route in router.routes]
    assert all(isinstance(route, APIRoute) for route in found)
    return [route for route in found if isinstance(route, APIRoute)]


def key(route: APIRoute) -> str:
    return f"{' '.join(sorted(route.methods))} {route.path}"


def test_every_route_module_is_registered_once() -> None:
    modules = {path.stem for path in DIRECTORY.glob("*.py")} - {"__init__", "common"}
    registered = [
        {
            route.endpoint.__module__
            for route in router.routes
            if hasattr(route, "endpoint")
        }
        for router in routes.routers
    ]
    assert all(len(owners) == 1 for owners in registered)
    names = [
        owner.removeprefix(f"{PACKAGE}.") for owners in registered for owner in owners
    ]
    assert sorted(names) == sorted(modules)


def test_route_modules_share_only_the_common_module() -> None:
    violations = {
        f"{path.stem} -> {module}"
        for path in DIRECTORY.glob("*.py")
        if path.stem != "__init__"
        for module in imported_modules(path)
        if module.startswith(PACKAGE)
        and (path.stem == "common" or module != f"{PACKAGE}.common")
    }
    assert violations == set()


def test_no_route_hides_another() -> None:
    """Starlette takes the first match, so a fixed path must be registered
    before a parameter that would also match it, in whichever module."""
    table = core_routes()
    hidden = []
    for route in table:
        path = re.sub(r"\{[^}]+\}", str(UUID(int=1)), route.path)
        for method in route.methods:
            scope = {"type": "http", "method": method, "path": path, "root_path": ""}
            first = next(r for r in table if r.matches(dict(scope))[0] is Match.FULL)
            if first is not route:
                hidden.append(f"{key(route)} answered by {key(first)}")
    assert hidden == []


def test_every_route_outside_the_public_list_asks_for_the_session() -> None:
    open_routes = set()
    for route in core_routes():
        source = inspect.getsource(route.endpoint)
        module = inspect.getmodule(route.endpoint)
        # A handler may leave the check to a helper of its own module.
        for name in re.findall(r"await (_\w+)\(", source):
            source += inspect.getsource(getattr(module, name))
        if not SESSION_CHECK.search(source):
            open_routes.add(key(route))
    assert open_routes == PUBLIC
