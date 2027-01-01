"""Charity actions: templates, details, configuration, life cycle."""

from __future__ import annotations

from datetime import datetime, time, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Request, Response, status

from leonaid.application.actions import (
    BeneficiaryDraft,
    CopyActionDraft,
    CreateActionDraft,
    CreateActionFromTemplateDraft,
    OfferingDraft,
    UpdateActionDetailsDraft,
)
from leonaid.domain.action_templates import (
    ActionConfiguration,
    ActionTemplate,
    ActionTemplateKey,
    OfferingStatus,
    OfferingUnit,
)
from leonaid.domain.actions import (
    ALLOWED_ACTION_TRANSITIONS,
    ActionCapability,
    ActionGoal,
    ActionManagementState,
    CharityAction,
    CharityActionStatus,
)
from leonaid.domain.buyer_mails import BuyerMailConfiguration
from leonaid.domain.errors import DomainInvariantError
from leonaid.entrypoints.fastapi.routes.common import (
    action_service,
    buyer_mail_service,
    decimal_text,
    identity_service,
    request_id,
    session_token,
)
from leonaid.entrypoints.fastapi.schemas import (
    ACTION_CREATE_CONFLICT_RESPONSES,
    AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    AUTHENTICATED_ERROR_RESPONSES,
    ActionGoalRequest,
    ActionGoalResponse,
    ActionManagementResponse,
    ActionTemplateListResponse,
    ActionTemplateSnapshotResponse,
    ActionTemplateSummaryResponse,
    AdministratorOptionResponse,
    BeneficiaryDraftRequest,
    BeneficiaryResponse,
    BuyerMailConfigurationRequest,
    BuyerMailConfigurationResponse,
    CharityActionConfigurationResponse,
    CharityActionListResponse,
    CharityActionResponse,
    CharityActionSummaryResponse,
    ConfiguredOfferingResponse,
    CopyCharityActionRequest,
    CreateActionFromTemplateRequest,
    CreateCharityActionRequest,
    OrderFormConfigurationResponse,
    ReplaceOfferingsRequest,
    SetActionBeneficiariesRequest,
    SetActionCapabilitiesRequest,
    SetActionGoalRequest,
    SetActionPublicationRequest,
    SetOrderFormDonationRequest,
    SetOrderFormOptionsRequest,
    SetOrderFormStatusRequest,
    SetResponsibleAdministratorsRequest,
    TransitionCharityActionRequest,
    UpdateActionDetailsRequest,
)

router = APIRouter()


def charity_action_response(action: CharityAction) -> CharityActionResponse:
    return CharityActionResponse(
        is_published=action.is_published_at(datetime.now(timezone.utc)),
        id=action.id,
        carrier_name=action.carrier_name,
        name=action.name,
        purpose=action.purpose,
        status=action.status.value,
        starts_on=action.starts_on,
        ends_on=action.ends_on,
        publication_starts_at=(
            action.publication_window.starts_at
            if action.publication_window is not None
            else None
        ),
        publication_ends_at=(
            action.publication_window.ends_at
            if action.publication_window is not None
            else None
        ),
        archive_slug=action.archive_slug,
        revision=action.revision,
        capabilities=sorted(
            (item.value for item in action.capabilities),
        ),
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
        presentation_theme=action.presentation_theme,
    )


def action_management_response(
    state: ActionManagementState,
) -> ActionManagementResponse:
    return ActionManagementResponse(
        action=charity_action_response(state.action),
        public_alias=(
            state.public_alias.value if state.public_alias is not None else None
        ),
        administrator_options=[
            AdministratorOptionResponse(
                user_id=item.user_id,
                display_name=item.display_name,
                email=item.email,
                is_available=item.is_available,
                is_responsible=item.is_responsible,
            )
            for item in state.administrator_options
        ],
        allowed_transitions=[
            item.value
            for item in sorted(
                ALLOWED_ACTION_TRANSITIONS[state.action.status],
                key=lambda value: value.value,
            )
        ],
    )


def action_template_summary_response(
    template: ActionTemplate,
) -> ActionTemplateSummaryResponse:
    return ActionTemplateSummaryResponse(
        key=template.key.value,
        version=template.version,
        display_name=template.display_name,
        description=template.description,
        capabilities=sorted(item.value for item in template.capabilities),
        offering_count=len(template.offerings),
        has_order_form=template.order_form is not None,
        presentation_theme=template.presentation_theme,
    )


def charity_action_configuration_response(
    action: CharityAction,
    configuration: ActionConfiguration,
) -> CharityActionConfigurationResponse:
    snapshot = configuration.snapshot
    return CharityActionConfigurationResponse(
        action=charity_action_response(action),
        template=ActionTemplateSnapshotResponse(
            key=snapshot.template_key.value,
            version=snapshot.template_version,
            display_name=snapshot.display_name,
            copied_from_action_id=snapshot.copied_from_action_id,
        ),
        offerings=[
            ConfiguredOfferingResponse(
                id=item.id,
                code=item.definition.code,
                name=item.definition.name,
                status=item.definition.status.value,
                unit=item.definition.unit.value,
                allowed_quantity_units=sorted(
                    value.value for value in item.allowed_quantity_units
                ),
                pieces_per_unit=item.definition.pieces_per_unit,
                unit_price_minor=item.definition.unit_price_minor,
                currency=item.definition.currency,
                donation_share_minor=item.definition.donation_share_minor,
                available_from=item.available_from,
                available_until=item.available_until,
            )
            for item in configuration.offerings
        ],
        order_form=(
            OrderFormConfigurationResponse(
                id=configuration.order_form.id,
                form_key=configuration.order_form.configuration.form_key,
                title=configuration.order_form.configuration.title,
                introduction=(configuration.order_form.configuration.introduction),
                submit_label=configuration.order_form.configuration.submit_label,
                require_company_name=(
                    configuration.order_form.configuration.require_company_name
                ),
                require_contact_name=(
                    configuration.order_form.configuration.require_contact_name
                ),
                require_email=(configuration.order_form.configuration.require_email),
                require_phone=(configuration.order_form.configuration.require_phone),
                require_delivery_address=(
                    configuration.order_form.configuration.require_delivery_address
                ),
                require_billing_address=(
                    configuration.order_form.configuration.require_billing_address
                ),
                allow_message=(configuration.order_form.configuration.allow_message),
                allow_donation=(configuration.order_form.configuration.allow_donation),
                active=configuration.order_form.status is OfferingStatus.ACTIVE,
                newsletter_consent_text=(
                    configuration.order_form.configuration.newsletter_consent_text
                ),
                photo_consent_text=(
                    configuration.order_form.configuration.photo_consent_text
                ),
                withdrawal_notice=(
                    configuration.order_form.configuration.withdrawal_notice
                ),
            )
            if configuration.order_form is not None
            else None
        ),
    )


def goal_from_request(body: ActionGoalRequest) -> ActionGoal:
    return ActionGoal(
        goal_value=Decimal(body.goal_value) if body.goal_value is not None else None,
        actual_value=Decimal(body.actual_value),
        unit=body.unit.strip() if body.unit is not None else None,
        currency=body.currency,
    )


def beneficiary_drafts(
    values: list[BeneficiaryDraftRequest],
) -> tuple[BeneficiaryDraft, ...]:
    return tuple(
        BeneficiaryDraft(
            organization_name=item.organization_name,
            public_description=item.public_description,
        )
        for item in values
    )


@router.get(
    "/api/v1/action-templates",
    operation_id="listActionTemplates",
    response_model=ActionTemplateListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def list_action_templates(
    request: Request,
    response: Response,
) -> ActionTemplateListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    templates = await action_service(request).list_templates(actor)
    response.headers["Cache-Control"] = "no-store"
    return ActionTemplateListResponse(
        items=[action_template_summary_response(item) for item in templates]
    )


@router.post(
    "/api/v1/actions/from-template",
    operation_id="createCharityActionFromTemplate",
    response_model=CharityActionConfigurationResponse,
    responses=ACTION_CREATE_CONFLICT_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["actions"],
)
async def create_charity_action_from_template(
    request: Request,
    body: CreateActionFromTemplateRequest,
    response: Response,
) -> CharityActionConfigurationResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action, configuration = await action_service(request).create_from_template(
        actor,
        CreateActionFromTemplateDraft(
            template_key=ActionTemplateKey(body.template_key),
            template_version=body.template_version,
            carrier_name=body.carrier_name,
            name=body.name,
            purpose=body.purpose,
            starts_on=body.starts_on,
            ends_on=body.ends_on,
            archive_slug=body.archive_slug,
            beneficiaries=beneficiary_drafts(body.beneficiaries),
            goal=goal_from_request(body.goal),
        ),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"/api/v1/actions/{action.id}/configuration"
    return charity_action_configuration_response(action, configuration)


@router.get(
    "/api/v1/actions",
    operation_id="listCharityActions",
    response_model=CharityActionListResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def list_charity_actions(
    request: Request,
    response: Response,
) -> CharityActionListResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    summaries = await action_service(request).list_managed(actor)
    response.headers["Cache-Control"] = "no-store"
    return CharityActionListResponse(
        items=[
            CharityActionSummaryResponse(
                id=item.id,
                name=item.name,
                status=item.status.value,
                starts_on=item.starts_on,
                ends_on=item.ends_on,
                template_name=item.template_name,
                lead_names=list(item.lead_names),
                goal=ActionGoalResponse(
                    goal_value=(
                        decimal_text(item.goal.goal_value)
                        if item.goal.goal_value is not None
                        else None
                    ),
                    actual_value=decimal_text(item.goal.actual_value),
                    unit=item.goal.unit,
                    currency=item.goal.currency,
                ),
            )
            for item in summaries
        ]
    )


@router.post(
    "/api/v1/actions",
    operation_id="createCharityAction",
    response_model=CharityActionResponse,
    responses=ACTION_CREATE_CONFLICT_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["actions"],
)
async def create_charity_action(
    request: Request,
    body: CreateCharityActionRequest,
    response: Response,
) -> CharityActionResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action = await action_service(request).create(
        actor,
        CreateActionDraft(
            carrier_name=body.carrier_name,
            name=body.name,
            purpose=body.purpose,
            starts_on=body.starts_on,
            ends_on=body.ends_on,
            archive_slug=body.archive_slug,
            capabilities=tuple(ActionCapability(item) for item in body.capabilities),
            beneficiaries=beneficiary_drafts(body.beneficiaries),
            goal=goal_from_request(body.goal),
        ),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"/api/v1/actions/{action.id}"
    return charity_action_response(action)


@router.get(
    "/api/v1/actions/{action_id}",
    operation_id="getCharityAction",
    response_model=CharityActionResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def get_charity_action(
    action_id: UUID,
    request: Request,
    response: Response,
) -> CharityActionResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    action = await action_service(request).get(actor, action_id)
    response.headers["Cache-Control"] = "no-store"
    return charity_action_response(action)


@router.get(
    "/api/v1/actions/{action_id}/management",
    operation_id="getCharityActionManagement",
    response_model=ActionManagementResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def get_charity_action_management(
    action_id: UUID,
    request: Request,
    response: Response,
) -> ActionManagementResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    state = await action_service(request).get_management(actor, action_id)
    response.headers["Cache-Control"] = "no-store"
    return action_management_response(state)


@router.put(
    "/api/v1/actions/{action_id}/details",
    operation_id="setCharityActionDetails",
    response_model=CharityActionResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_charity_action_details(
    action_id: UUID,
    request: Request,
    body: UpdateActionDetailsRequest,
    response: Response,
) -> CharityActionResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action = await action_service(request).set_details(
        actor,
        action_id,
        UpdateActionDetailsDraft(
            carrier_name=body.carrier_name,
            name=body.name,
            purpose=body.purpose,
            starts_on=body.starts_on,
            ends_on=body.ends_on,
        ),
        expected_revision=body.revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_response(action)


@router.put(
    "/api/v1/actions/{action_id}/publication",
    operation_id="setCharityActionPublication",
    response_model=ActionManagementResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_charity_action_publication(
    action_id: UUID,
    request: Request,
    body: SetActionPublicationRequest,
    response: Response,
) -> ActionManagementResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    state = await action_service(request).set_publication(
        actor,
        action_id,
        publication_starts_at=body.publication_starts_at,
        publication_ends_at=body.publication_ends_at,
        public_alias=body.public_alias,
        expected_revision=body.revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return action_management_response(state)


@router.put(
    "/api/v1/actions/{action_id}/responsible-administrators",
    operation_id="setCharityActionResponsibleAdministrators",
    response_model=ActionManagementResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_charity_action_responsible_administrators(
    action_id: UUID,
    request: Request,
    body: SetResponsibleAdministratorsRequest,
    response: Response,
) -> ActionManagementResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    state = await action_service(request).set_responsible_administrators(
        actor,
        action_id,
        body.user_ids,
        expected_revision=body.revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return action_management_response(state)


@router.get(
    "/api/v1/actions/{action_id}/configuration",
    operation_id="getCharityActionConfiguration",
    response_model=CharityActionConfigurationResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def get_charity_action_configuration(
    action_id: UUID,
    request: Request,
    response: Response,
) -> CharityActionConfigurationResponse:
    actor = await identity_service(request).authenticate(session_token(request))
    action, configuration = await action_service(request).get_configuration(
        actor,
        action_id,
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_configuration_response(action, configuration)


@router.put(
    "/api/v1/actions/{action_id}/order-form/donation",
    operation_id="setOrderFormDonation",
    response_model=CharityActionConfigurationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_order_form_donation(
    action_id: UUID,
    request: Request,
    body: SetOrderFormDonationRequest,
    response: Response,
) -> CharityActionConfigurationResponse:
    """Switch the optional extra donation of the action's order form.

    The public form and the internal capture offer it only while the action
    has the `donations` capability and a receiving body is configured.
    Switching it on without the capability: 409
    `order_form_donation_capability_missing`.
    """
    actor = await identity_service(request).authenticate(session_token(request))
    action, configuration = await action_service(request).set_order_form_donation(
        actor,
        action_id,
        allow_donation=body.allow_donation,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_configuration_response(action, configuration)


@router.put(
    "/api/v1/actions/{action_id}/order-form/options",
    operation_id="setOrderFormOptions",
    response_model=CharityActionConfigurationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_order_form_options(
    action_id: UUID,
    request: Request,
    body: SetOrderFormOptionsRequest,
    response: Response,
) -> CharityActionConfigurationResponse:
    """Set the optional checkboxes and the withdrawal notice of the form.

    A text shows its checkbox (newsletter, delivery photos) or the notice
    on the public form; null removes it. Each order records the consents
    its buyer gave with the wording's version (E-068).
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action, configuration = await action_service(request).set_order_form_options(
        actor,
        action_id,
        newsletter_consent_text=body.newsletter_consent_text,
        photo_consent_text=body.photo_consent_text,
        withdrawal_notice=body.withdrawal_notice,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_configuration_response(action, configuration)


@router.put(
    "/api/v1/actions/{action_id}/offerings",
    operation_id="replaceActionOfferings",
    response_model=CharityActionConfigurationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def replace_action_offerings(
    action_id: UUID,
    request: Request,
    body: ReplaceOfferingsRequest,
    response: Response,
) -> CharityActionConfigurationResponse:
    """Replace what the action offers: sizes, prices and order deadlines.

    Existing orders keep their price and size. An offering that orders
    contain cannot be removed (409 `offering_in_use`); switch it inactive.
    """
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action, configuration = await action_service(request).replace_offerings(
        actor,
        action_id,
        [
            OfferingDraft(
                id=item.id,
                code=item.code,
                name=item.name,
                unit=OfferingUnit(item.unit),
                pieces_per_unit=item.pieces_per_unit,
                unit_price_minor=item.unit_price_minor,
                donation_share_minor=item.donation_share_minor,
                currency=item.currency,
                active=item.active,
                available_from=item.available_from,
                available_until=item.available_until,
            )
            for item in body.offerings
        ],
        expected_revision=body.expected_revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_configuration_response(action, configuration)


@router.put(
    "/api/v1/actions/{action_id}/order-form/status",
    operation_id="setOrderFormStatus",
    response_model=CharityActionConfigurationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_order_form_status(
    action_id: UUID,
    request: Request,
    body: SetOrderFormStatusRequest,
    response: Response,
) -> CharityActionConfigurationResponse:
    """Open or close the action's public order form.

    A new action's form starts closed. The public pages offer it only while
    it is open, the action is published, offers something and the legal
    configuration is active. Opening it for an archived action: 409
    `order_form_action_archived`; an action without a form: 409
    `order_form_missing`. Idempotent: the same state again changes nothing.
    """
    actor = await identity_service(request).authenticate(session_token(request))
    action, configuration = await action_service(request).set_order_form_active(
        actor,
        action_id,
        active=body.active,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_configuration_response(action, configuration)


@router.post(
    "/api/v1/actions/{action_id}/copies",
    operation_id="copyCharityAction",
    response_model=CharityActionConfigurationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    status_code=status.HTTP_201_CREATED,
    tags=["actions"],
)
async def copy_charity_action(
    action_id: UUID,
    request: Request,
    body: CopyCharityActionRequest,
    response: Response,
) -> CharityActionConfigurationResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action, configuration = await action_service(request).copy(
        actor,
        action_id,
        CopyActionDraft(
            name=body.name,
            starts_on=body.starts_on,
            ends_on=body.ends_on,
            archive_slug=body.archive_slug,
        ),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"/api/v1/actions/{action.id}/configuration"
    return charity_action_configuration_response(action, configuration)


@router.put(
    "/api/v1/actions/{action_id}/goal",
    operation_id="setCharityActionGoal",
    response_model=CharityActionResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_charity_action_goal(
    action_id: UUID,
    request: Request,
    body: SetActionGoalRequest,
    response: Response,
) -> CharityActionResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action = await action_service(request).set_goal(
        actor,
        action_id,
        goal_from_request(body),
        expected_revision=body.revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_response(action)


@router.put(
    "/api/v1/actions/{action_id}/capabilities",
    operation_id="setCharityActionCapabilities",
    response_model=CharityActionResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_charity_action_capabilities(
    action_id: UUID,
    request: Request,
    body: SetActionCapabilitiesRequest,
    response: Response,
) -> CharityActionResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action = await action_service(request).set_capabilities(
        actor,
        action_id,
        tuple(ActionCapability(item) for item in body.capabilities),
        expected_revision=body.revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_response(action)


@router.put(
    "/api/v1/actions/{action_id}/beneficiaries",
    operation_id="setCharityActionBeneficiaries",
    response_model=CharityActionResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def set_charity_action_beneficiaries(
    action_id: UUID,
    request: Request,
    body: SetActionBeneficiariesRequest,
    response: Response,
) -> CharityActionResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action = await action_service(request).set_beneficiaries(
        actor,
        action_id,
        beneficiary_drafts(body.beneficiaries),
        expected_revision=body.revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_response(action)


@router.post(
    "/api/v1/actions/{action_id}/transitions",
    operation_id="transitionCharityAction",
    response_model=CharityActionResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def transition_charity_action(
    action_id: UUID,
    request: Request,
    body: TransitionCharityActionRequest,
    response: Response,
) -> CharityActionResponse:
    actor = await identity_service(request).authenticate_fresh(session_token(request))
    action = await action_service(request).transition(
        actor,
        action_id,
        CharityActionStatus(body.target_status),
        expected_revision=body.revision,
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return charity_action_response(action)


def buyer_mail_configuration_response(
    configuration: BuyerMailConfiguration,
) -> BuyerMailConfigurationResponse:
    return BuyerMailConfigurationResponse(
        action_id=configuration.action_id,
        internal_order_mails=configuration.internal_order_mails,
        delivery_day_mail=configuration.delivery_day_mail,
        delivery_day_send_time=f"{configuration.delivery_day_send_time:%H:%M}",
        team_order_to=list(configuration.team_order_to),
        team_order_cc=list(configuration.team_order_cc),
        revision=configuration.revision,
    )


@router.get(
    "/api/v1/actions/{action_id}/buyer-mail-configuration",
    operation_id="getBuyerMailConfiguration",
    response_model=BuyerMailConfigurationResponse,
    responses=AUTHENTICATED_ERROR_RESPONSES,
    tags=["actions"],
)
async def get_buyer_mail_configuration(
    action_id: UUID, request: Request, response: Response
) -> BuyerMailConfigurationResponse:
    """The action's switches for mails to buyers. Managers only."""
    actor = await identity_service(request).authenticate(session_token(request))
    result = await buyer_mail_service(request).configuration(actor, action_id)
    response.headers["Cache-Control"] = "private, no-store"
    return buyer_mail_configuration_response(result)


@router.put(
    "/api/v1/actions/{action_id}/buyer-mail-configuration",
    operation_id="saveBuyerMailConfiguration",
    response_model=BuyerMailConfigurationResponse,
    responses=AUTHENTICATED_CONFLICT_ERROR_RESPONSES,
    tags=["actions"],
)
async def save_buyer_mail_configuration(
    action_id: UUID,
    body: BuyerMailConfigurationRequest,
    request: Request,
    response: Response,
) -> BuyerMailConfigurationResponse:
    """Change the switches in any status of the action.

    Answers 409 for a stale `expectedRevision` and when `deliveryDayMail` is
    set for an action without the `delivery` capability. Without
    `teamOrderTo` and `teamOrderCc` the stored lists stay (a page from before
    the fields); the revision check covers the read.
    """
    actor = await identity_service(request).authenticate(session_token(request))
    service = buyer_mail_service(request)
    if body.team_order_to is None and body.team_order_cc is None:
        stored = await service.configuration(actor, action_id)
        team_order_to, team_order_cc = stored.team_order_to, stored.team_order_cc
    else:
        team_order_to = tuple(body.team_order_to or ())
        team_order_cc = tuple(body.team_order_cc or ())
    try:
        send_time = time.fromisoformat(body.delivery_day_send_time)
    except ValueError:
        raise DomainInvariantError(
            "buyer_mail_send_time_invalid",
            "Die Uhrzeit der Liefertags-E-Mail muss zwischen 05:00 und "
            "12:00 Uhr liegen.",
        ) from None
    result = await service.save_configuration(
        actor,
        BuyerMailConfiguration(
            action_id=action_id,
            internal_order_mails=body.internal_order_mails,
            delivery_day_mail=body.delivery_day_mail,
            delivery_day_send_time=send_time,
            team_order_to=team_order_to,
            team_order_cc=team_order_cc,
            revision=body.expected_revision,
        ),
        request_id=request_id(request),
    )
    response.headers["Cache-Control"] = "private, no-store"
    return buyer_mail_configuration_response(result)
