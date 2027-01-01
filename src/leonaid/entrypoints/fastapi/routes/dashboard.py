"""The dashboard of an action."""

from __future__ import annotations

from typing import cast
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request, Response

from leonaid.application.dashboard import (
    DashboardService,
    DashboardSnapshot,
    PipelineCounts,
)
from leonaid.entrypoints.fastapi.routes.common import (
    decimal_text,
    identity_service,
    session_token,
    unit_quantity_responses,
)
from leonaid.entrypoints.fastapi.schemas import (
    AUTHENTICATED_ERROR_RESPONSES,
    AcquirerDashboardResponse,
    CharityAdminDashboardResponse,
    DashboardCommitmentResponse,
    DashboardDeliveryResponse,
    DashboardDeliveryWindowResponse,
    DashboardDonationResponse,
    DashboardGoalResponse,
    DashboardInvoiceResponse,
    DashboardMetricDefinitionResponse,
    DashboardOrderValueWeekResponse,
    DashboardPipelineResponse,
    DashboardReminderResponse,
    DashboardResponse,
)
from leonaid.platform.base_paths import ADMIN_BASE, PWA_BASE

router = APIRouter()


def dashboard_service(request: Request) -> DashboardService:
    return cast(DashboardService, request.app.state.dashboard_service)


def dashboard_pipeline_response(
    counts: PipelineCounts,
) -> DashboardPipelineResponse:
    return DashboardPipelineResponse(
        open=counts.open,
        contacted=counts.contacted,
        committed=counts.committed,
        declined=counts.declined,
        handed_over=counts.handed_over,
        total=counts.total,
    )


def dashboard_response(snapshot: DashboardSnapshot) -> DashboardResponse:
    action = quote(str(snapshot.action_id), safe="")
    definitions: list[DashboardMetricDefinitionResponse] = []

    acquirer_response: AcquirerDashboardResponse | None = None
    if snapshot.acquirer is not None:
        acquirer = snapshot.acquirer
        definitions.extend(
            (
                DashboardMetricDefinitionResponse(
                    key="acquirer.pipeline",
                    label="Meine Pipeline",
                    description=(
                        "Alle Sponsor-Zuordnungen dieser Aktion, die dem "
                        "eigenen Konto zugeordnet sind."
                    ),
                    href=f"{PWA_BASE}sponsors?action={action}",
                ),
                DashboardMetricDefinitionResponse(
                    key="acquirer.reminders",
                    label="Meine Wiedervorlagen",
                    description=(
                        "Offene nächste Schritte nach lokalem Kalendertag; "
                        "übergebene Zuordnungen zählen nicht mit."
                    ),
                    href=f"{PWA_BASE}activities?view=contacts&action={action}",
                ),
                DashboardMetricDefinitionResponse(
                    key="acquirer.activities",
                    label="Meine Aktivitäten",
                    description=(
                        "Selbst dokumentierte Kontakte in dieser Charity-Aktion."
                    ),
                    href=f"{PWA_BASE}activities?view=contacts&action={action}",
                ),
            )
        )
        acquirer_response = AcquirerDashboardResponse(
            pipeline=dashboard_pipeline_response(acquirer.pipeline),
            reminders=DashboardReminderResponse(
                overdue=acquirer.reminders.overdue,
                today=acquirer.reminders.today,
                upcoming=acquirer.reminders.upcoming,
                unscheduled=acquirer.reminders.unscheduled,
                total=acquirer.reminders.total,
            ),
            activity_count=acquirer.activity_count,
        )

    admin_response: CharityAdminDashboardResponse | None = None
    if snapshot.charity_admin is not None:
        admin = snapshot.charity_admin
        definitions.extend(
            (
                DashboardMetricDefinitionResponse(
                    key="admin.pipeline",
                    label="Aktionsweite Pipeline",
                    description=(
                        "Alle Sponsor-Zuordnungen der Charity-Aktion, auch bei "
                        "mehrfach betreuten Sponsoren."
                    ),
                    href=f"{ADMIN_BASE}acquisition?action={action}",
                ),
                DashboardMetricDefinitionResponse(
                    key="admin.commitments",
                    label="Bestellungen",
                    description=(
                        "Alle nicht stornierten Bestellungen; Betrag und Mengen "
                        "verwenden die gespeicherten Bestellpositionen."
                    ),
                    href=f"{ADMIN_BASE}orders?action={action}&status=all",
                ),
                DashboardMetricDefinitionResponse(
                    key="admin.invoiced",
                    label="In Rechnung gestellt",
                    description=(
                        "Summe ausgestellter, versendeter und bezahlter "
                        "Rechnungen; Stornos zählen nicht mit."
                    ),
                    href=f"{ADMIN_BASE}invoices?action={action}&status=all",
                ),
                DashboardMetricDefinitionResponse(
                    key="admin.open_receivables",
                    label="Offene Posten",
                    description=(
                        "Offener Restbetrag aller Rechnungen: Bruttobetrag "
                        "abzüglich erfasster Zahlungseingänge. Bezahlte, "
                        "überzahlte und stornierte Rechnungen zählen nicht mit."
                    ),
                    href=f"{ADMIN_BASE}invoices?action={action}&status=open",
                ),
                DashboardMetricDefinitionResponse(
                    key="admin.overdue",
                    label="Überfällige Rechnungen",
                    description=(
                        "Rechnungen mit Restbetrag, deren Fälligkeitstag nach "
                        "Kalendertag des Clubs vorbei ist; Summe der Restbeträge."
                    ),
                    href=f"{ADMIN_BASE}invoices?action={action}&view=overdue",
                ),
                DashboardMetricDefinitionResponse(
                    key="admin.delivery_failed",
                    label="Versand fehlgeschlagen",
                    description=(
                        "Nicht stornierte Rechnungen, deren letzter Versand "
                        "endgültig gescheitert ist."
                    ),
                    href=f"{ADMIN_BASE}invoices?action={action}&view=all&f.sent=failed",
                ),
                DashboardMetricDefinitionResponse(
                    key="admin.to_invoice",
                    label="Rechnung erstellen",
                    description="Bestätigte Bestellungen, noch ohne Rechnung.",
                    href=f"{ADMIN_BASE}orders?action={action}&view=all&f.status=confirmed",
                ),
                DashboardMetricDefinitionResponse(
                    key="admin.order_value_weeks",
                    label="Bestellwert pro Woche",
                    description=(
                        "Summe der nicht stornierten Bestellungen nach "
                        "Eingangswoche (Montag bis Sonntag, Zeit des Clubs)."
                    ),
                    href=f"{ADMIN_BASE}orders?action={action}&view=all",
                ),
                DashboardMetricDefinitionResponse(
                    key="admin.delivery",
                    label="Lieferfenster",
                    description=(
                        "Lieferfenster ab heute und die verbindlichen "
                        "Bestellungen darin (ohne Entwürfe und Stornos)."
                    ),
                    href=f"{ADMIN_BASE}delivery?action={action}",
                ),
            )
        )
        admin_response = CharityAdminDashboardResponse(
            pipeline=dashboard_pipeline_response(admin.pipeline),
            commitments=DashboardCommitmentResponse(
                draft=admin.commitments.draft,
                review_ready=admin.commitments.review_ready,
                confirmed=admin.commitments.confirmed,
                invoiced=admin.commitments.invoiced,
                cancelled=admin.commitments.cancelled,
                total=admin.commitments.total,
                active_total=admin.commitments.active_total,
                active_total_minor=admin.commitments.active_total_minor,
                total_boxes=admin.commitments.total_boxes,
                total_pieces=admin.commitments.total_pieces,
                quantities=unit_quantity_responses(admin.commitments.quantities),
                currency=snapshot.currency,
            ),
            invoices=DashboardInvoiceResponse(
                issued=admin.invoices.issued,
                sent=admin.invoices.sent,
                open=admin.invoices.open,
                paid=admin.invoices.paid,
                cancelled=admin.invoices.cancelled,
                total=admin.invoices.total,
                invoiced_amount_minor=admin.invoices.invoiced_amount_minor,
                open_amount_minor=admin.invoices.open_amount_minor,
                overdue=admin.invoices.overdue,
                overdue_amount_minor=admin.invoices.overdue_amount_minor,
                delivery_failed=admin.invoices.delivery_failed,
                currency=snapshot.currency,
            ),
            order_value_weeks=[
                DashboardOrderValueWeekResponse(
                    week_start=week.week_start,
                    iso_week=week.iso_week,
                    total_minor=week.total_minor,
                )
                for week in admin.order_value_weeks
            ],
            delivery=DashboardDeliveryResponse(
                enabled=admin.delivery.enabled,
                windows=[
                    DashboardDeliveryWindowResponse(
                        id=window.id,
                        starts_at=window.starts_at,
                        ends_at=window.ends_at,
                        commitments=window.commitments,
                        quantities=unit_quantity_responses(window.quantities),
                        fully_booked=window.fully_booked,
                    )
                    for window in admin.delivery.windows
                ],
            ),
            donations=DashboardDonationResponse(
                enabled=admin.donations.enabled,
                pledged=admin.donations.pledged,
                paid=admin.donations.paid,
                received_minor=admin.donations.received_minor,
                pledged_open_minor=admin.donations.pledged_open_minor,
                currency=admin.donations.currency,
            ),
        )

    return DashboardResponse(
        action_id=snapshot.action_id,
        action_name=snapshot.action_name,
        beneficiaries=list(snapshot.beneficiaries),
        goal=DashboardGoalResponse(
            configured=snapshot.goal.configured,
            actual_value=decimal_text(snapshot.goal.actual_value),
            target_value=(
                decimal_text(snapshot.goal.target_value)
                if snapshot.goal.target_value is not None
                else None
            ),
            unit=snapshot.goal.unit,
            currency=snapshot.goal.currency,
            progress_basis_points=snapshot.goal.progress_basis_points,
        ),
        acquirer=acquirer_response,
        charity_admin=admin_response,
        metric_definitions=definitions,
        generated_at=snapshot.generated_at,
    )


@router.get(
    "/api/v1/actions/{action_id}/dashboard",
    operation_id="getActionDashboard",
    response_model=DashboardResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["dashboard"],
)
async def get_action_dashboard(
    action_id: UUID,
    request: Request,
    response: Response,
) -> DashboardResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    snapshot = await dashboard_service(request).get(actor, action_id)
    response.headers["Cache-Control"] = "private, no-store"
    return dashboard_response(snapshot)
