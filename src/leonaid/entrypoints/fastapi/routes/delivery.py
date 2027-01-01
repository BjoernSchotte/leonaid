"""Delivery windows, board, tours and map pins."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response

from leonaid.application.delivery import DeliveryService
from leonaid.application.delivery_board import DeliveryBoardService
from leonaid.application.delivery_tours import DeliveryTourService
from leonaid.domain.delivery import (
    DeliveryConfiguration,
    DeliveryStartPoint,
    DeliveryWindow,
)
from leonaid.domain.delivery_board import DeliveryBoard, DeliveryDrop
from leonaid.domain.delivery_geo import GeoPoint
from leonaid.domain.delivery_tours import (
    DayTours,
    DriverTour,
    MapTiles,
    MyTour,
    TourRead,
    TourStopView,
    TourWindow,
)
from leonaid.domain.errors import DomainInvariantError
from leonaid.entrypoints.fastapi.routes.common import (
    delivery_configuration_response,
    delivery_start_point_response,
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    DeliveryBoardDriverResponse,
    DeliveryBoardResponse,
    DeliveryBoardWindowResponse,
    DeliveryConfigurationRequest,
    DeliveryConfigurationResponse,
    DeliveryDayToursResponse,
    DeliveryDriverAssignmentRequest,
    DeliveryDriverAssignmentResponse,
    DeliveryDropAddressResponse,
    DeliveryDropContactResponse,
    DeliveryDropQuantityResponse,
    DeliveryDropResponse,
    DeliveryPinRequest,
    DeliveryStateRequest,
    DeliveryTourOrderRequest,
    DeliveryTourResponse,
    DeliveryTourStopResponse,
    DeliveryTourWindowResponse,
    DeliveryWindowClosureResponse,
    DeliveryWindowClosureResultResponse,
    DeliveryWindowFullyBookedRequest,
    DeliveryWindowReopenResponse,
    MY_TOUR_READS_RESPONSES,
    MapTilesResponse,
    MyTourReadsRequest,
    MyTourResponse,
)

router = APIRouter()


def requested_start_point(
    body: DeliveryConfigurationRequest, current: DeliveryConfiguration
) -> DeliveryStartPoint | None:
    """Absent keeps the stored start point; null removes it."""

    if "start_point" not in body.model_fields_set:
        return current.start
    start = body.start_point
    if start is None:
        return None
    return DeliveryStartPoint(
        label=start.label,
        address=start.address,
        point=(
            None
            if start.lat is None or start.lon is None
            else GeoPoint.parse(start.lat, start.lon)
        ),
    )


@router.get(
    "/api/v1/actions/{action_id}/delivery-configuration",
    operation_id="getDeliveryConfiguration",
    response_model=DeliveryConfigurationResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def get_delivery_configuration(
    action_id: UUID, request: Request, response: Response
) -> DeliveryConfigurationResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    service = cast(DeliveryService, request.app.state.delivery_service)
    result = await service.get(actor, action_id)
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_configuration_response(result)


@router.put(
    "/api/v1/actions/{action_id}/delivery-configuration",
    operation_id="saveDeliveryConfiguration",
    response_model=DeliveryConfigurationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def save_delivery_configuration(
    action_id: UUID,
    body: DeliveryConfigurationRequest,
    request: Request,
    response: Response,
) -> DeliveryConfigurationResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    service = cast(DeliveryService, request.app.state.delivery_service)
    current = await service.get_for_change(actor, action_id)
    current_ids = {window.id for window in current.windows}
    if any(
        window.id is not None and window.id not in current_ids
        for window in body.windows
    ):
        raise DomainInvariantError(
            "delivery_window_action_mismatch",
            "Bitte nur bestehende Fenster dieser Aktion auswählen. Neue Fenster erhalten ihre ID beim Speichern.",
        )
    # Existing windows may echo the stored switch (ignored); a new window
    # cannot start full, so the client must not believe it created one.
    if any(window.id is None and window.fully_booked for window in body.windows):
        raise DomainInvariantError(
            "delivery_window_full_new",
            "Neue Fenster sind zunächst buchbar; „Ausgebucht“ danach im Tab setzen.",
        )
    configuration = DeliveryConfiguration(
        action_id=action_id,
        enabled=body.enabled,
        timezone=body.timezone,
        revision=body.expected_revision,
        start=requested_start_point(body, current),
        # Absent fields keep the stored delivery area (older clients).
        postal_codes=(
            frozenset(body.postal_codes)
            if body.postal_codes is not None
            else current.postal_codes
        ),
        area_label=(
            body.area_label
            if "area_label" in body.model_fields_set
            else current.area_label
        ),
        windows=tuple(
            DeliveryWindow(
                id=window.id or uuid4(),
                action_id=action_id,
                delivery_on=window.delivery_on,
                starts_at=window.starts_at,
                ends_at=window.ends_at,
                retired=window.retired,
            )
            for window in body.windows
        ),
    )
    result = await service.save(actor, configuration, request_id=request_id(request))
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_configuration_response(result)


@router.put(
    "/api/v1/actions/{action_id}/delivery-windows/{window_id}/fully-booked",
    operation_id="setDeliveryWindowFullyBooked",
    response_model=DeliveryConfigurationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_delivery_window_fully_booked(
    action_id: UUID,
    window_id: UUID,
    body: DeliveryWindowFullyBookedRequest,
    request: Request,
    response: Response,
) -> DeliveryConfigurationResponse:
    """Mark a delivery window as "ausgebucht" or open it again."""
    actor = await identity_service(request).authenticate(session_token(request))
    service = cast(DeliveryService, request.app.state.delivery_service)
    result = await service.set_fully_booked(
        actor,
        action_id,
        window_id,
        fully_booked=body.fully_booked,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_configuration_response(result)


# ---------- Delivery day board ----------


def delivery_board_service(request: Request) -> DeliveryBoardService:
    return cast(DeliveryBoardService, request.app.state.delivery_board_service)


def delivery_drop_response(drop: DeliveryDrop) -> DeliveryDropResponse:
    return DeliveryDropResponse(
        commitment_id=drop.commitment_id,
        window_id=drop.window_id,
        buyer_name=drop.buyer_name,
        quantities=[
            DeliveryDropQuantityResponse(unit=item.unit, quantity=item.quantity)  # type: ignore[arg-type]
            for item in drop.quantities
        ],
        total_boxes=drop.total_boxes,
        address=(
            DeliveryDropAddressResponse(
                recipient_name=drop.address.recipient_name,
                street_line1=drop.address.street_line_1,
                postal_code=drop.address.postal_code,
                city=drop.address.city,
            )
            if drop.address
            else None
        ),
        contact=(
            DeliveryDropContactResponse(
                name=drop.contact.name,
                phone=drop.contact.phone,
                driver_note=drop.contact.driver_note,
            )
            if drop.contact
            else None
        ),
        state=drop.state.value,
        state_changed_at=drop.state_changed_at,
        state_changed_by_name=drop.state_changed_by_name,
        driver_user_id=drop.driver_user_id,
        driver_name=drop.driver_name,
        revision=drop.revision,
        missed_at_closure=drop.missed_at_closure,
        photos_allowed=drop.photos_allowed,
        order_status=drop.order_status,  # type: ignore[arg-type]
    )


def delivery_board_response(board: DeliveryBoard) -> DeliveryBoardResponse:
    return DeliveryBoardResponse(
        action_id=board.action_id,
        action_name=board.action_name,
        timezone=board.timezone,
        day=board.day,
        days=list(board.days),
        manager=board.manager,
        windows=[
            DeliveryBoardWindowResponse(
                id=window.id,
                starts_at=window.starts_at,
                ends_at=window.ends_at,
                retired=window.retired,
                fully_booked=window.fully_booked,
                closure=(
                    DeliveryWindowClosureResponse(
                        closed_at=window.closure.closed_at,
                        closed_by_name=window.closure.closed_by_name,
                        missed_count=window.closure.missed_count,
                    )
                    if window.closure
                    else None
                ),
                drops=[delivery_drop_response(drop) for drop in window.drops],
            )
            for window in board.windows
        ],
        drivers=[
            DeliveryBoardDriverResponse(
                user_id=driver.user_id, display_name=driver.display_name
            )
            for driver in board.drivers
        ],
        follow_up_tasks=board.follow_up_tasks,
    )


@router.get(
    "/api/v1/actions/{action_id}/delivery-board",
    operation_id="getDeliveryBoard",
    response_model=DeliveryBoardResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def get_delivery_board(
    action_id: UUID,
    request: Request,
    response: Response,
    day: date | None = None,
) -> DeliveryBoardResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    board = await delivery_board_service(request).board(
        actor, action_id, day=day, viewed_at=datetime.now(timezone.utc)
    )
    # Drivers' addresses and phones never land in any cache.
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_board_response(board)


@router.put(
    "/api/v1/actions/{action_id}/commitments/{commitment_id}/delivery-state",
    operation_id="setDeliveryState",
    response_model=DeliveryDropResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_delivery_state(
    action_id: UUID,
    commitment_id: UUID,
    body: DeliveryStateRequest,
    request: Request,
    response: Response,
) -> DeliveryDropResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    drop = await delivery_board_service(request).set_state(
        actor,
        action_id,
        commitment_id,
        delivered=body.delivered,
        missed=body.missed,
        expected_revision=body.expected_revision,
        request_id=request_id(request),
        occurred_at=datetime.now(timezone.utc),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_drop_response(drop)


@router.put(
    "/api/v1/actions/{action_id}/delivery-board/drivers",
    operation_id="assignDeliveryDriver",
    response_model=DeliveryDriverAssignmentResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def assign_delivery_driver(
    action_id: UUID,
    body: DeliveryDriverAssignmentRequest,
    request: Request,
) -> DeliveryDriverAssignmentResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    changed = await delivery_board_service(request).assign_driver(
        actor,
        action_id,
        commitment_ids=tuple(body.commitment_ids),
        driver_user_id=body.driver_user_id,
        request_id=request_id(request),
        occurred_at=datetime.now(timezone.utc),
    )
    return DeliveryDriverAssignmentResponse(changed=changed)


@router.post(
    "/api/v1/actions/{action_id}/delivery-windows/{window_id}/closure",
    operation_id="closeDeliveryWindow",
    response_model=DeliveryWindowClosureResultResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def close_delivery_window(
    action_id: UUID, window_id: UUID, request: Request
) -> DeliveryWindowClosureResultResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    service = delivery_board_service(request)
    missed = await service.close_window(
        actor,
        action_id,
        window_id,
        request_id=request_id(request),
        occurred_at=datetime.now(timezone.utc),
    )
    return DeliveryWindowClosureResultResponse(
        missed_count=missed,
        follow_up="tasks" if service.follow_up_tasks else "board",
    )


@router.delete(
    "/api/v1/actions/{action_id}/delivery-windows/{window_id}/closure",
    operation_id="reopenDeliveryWindow",
    response_model=DeliveryWindowReopenResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def reopen_delivery_window(
    action_id: UUID, window_id: UUID, request: Request
) -> DeliveryWindowReopenResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    reopened = await delivery_board_service(request).reopen_window(
        actor,
        action_id,
        window_id,
        request_id=request_id(request),
        occurred_at=datetime.now(timezone.utc),
    )
    return DeliveryWindowReopenResponse(reopened_count=reopened)


# ---------- Delivery tours ----------


def delivery_tour_service(request: Request) -> DeliveryTourService:
    return cast(DeliveryTourService, request.app.state.delivery_tour_service)


def delivery_tour_window_response(window: TourWindow) -> DeliveryTourWindowResponse:
    return DeliveryTourWindowResponse(
        window_id=window.window_id,
        starts_at=window.starts_at,
        ends_at=window.ends_at,
        closed=window.closed,
        stops=[delivery_tour_stop_response(stop) for stop in window.stops],
    )


def delivery_tour_stop_response(stop: TourStopView) -> DeliveryTourStopResponse:
    return DeliveryTourStopResponse(
        drop=delivery_drop_response(stop.drop),
        base_rank=stop.base_rank,
        driver_rank=stop.driver_rank,
        effective_rank=stop.effective_rank,
        new_for_driver=stop.new_for_driver,
        lat=None if stop.point is None else float(stop.point.lat),
        lon=None if stop.point is None else float(stop.point.lon),
    )


def map_tiles_response(tiles: MapTiles) -> MapTilesResponse:
    return MapTilesResponse(tile_url=tiles.tile_url, attribution=tiles.attribution)


def delivery_tour_response(tour: DriverTour) -> DeliveryTourResponse:
    return DeliveryTourResponse(
        driver_user_id=tour.driver_user_id,
        driver_name=tour.driver_name,
        day=tour.day,
        revision=tour.revision,
        driver_ordered_at=tour.driver_ordered_at,
        windows=[delivery_tour_window_response(window) for window in tour.windows],
    )


def day_tours_response(tours: DayTours, tiles: MapTiles) -> DeliveryDayToursResponse:
    return DeliveryDayToursResponse(
        action_id=tours.action_id,
        action_name=tours.action_name,
        timezone=tours.timezone,
        day=tours.day,
        days=list(tours.days),
        unassigned=[delivery_tour_window_response(w) for w in tours.unassigned],
        tours=[delivery_tour_response(tour) for tour in tours.tours],
        drivers=[
            DeliveryBoardDriverResponse(
                user_id=driver.user_id, display_name=driver.display_name
            )
            for driver in tours.drivers
        ],
        start_point=delivery_start_point_response(tours.start),
        map=map_tiles_response(tiles),
    )


def my_tour_response(mine: MyTour, tiles: MapTiles) -> MyTourResponse:
    return MyTourResponse(
        action_id=mine.action_id,
        action_name=mine.action_name,
        timezone=mine.timezone,
        days=list(mine.days),
        tour=delivery_tour_response(mine.tour) if mine.tour else None,
        start_point=delivery_start_point_response(mine.start),
        map=map_tiles_response(tiles),
    )


@router.get(
    "/api/v1/actions/{action_id}/delivery-board/tours",
    operation_id="getDeliveryTours",
    response_model=DeliveryDayToursResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def get_delivery_tours(
    action_id: UUID,
    request: Request,
    response: Response,
    day: date | None = None,
) -> DeliveryDayToursResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    service = delivery_tour_service(request)
    tours = await service.day_tours(
        actor, action_id, day=day, viewed_at=datetime.now(timezone.utc)
    )
    response.headers["Cache-Control"] = "private, no-store"
    return day_tours_response(tours, service.tiles)


@router.put(
    "/api/v1/actions/{action_id}/delivery-board/tours/{driver_user_id}/order",
    operation_id="saveDeliveryTourOrder",
    response_model=DeliveryTourResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def save_delivery_tour_order(
    action_id: UUID,
    driver_user_id: UUID,
    body: DeliveryTourOrderRequest,
    request: Request,
    response: Response,
) -> DeliveryTourResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    tour = await delivery_tour_service(request).save_base_order(
        actor,
        action_id,
        driver_user_id,
        day=body.day,
        ordered_ids=body.commitment_ids,
        expected_revision=body.expected_revision,
        request_id=request_id(request),
        occurred_at=datetime.now(timezone.utc),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_tour_response(tour)


@router.delete(
    "/api/v1/actions/{action_id}/delivery-board/tours/{driver_user_id}/driver-order",
    operation_id="discardDeliveryDriverOrder",
    response_model=DeliveryTourResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def discard_delivery_driver_order(
    action_id: UUID,
    driver_user_id: UUID,
    day: date,
    request: Request,
    response: Response,
) -> DeliveryTourResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    tour = await delivery_tour_service(request).discard_driver_order(
        actor,
        action_id,
        driver_user_id,
        day=day,
        request_id=request_id(request),
        occurred_at=datetime.now(timezone.utc),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_tour_response(tour)


@router.get(
    "/api/v1/actions/{action_id}/my-tour",
    operation_id="getMyTour",
    response_model=MyTourResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def get_my_tour(
    action_id: UUID,
    request: Request,
    response: Response,
    day: date | None = None,
) -> MyTourResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    service = delivery_tour_service(request)
    mine = await service.my_tour(
        actor, action_id, day=day, viewed_at=datetime.now(timezone.utc)
    )
    response.headers["Cache-Control"] = "private, no-store"
    return my_tour_response(mine, service.tiles)


@router.post(
    "/api/v1/actions/{action_id}/my-tour/reads",
    operation_id="recordMyTourReads",
    status_code=204,
    response_class=Response,
    responses=MY_TOUR_READS_RESPONSES,
    tags=["actions"],
)
async def record_my_tour_reads(
    action_id: UUID, body: MyTourReadsRequest, request: Request
) -> Response:
    """Reads of "Meine Tour" the device showed offline (spec §10): each is
    audited at its read time; windows without an own stop are ignored."""
    actor = await identity_service(request).authenticate(session_token(request))
    await delivery_tour_service(request).record_reads(
        actor,
        action_id,
        [TourRead(read.window_id, read.read_at) for read in body.reads],
        received_at=datetime.now(timezone.utc),
    )
    return Response(status_code=204, headers={"Cache-Control": "private, no-store"})


@router.put(
    "/api/v1/actions/{action_id}/my-tour/order",
    operation_id="saveMyTourOrder",
    response_model=DeliveryTourResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def save_my_tour_order(
    action_id: UUID,
    body: DeliveryTourOrderRequest,
    request: Request,
    response: Response,
) -> DeliveryTourResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    tour = await delivery_tour_service(request).save_driver_order(
        actor,
        action_id,
        day=body.day,
        ordered_ids=body.commitment_ids,
        expected_revision=body.expected_revision,
        request_id=request_id(request),
        occurred_at=datetime.now(timezone.utc),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_tour_response(tour)


@router.put(
    "/api/v1/actions/{action_id}/delivery-geo/{commitment_id}",
    operation_id="setDeliveryPin",
    response_model=DeliveryTourStopResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_delivery_pin(
    action_id: UUID,
    commitment_id: UUID,
    body: DeliveryPinRequest,
    request: Request,
    response: Response,
) -> DeliveryTourStopResponse:
    """The manager's pin for a stop whose address was not found (spec §6.4).

    409 only when concurrent tour writes exhaust the serialization retries.
    """
    actor = await identity_service(request).authenticate(session_token(request))
    stop = await delivery_tour_service(request).set_pin(
        actor,
        action_id,
        commitment_id,
        lat=body.lat,
        lon=body.lon,
        request_id=request_id(request),
        occurred_at=datetime.now(timezone.utc),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return delivery_tour_stop_response(stop)
