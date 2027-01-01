"""What several route modules share: services, request values, mappings."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone
from decimal import Decimal
from typing import cast

from fastapi import Request, Response

from leonaid.application.actions import CharityActionService
from leonaid.application.buyer_mails import BuyerMailService
from leonaid.application.identity import IdentityQueryService
from leonaid.application.legal_configuration import LegalConfigurationService
from leonaid.application.sessions import SessionGrant, SessionService
from leonaid.domain.commitments import UnitQuantity
from leonaid.domain.delivery import DeliveryConfiguration, DeliveryStartPoint
from leonaid.domain.sessions import SESSION_COOKIE_NAME
from leonaid.entrypoints.fastapi.schemas import (
    DeliveryConfigurationResponse,
    DeliveryStartPointResponse,
    DeliveryWindowResponse,
    UnitQuantityResponse,
)


def identity_service(request: Request) -> IdentityQueryService:
    return cast(IdentityQueryService, request.app.state.identity_service)


def authentication_service(request: Request) -> SessionService:
    return cast(SessionService, request.app.state.session_service)


def action_service(request: Request) -> CharityActionService:
    return cast(CharityActionService, request.app.state.action_service)


def buyer_mail_service(request: Request) -> BuyerMailService:
    return cast(BuyerMailService, request.app.state.buyer_mail_service)


def legal_configuration_service(request: Request) -> LegalConfigurationService:
    return cast(
        LegalConfigurationService,
        request.app.state.legal_configuration_service,
    )


def session_token(request: Request) -> str | None:
    return request.cookies.get(SESSION_COOKIE_NAME)


def request_id(request: Request) -> str:
    return cast(str, request.state.request_id)


def device_hint(request: Request) -> str | None:
    return request.headers.get("user-agent")


def set_session_cookie(response: Response, grant: SessionGrant) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=grant.raw_token,
        expires=grant.expires_at,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"


def unit_quantity_responses(
    quantities: Iterable[UnitQuantity],
) -> list[UnitQuantityResponse]:
    return [
        UnitQuantityResponse(unit=item.unit.value, quantity=item.quantity)
        for item in quantities
    ]


def decimal_text(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def delivery_start_point_response(
    start: DeliveryStartPoint | None,
) -> DeliveryStartPointResponse | None:
    if start is None:
        return None
    return DeliveryStartPointResponse(
        label=start.label,
        address=start.address,
        lat=None if start.point is None else float(start.point.lat),
        lon=None if start.point is None else float(start.point.lon),
        locating=start.locating,
    )


def delivery_configuration_response(
    configuration: DeliveryConfiguration,
    *,
    available_only: bool = False,
) -> DeliveryConfigurationResponse:
    return DeliveryConfigurationResponse(
        action_id=configuration.action_id,
        enabled=configuration.enabled,
        timezone=configuration.timezone,
        revision=configuration.revision,
        # The start point is for managers and drivers, not the order form.
        start_point=(
            None
            if available_only
            else delivery_start_point_response(configuration.start)
        ),
        windows=[
            DeliveryWindowResponse.model_validate(window)
            for window in configuration.windows
            if not available_only
            or (
                configuration.enabled
                and not window.retired
                and window.bounds(configuration.timezone)[0]
                > datetime.now(timezone.utc)
            )
        ],
        postal_codes=sorted(configuration.postal_codes),
        area_label=configuration.area_label,
    )
