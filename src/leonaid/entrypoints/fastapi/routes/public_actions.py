"""Public action pages, legal texts and the public order form."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Literal, cast

from fastapi import APIRouter, Request, Response, status

from leonaid.application.actions import PublicActionRoute, PublicActionRouteKind
from leonaid.application.commitments import CommitmentLineDraft
from leonaid.application.delivery import DeliveryService
from leonaid.application.errors import DependencyUnavailable
from leonaid.application.links import LinkBuilder
from leonaid.application.public_orders import (
    PublicOrderDraft,
    PublicOrderPartyDraft,
    PublicOrderResult,
    PublicOrderService,
    PublicOrderTokenCodec,
    public_order_fingerprint,
)
from leonaid.application.site_hosts import CampaignHostUrls
from leonaid.domain.action_templates import OfferingUnit
from leonaid.domain.actions import ActionCapability, CharityAction
from leonaid.domain.commitments import (
    DeliveryRecipientSnapshot,
    InvoiceRecipientSnapshot,
)
from leonaid.domain.delivery import DeliveryConfiguration, DeliveryContactSnapshot
from leonaid.domain.legal_configuration import (
    LegalConfigurationDraft,
    LegalConfigurationVersion,
)
from leonaid.entrypoints.fastapi.routes.common import (
    action_service,
    decimal_text,
    delivery_configuration_response,
    legal_configuration_service,
    request_id,
)
from leonaid.entrypoints.fastapi.schemas import (
    ActionGoalResponse,
    ApiErrorResponse,
    BeneficiaryResponse,
    CreatePublicOrderRequest,
    ERROR_RESPONSES,
    PublicActionRouteResponse,
    PublicCampaignListItemResponse,
    PublicCampaignListResponse,
    PublicCampaignRouteResponse,
    PublicCharityActionResponse,
    PublicLegalNoticeResponse,
    PublicLegalProviderResponse,
    PublicOfferingResponse,
    PublicOrderFormResponse,
    PublicOrderQuantityResponse,
    PublicOrderResultResponse,
    PublicPrivacyPolicyContentResponse,
    PublicPrivacyPolicyResponse,
)

router = APIRouter()

# Leave time for cancellation/transaction cleanup before Astro's 12-second
# transport timeout. This includes pool/lock and CRM admission waits, not just
# individual upstream HTTP requests. It is not a body-ingress timeout.
PUBLIC_ORDER_PROCESSING_TIMEOUT_SECONDS = 8.0


def public_order_tokens(request: Request) -> PublicOrderTokenCodec:
    return cast(PublicOrderTokenCodec, request.app.state.public_order_tokens)


def public_order_service(request: Request) -> PublicOrderService:
    service = cast(
        PublicOrderService | None,
        request.app.state.public_order_service,
    )
    if service is None:
        raise DependencyUnavailable(
            "public_order_crm_unavailable",
            "Das Bestellformular ist vorübergehend nicht verfügbar.",
        )
    return service


async def campaign_host_url(
    request: Request, action: CharityAction | None, archive_slug: str | None
) -> str | None:
    """The action's canonical URL on a campaign host, or None (§7.7.3)."""
    directory = cast(CampaignHostUrls, request.app.state.site_directory)
    if action is not None:
        return (await directory.campaign_host_urls([action.id])).get(action.id)
    if archive_slug:
        return await directory.campaign_host_url_for_slug(archive_slug)
    return None


def public_action_route_response(
    route: PublicActionRoute,
    *,
    access_token: str | None = None,
    legal_configuration: LegalConfigurationVersion | None = None,
    delivery: DeliveryConfiguration | None = None,
) -> PublicActionRouteResponse:
    if route.route_kind.value not in {"alias", "archive"}:
        raise ValueError(
            "Dieser öffentliche Routentyp benötigt einen eigenen Transportvertrag."
        )
    action = route.action
    submissions_allowed = route.submissions_allowed and legal_configuration is not None
    return PublicActionRouteResponse(
        route_kind="alias" if route.route_kind.value == "alias" else "archive",
        route_value=route.route_value,
        route_path=route.route_path,
        canonical_path=route.canonical_path,
        redirect_path=route.redirect_path,
        availability=route.availability.value,
        submissions_allowed=submissions_allowed,
        action=(
            PublicCharityActionResponse(
                id=action.id,
                carrier_name=action.carrier_name,
                name=action.name,
                purpose=action.purpose,
                starts_on=action.starts_on,
                ends_on=action.ends_on,
                archive_slug=action.archive_slug,
                beneficiaries=[
                    BeneficiaryResponse(
                        id=item.id,
                        organization_name=item.organization_name,
                        public_description=item.public_description,
                        sort_order=item.sort_order,
                    )
                    for item in action.beneficiaries
                ],
                goal=ActionGoalResponse(
                    goal_value=(
                        decimal_text(action.goal.goal_value)
                        if action.goal.goal_value is not None
                        else None
                    ),
                    actual_value=decimal_text(action.goal.actual_value),
                    unit=action.goal.unit,
                    currency=action.goal.currency,
                ),
                offerings=[
                    PublicOfferingResponse(
                        id=item.id,
                        code=item.definition.code,
                        name=item.definition.name,
                        unit=item.definition.unit.value,
                        pieces_per_unit=item.definition.pieces_per_unit,
                        unit_price_minor=item.definition.unit_price_minor,
                        currency=item.definition.currency,
                        available_until=item.available_until,
                        donation_share_minor=item.definition.donation_share_minor,
                    )
                    for item in route.offerings
                ],
                order_form=(
                    PublicOrderFormResponse(
                        delivery_configuration=delivery_configuration_response(
                            delivery, available_only=True
                        )
                        if delivery
                        else None,
                        form_key=route.order_form.configuration.form_key,
                        title=route.order_form.configuration.title,
                        introduction=route.order_form.configuration.introduction,
                        submit_label=route.order_form.configuration.submit_label,
                        require_company_name=(
                            route.order_form.configuration.require_company_name
                        ),
                        require_contact_name=(
                            route.order_form.configuration.require_contact_name
                        ),
                        require_email=route.order_form.configuration.require_email,
                        require_phone=route.order_form.configuration.require_phone,
                        # Delivery data is only collected for delivery actions.
                        require_delivery_address=(
                            route.order_form.configuration.require_delivery_address
                            and ActionCapability.DELIVERY in action.capabilities
                        ),
                        require_billing_address=(
                            route.order_form.configuration.require_billing_address
                        ),
                        allow_message=route.order_form.configuration.allow_message,
                        newsletter_consent_text=(
                            route.order_form.configuration.newsletter_consent_text
                        ),
                        photo_consent_text=(
                            route.order_form.configuration.photo_consent_text
                        ),
                        withdrawal_notice=(
                            route.order_form.configuration.withdrawal_notice
                        ),
                        donation_receiving_body=(
                            legal_configuration.configuration.donations.legal_name
                            if route.order_form.configuration.allow_donation
                            and ActionCapability.DONATIONS in action.capabilities
                            and legal_configuration.configuration.donations is not None
                            else None
                        ),
                        access_token=access_token,
                        privacy_notice_version=(
                            legal_configuration.configuration.consent_text_version
                        ),
                        privacy_notice_text=(
                            legal_configuration.configuration.public_order_notice_text
                        ),
                        legal_basis=(
                            legal_configuration.configuration.public_order_legal_basis
                        ),
                        privacy_contact_email=(
                            legal_configuration.configuration.privacy_contact_email
                        ),
                    )
                    if (
                        route.order_form is not None
                        and access_token is not None
                        and legal_configuration is not None
                    )
                    else None
                ),
                capabilities=sorted(item.value for item in action.capabilities),
                presentation_theme=action.presentation_theme,
            )
            if action is not None
            else None
        ),
    )


def public_legal_provider(
    configuration: LegalConfigurationDraft,
) -> PublicLegalProviderResponse:
    """The Impressum facts of a configuration; nothing tax-, bank- or audit-related."""
    issuer = configuration.issuer
    return PublicLegalProviderResponse(
        legal_name=issuer.legal_name,
        street_line_1=issuer.street_line_1,
        postal_code=issuer.postal_code,
        city=issuer.city,
        country_code=issuer.country_code,
        email=configuration.imprint_contact_email(),
        phone=configuration.imprint_phone,
        representatives=configuration.imprint_representatives,
        register_court=configuration.imprint_register_court,
        register_number=configuration.imprint_register_number,
        register_label=configuration.register_label(),
        vat_id=configuration.imprint_vat_id,
        content_responsible_name=configuration.imprint_content_responsible_name,
        content_responsible_address=(configuration.imprint_content_responsible_address),
    )


@router.get(
    "/api/v1/public/legal-notice",
    operation_id="getPublicLegalNotice",
    response_model=PublicLegalNoticeResponse,
    responses=ERROR_RESPONSES,
    tags=["public-actions"],
)
async def get_public_legal_notice(
    request: Request,
    response: Response,
) -> PublicLegalNoticeResponse:
    """Impressum provider of the installation (one per club, all hosts).

    Only the Impressum facts (§ 5 DDG, § 18 Abs. 2 MStV) leave the active
    legal configuration; the invoice tax identifier, bank and evidence data
    stay internal.
    """
    configuration = await legal_configuration_service(request).active_configuration()
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    if configuration is None:
        return PublicLegalNoticeResponse(provider=None)
    return PublicLegalNoticeResponse(
        provider=public_legal_provider(configuration.configuration)
    )


@router.get(
    "/api/v1/public/privacy-policy",
    operation_id="getPublicPrivacyPolicy",
    response_model=PublicPrivacyPolicyResponse,
    responses=ERROR_RESPONSES,
    tags=["public-actions"],
)
async def get_public_privacy_policy(
    request: Request,
    response: Response,
) -> PublicPrivacyPolicyResponse:
    """Privacy page of the installation (/datenschutz, one per club, all hosts)."""
    configuration = await legal_configuration_service(request).active_configuration()
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    if configuration is None:
        return PublicPrivacyPolicyResponse(policy=None)
    values = configuration.configuration
    return PublicPrivacyPolicyResponse(
        policy=PublicPrivacyPolicyContentResponse(
            version=configuration.version,
            controller=public_legal_provider(values),
            privacy_contact_email=values.privacy_contact_email,
            policy_text=values.privacy_policy_text,
            member_notice_text=values.member_privacy_notice_text,
            order_notice_text=values.public_order_notice_text,
            order_legal_basis=values.public_order_legal_basis,
        )
    )


@router.get(
    "/api/v1/public/actions/alias/{public_alias}",
    operation_id="resolvePublicActionAlias",
    response_model=PublicActionRouteResponse,
    responses=ERROR_RESPONSES,
    tags=["public-actions"],
)
async def resolve_public_action_alias(
    public_alias: str,
    request: Request,
    response: Response,
) -> PublicActionRouteResponse:
    route = await action_service(request).resolve_public_alias(public_alias)
    legal_configuration = (
        await legal_configuration_service(request).active_configuration()
        if route.submissions_allowed
        else None
    )
    submissions_allowed = route.submissions_allowed and legal_configuration is not None
    response.headers["Cache-Control"] = (
        "private, no-store"
        if submissions_allowed
        else "public, max-age=15, stale-while-revalidate=30"
    )
    access_token = (
        public_order_tokens(request).issue(route.action.id, route.route_value)
        if submissions_allowed and route.action is not None
        else None
    )
    payload = public_action_route_response(
        route,
        access_token=access_token,
        legal_configuration=legal_configuration,
        delivery=await cast(
            DeliveryService, request.app.state.delivery_service
        ).for_published_order_form(route.action.id)
        if submissions_allowed and route.action is not None
        else None,
    )
    payload.campaign_host_url = await campaign_host_url(request, route.action, None)
    return payload


@router.get(
    "/api/v1/public/actions/archive/{archive_slug}",
    operation_id="resolvePublicActionArchive",
    response_model=PublicActionRouteResponse,
    responses=ERROR_RESPONSES,
    tags=["public-actions"],
)
async def resolve_public_action_archive(
    archive_slug: str,
    request: Request,
    response: Response,
) -> PublicActionRouteResponse:
    route = await action_service(request).resolve_public_archive(archive_slug)
    response.headers["Cache-Control"] = (
        "public, max-age=300, stale-while-revalidate=3600"
    )
    payload = public_action_route_response(route)
    payload.campaign_host_url = await campaign_host_url(request, route.action, None)
    return payload


@router.get(
    "/api/v1/public/campaigns",
    operation_id="listPublicCampaigns",
    response_model=PublicCampaignListResponse,
    responses=ERROR_RESPONSES,
    tags=["public-actions"],
)
async def list_public_campaigns(
    request: Request,
    response: Response,
    availability: Literal["active"] = "active",
) -> PublicCampaignListResponse:
    """Active campaigns for the home page of the public host (§6.5)."""
    listings = await action_service(request).list_active_public_campaigns()
    links = cast(LinkBuilder, request.app.state.links)
    hosted = await cast(
        CampaignHostUrls, request.app.state.site_directory
    ).campaign_host_urls(listing.action.id for listing in listings)
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=120"
    return PublicCampaignListResponse(
        items=[
            PublicCampaignListItemResponse(
                archive_slug=listing.action.archive_slug,
                name=listing.action.name,
                purpose=listing.action.purpose,
                carrier_name=listing.action.carrier_name,
                presentation_theme=listing.action.presentation_theme,
                starts_on=listing.action.starts_on,
                ends_on=listing.action.ends_on,
                canonical_path=listing.canonical_path,
                canonical_url=hosted.get(listing.action.id)
                or links.site_url(listing.canonical_path),
            )
            for listing in listings
        ]
    )


@router.get(
    "/api/v1/public/actions/campaign/{archive_slug}",
    operation_id="resolvePublicCampaign",
    response_model=PublicCampaignRouteResponse,
    responses=ERROR_RESPONSES,
    tags=["public-actions"],
)
async def resolve_public_campaign(
    archive_slug: str,
    request: Request,
    response: Response,
) -> PublicCampaignRouteResponse:
    route = await action_service(request).resolve_public_campaign(archive_slug)
    legal = (
        await legal_configuration_service(request).active_configuration()
        if route.submissions_allowed
        else None
    )
    response.headers["Cache-Control"] = "no-store"
    token = (
        public_order_tokens(request).issue(route.action.id, route.order_alias)
        if legal is not None
        and route.action is not None
        and route.order_alias is not None
        else None
    )
    # Reuse only the established field/legal serialization, not alias lookup
    # or its cache policy. The dedicated transport keeps slug and order alias
    # separate so the stable URL cannot silently retarget an order to a new year.
    payload = public_action_route_response(
        replace(route, route_kind=PublicActionRouteKind.ALIAS),
        access_token=token,
        legal_configuration=legal,
        delivery=await cast(
            DeliveryService, request.app.state.delivery_service
        ).for_published_order_form(route.action.id)
        if token is not None and route.action is not None
        else None,
    )
    return PublicCampaignRouteResponse(
        **payload.model_dump(
            exclude={"route_kind", "redirect_path", "campaign_host_url"}
        ),
        order_alias=route.order_alias if payload.submissions_allowed else None,
        campaign_host_url=await campaign_host_url(
            request, route.action, archive_slug.strip()
        ),
    )


def public_order_draft(body: CreatePublicOrderRequest) -> PublicOrderDraft:
    return PublicOrderDraft(
        delivery_window_id=body.delivery_window_id,
        delivery_contact=DeliveryContactSnapshot(**body.delivery_contact.model_dump())
        if body.delivery_contact
        else None,
        party=PublicOrderPartyDraft(
            company_name=body.party.company_name,
            given_name=body.party.given_name,
            family_name=body.party.family_name,
            email=body.party.email,
            phone=body.party.phone,
        ),
        delivery_recipient=(
            DeliveryRecipientSnapshot(
                recipient_name=body.delivery_recipient.recipient_name,
                street_line_1=body.delivery_recipient.street_line_1,
                postal_code=body.delivery_recipient.postal_code,
                city=body.delivery_recipient.city,
                country_code=body.delivery_recipient.country_code,
            )
            if body.delivery_recipient is not None
            else None
        ),
        invoice_recipient=InvoiceRecipientSnapshot(
            recipient_name=body.invoice_recipient.recipient_name,
            street_line_1=body.invoice_recipient.street_line_1,
            postal_code=body.invoice_recipient.postal_code,
            city=body.invoice_recipient.city,
            country_code=body.invoice_recipient.country_code,
            email=body.invoice_recipient.email.casefold(),
        ),
        lines=tuple(
            CommitmentLineDraft(
                offering_id=line.offering_id,
                quantity=line.quantity,
                unit=OfferingUnit(line.unit),
                quoted_unit_price_minor=line.quoted_unit_price_minor,
            )
            for line in body.lines
        ),
        message=body.message,
        privacy_acknowledged=body.privacy_acknowledged,
        privacy_notice_version=body.privacy_notice_version,
        website=body.website,
        donation_amount_minor=body.donation_amount_minor,
        newsletter_consent=body.newsletter_consent,
        photo_consent=body.photo_consent,
    )


def public_order_result_response(
    result: PublicOrderResult,
) -> PublicOrderResultResponse:
    reference = result.commitment.public_reference
    if reference is None:
        raise RuntimeError("Public order has no reference.")
    return PublicOrderResultResponse(
        commitment_id=result.commitment.id,
        public_reference=reference,
        status="review_ready",
        total_minor=result.commitment.total.amount_minor,
        currency=result.commitment.total.currency,
        total_boxes=result.commitment.total_boxes,
        total_pieces=result.commitment.total_pieces,
        quantities=[
            PublicOrderQuantityResponse(
                unit=line.unit_snapshot.value,
                quantity=line.quantity,
                pieces_per_unit=line.pieces_per_unit_snapshot,
            )
            for line in sorted(
                result.commitment.lines,
                key=lambda line: (
                    line.unit_snapshot.value,
                    line.pieces_per_unit_snapshot or 0,
                    str(line.offering_id),
                ),
            )
        ],
        crm_outcome=result.crm_outcome.value,
        replayed=result.replayed,
    )


@router.post(
    "/api/v1/public/actions/{public_alias}/orders",
    operation_id="createPublicOrder",
    response_model=PublicOrderResultResponse,
    responses={
        **ERROR_RESPONSES,
        403: {
            "model": ApiErrorResponse,
            "description": "Das signierte Formular ist ungültig oder abgelaufen.",
        },
        409: {
            "model": ApiErrorResponse,
            "description": "Aktionsstand, Preis oder Idempotenz kollidieren.",
        },
        429: {
            "model": ApiErrorResponse,
            "description": "Zu viele öffentliche Übermittlungsversuche.",
        },
    },
    status_code=status.HTTP_201_CREATED,
    tags=["public-actions"],
)
async def create_public_order(
    public_alias: str,
    body: CreatePublicOrderRequest,
    request: Request,
    response: Response,
) -> PublicOrderResultResponse:
    secret = cast(str, request.app.state.public_order_fingerprint_secret)
    try:
        async with asyncio.timeout(PUBLIC_ORDER_PROCESSING_TIMEOUT_SECONDS):
            result = await public_order_service(request).submit(
                public_alias,
                access_token=body.access_token,
                command_id=body.command_id,
                draft=public_order_draft(body),
                fingerprint_hash=public_order_fingerprint(
                    secret,
                    forwarded_for=request.headers.get("x-forwarded-for"),
                    client_host=request.client.host
                    if request.client is not None
                    else None,
                    user_agent=request.headers.get("user-agent"),
                ),
                request_id=request_id(request),
            )
    except TimeoutError:
        # CRM writes may already have completed. Do not claim that nothing was
        # saved: keep the same command identity for deterministic recovery.
        raise DependencyUnavailable(
            "public_order_processing_timeout",
            "Die Verarbeitung dauert gerade zu lange. Bitte senden Sie dieselbe "
            "Bestellung erneut, ohne die Seite neu zu laden.",
        ) from None
    response.headers["Cache-Control"] = "no-store"
    if result.replayed:
        response.status_code = status.HTTP_200_OK
    return public_order_result_response(result)
