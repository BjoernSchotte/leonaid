"""The command palette's search."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Query, Request, Response

from leonaid.application.search import (
    SEARCH_LIMIT_DEFAULT,
    SEARCH_LIMIT_MAX,
    SEARCH_QUERY_MAX_LENGTH,
    SEARCH_QUERY_MIN_LENGTH,
    SearchQuery,
    SearchService,
)
from leonaid.entrypoints.fastapi.routes.common import identity_service, session_token
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_ERROR_RESPONSES,
    SearchResponse,
    SearchResultResponse,
)

router = APIRouter()


def search_service(request: Request) -> SearchService:
    return cast(SearchService, request.app.state.search_service)


@router.get(
    "/api/v1/search",
    operation_id="searchCore",
    response_model=SearchResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["search"],
)
async def search_core(
    request: Request,
    response: Response,
    q: Annotated[
        str,
        Query(
            min_length=SEARCH_QUERY_MIN_LENGTH,
            max_length=SEARCH_QUERY_MAX_LENGTH,
            description=(
                "Search text; actions, orders, invoices and members the "
                "account may read."
            ),
        ),
    ],
    limit: Annotated[int, Query(ge=1, le=SEARCH_LIMIT_MAX)] = SEARCH_LIMIT_DEFAULT,
) -> SearchResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    results = await search_service(request).search(actor, SearchQuery(q, limit))
    response.headers["Cache-Control"] = "no-store"
    return SearchResponse(
        results=[SearchResultResponse.model_validate(item) for item in results]
    )
