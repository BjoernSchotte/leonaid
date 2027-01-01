"""Operations overview, pilot report, support and metrics."""

from __future__ import annotations

import hashlib
import json
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import PlainTextResponse

from leonaid.application.errors import Conflict, DependencyUnavailable, ResourceNotFound
from leonaid.application.operations import OperationsService, RequestDiagnostics
from leonaid.application.policies import require_system_admin
from leonaid.domain.calendar import local_day
from leonaid.entrypoints.fastapi.prometheus import render_operations_metrics
from leonaid.entrypoints.fastapi.routes.common import (
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    ApiErrorResponse,
    OperationalAlertResponse,
    OperationalApiMetricsResponse,
    OperationalCheckResponse,
    OperationalDependencyResponse,
    OperationalFailedJobResponse,
    OperationalJobRetryResponse,
    OperationalLoginMetricsResponse,
    OperationalMonitoringResponse,
    OperationalSiteHostResponse,
    OperationalStatusCountsResponse,
    OperationsOverviewResponse,
    PilotDailyDependenciesResponse,
    PilotDailyMonitoringResponse,
    PilotDailyReportResponse,
    SupportRequestDiagnosticResponse,
)

router = APIRouter()


def operations_service(request: Request) -> OperationsService:
    return cast(OperationsService, request.app.state.operations_service)


def request_diagnostics(request: Request) -> RequestDiagnostics:
    return cast(RequestDiagnostics, request.app.state.request_diagnostics)


@router.get(
    "/api/v1/admin/operations",
    operation_id="getOperationsOverview",
    response_model=OperationsOverviewResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["operations"],
)
async def operations_overview(
    request: Request,
    response: Response,
) -> OperationsOverviewResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    require_system_admin(actor)
    snapshot = await operations_service(request).snapshot(
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return OperationsOverviewResponse(
        generated_at=snapshot.generated_at,
        request_id=snapshot.request_id,
        api=OperationalApiMetricsResponse.model_validate(snapshot.api),
        dependencies=[
            OperationalDependencyResponse.model_validate(item)
            for item in snapshot.dependencies
        ],
        outbox=OperationalStatusCountsResponse.model_validate(snapshot.outbox),
        next_pending_attempt_at=snapshot.next_pending_attempt_at,
        oldest_due_pending_age_seconds=snapshot.oldest_due_pending_age_seconds,
        mail=OperationalStatusCountsResponse.model_validate(snapshot.mail),
        login=OperationalLoginMetricsResponse.model_validate(snapshot.login),
        failed_jobs=[
            OperationalFailedJobResponse.model_validate(item)
            for item in snapshot.failed_jobs
        ],
        monitoring=OperationalMonitoringResponse(
            status=snapshot.monitoring.status,
            checks=[
                OperationalCheckResponse.model_validate(item)
                for item in snapshot.monitoring.checks
            ],
            active_alerts=[
                OperationalAlertResponse.model_validate(item)
                for item in snapshot.monitoring.active_alerts
            ],
        ),
        site_hosts=[
            OperationalSiteHostResponse(
                hostname=issue.hostname,
                status=issue.status.value,
                failed_checks=issue.failed_checks,
                last_check_result=issue.last_check_result,
                last_checked_at=issue.last_checked_at,
                live_bindings=issue.live_bindings,
            )
            for issue in await request.app.state.site_host_verification.issues()
        ],
    )


@router.get(
    "/api/v1/admin/pilot/reports/daily",
    operation_id="getPilotDailyReport",
    response_model=PilotDailyReportResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["operations"],
)
async def pilot_daily_report(
    request: Request,
    response: Response,
) -> PilotDailyReportResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    require_system_admin(actor)
    report = await operations_service(request).daily_report(
        request_id=request_id(request),
    )
    transport = PilotDailyReportResponse(
        schema_version="leonaid.pilot.daily-report/v1",
        scope="technical-daily-check",
        generated_at=report.generated_at,
        release=report.release,
        technical_status=report.technical_status,
        dependencies=PilotDailyDependenciesResponse.model_validate(report.dependencies),
        monitoring=PilotDailyMonitoringResponse.model_validate(report.monitoring),
        outbox=OperationalStatusCountsResponse.model_validate(report.outbox),
        api=OperationalApiMetricsResponse.model_validate(report.api),
        stop_reasons=list(report.stop_reasons),
        next_step=report.next_step,
        checksum_sha256="0" * 64,
    )
    canonical_content = json.dumps(
        transport.model_dump(
            by_alias=True,
            exclude={"checksum_sha256"},
            mode="json",
        ),
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    checksum = hashlib.sha256(canonical_content).hexdigest()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Disposition"] = (
        f'inline; filename="leonaid-pilot-daily-'
        f'{local_day(report.generated_at).isoformat()}.json"'
    )
    response.headers["X-Content-SHA256"] = checksum
    return transport.model_copy(update={"checksum_sha256": checksum})


@router.post(
    "/api/v1/admin/support/probe",
    operation_id="runSupportProbe",
    response_model=ApiErrorResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["operations"],
)
async def run_support_probe(request: Request) -> ApiErrorResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    require_system_admin(actor)
    raise DependencyUnavailable(
        "support_probe_failed",
        (
            "Der kontrollierte Diagnosetest wurde wie vorgesehen abgebrochen. "
            "Den Support-Code kopieren und direkt darunter prüfen."
        ),
    )


@router.get(
    "/api/v1/admin/support/requests/{support_code}",
    operation_id="getSupportRequestDiagnostic",
    response_model=SupportRequestDiagnosticResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["operations"],
)
async def support_request_diagnostic(
    support_code: str,
    request: Request,
    response: Response,
) -> SupportRequestDiagnosticResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    require_system_admin(actor)
    diagnostic = request_diagnostics(request).find(support_code)
    if diagnostic is None:
        raise ResourceNotFound(
            "support_request_not_found",
            (
                "Zu diesem Support-Code gibt es im aktuellen Diagnosefenster "
                "keinen Eintrag. Den Code prüfen oder den Vorgang wiederholen."
            ),
        )
    outcome: Literal["successful", "rejected", "failed"]
    if diagnostic.status_code >= 500:
        outcome = "failed"
        impact = "Die Anfrage konnte nicht abgeschlossen werden."
        next_step = (
            "Betriebsstatus und Runbook zum genannten Fehlercode prüfen. "
            "Erst danach die betroffene Aktion wiederholen."
        )
    elif diagnostic.status_code >= 400:
        outcome = "rejected"
        impact = "Die Anfrage wurde kontrolliert abgelehnt."
        next_step = (
            "Berechtigung, Eingaben und Anmeldung prüfen. Es wurden keine "
            "fachlichen Daten aus dieser Anfrage angezeigt."
        )
    else:
        outcome = "successful"
        impact = "Die Anfrage wurde erfolgreich verarbeitet."
        next_step = "Es ist keine technische Maßnahme erforderlich."
    response.headers["Cache-Control"] = "no-store"
    return SupportRequestDiagnosticResponse(
        support_code=diagnostic.request_id,
        occurred_at=diagnostic.occurred_at,
        method=cast(
            Literal["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
            diagnostic.method,
        ),
        route=diagnostic.route,
        status_code=diagnostic.status_code,
        error_code=diagnostic.error_code,
        outcome=outcome,
        impact=impact,
        next_step=next_step,
        release=diagnostic.release,
    )


@router.get(
    "/metrics",
    include_in_schema=False,
    response_class=PlainTextResponse,
)
async def prometheus_metrics(request: Request) -> PlainTextResponse:
    snapshot = await operations_service(request).snapshot(
        request_id=request_id(request),
    )
    body = render_operations_metrics(
        snapshot,
        maintenance_mode=request.app.state.maintenance_flag_path.is_file(),
    )
    return PlainTextResponse(
        body,
        media_type="text/plain; version=0.0.4; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@router.post(
    "/api/v1/admin/operations/jobs/{event_id}/retry",
    operation_id="retryOperationalJob",
    response_model=OperationalJobRetryResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["operations"],
)
async def retry_operational_job(
    event_id: UUID,
    request: Request,
    response: Response,
) -> OperationalJobRetryResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    require_system_admin(actor)
    try:
        retried = await operations_service(request).retry(
            event_id=event_id,
            operator_user_id=actor.account.id,
            request_id=request_id(request),
        )
    except ValueError as error:
        raise Conflict(
            "outbox_job_not_retryable",
            str(error),
        ) from error
    response.headers["Cache-Control"] = "no-store"
    return OperationalJobRetryResponse(
        id=retried.id,
        status="pending",
        manual_retry_count=retried.manual_retry_count,
        request_id=request_id(request),
    )
