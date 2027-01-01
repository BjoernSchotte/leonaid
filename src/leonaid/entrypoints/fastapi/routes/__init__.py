"""The core HTTP API, one module per area.

A module holds its routes and the mappings only they use. What several areas
share lives in `common`; route modules do not import each other
(tests/unit/test_route_modules.py).
"""

from leonaid.entrypoints.fastapi.routes import (
    acquisition,
    actions,
    activity_feed,
    authentication,
    campaign_aliases,
    commitments,
    dashboard,
    delivery,
    documents,
    donations,
    exports,
    feature_flags,
    identity,
    invitations,
    invoices,
    legal_configuration,
    operations,
    platform,
    privacy,
    public_actions,
    search,
)

# A new module belongs here; the application registers each router and refuses
# a path two of them claim (leonaid.bootstrap.registry).
routers = (
    platform.router,
    public_actions.router,
    identity.router,
    authentication.router,
    invitations.router,
    search.router,
    feature_flags.router,
    operations.router,
    legal_configuration.router,
    privacy.router,
    actions.router,
    campaign_aliases.router,
    dashboard.router,
    commitments.router,
    invoices.router,
    donations.router,
    exports.router,
    documents.router,
    acquisition.router,
    activity_feed.router,
    delivery.router,
)
