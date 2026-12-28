"""Deterministic Typst renderer of the donation pledge ("Spendenzusage").

The snapshot's schema version picks the template: version 1 pledges keep
``donation-pledge-v1`` exactly as they were issued; version 2 adds the
logos and the GiroCode (``donation-pledge-v2``).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from leonaid.adapters.typst.document_assets import (
    GIROCODE_ASSET,
    GIROCODE_SIZE_MM,
    DocumentAssetError,
    girocode_svg,
    place_logo,
)
from leonaid.adapters.typst.invoice_renderer import (
    TYPST_VERSION,
    TypstCompiler,
    TypstRenderError,
    date_label,
    money_label,
)
from leonaid.application.rendered_documents import RenderedDocument
from leonaid.domain.donations import DonationPledgeDocument
from leonaid.domain.girocode import iban_label, parse_payload

TEMPLATES = Path(__file__).with_name("templates")
PLEDGE_V1_TEMPLATE_VERSION = "donation-pledge-v1"
PLEDGE_V1_RENDER_VERSION = f"{PLEDGE_V1_TEMPLATE_VERSION}+typst-{TYPST_VERSION}"
PLEDGE_TEMPLATE_VERSION = "donation-pledge-v2"
PLEDGE_RENDER_VERSION = f"{PLEDGE_TEMPLATE_VERSION}+typst-{TYPST_VERSION}"
PLEDGE_TEMPLATES = {
    1: (PLEDGE_V1_TEMPLATE_VERSION, PLEDGE_V1_RENDER_VERSION),
    2: (PLEDGE_TEMPLATE_VERSION, PLEDGE_RENDER_VERSION),
}
PLEDGE_TEMPLATE = TEMPLATES / f"{PLEDGE_TEMPLATE_VERSION}.typ"
# Two logos share the header: the club's on the left, the receiving
# body's on the right.
LOGO_HEIGHT_MM = 20.0
LOGO_MAX_WIDTH_MM = 70.0


def pledge_template(document: DonationPledgeDocument) -> tuple[str, str]:
    """(template version, render version) of the document's schema."""

    return PLEDGE_TEMPLATES[document.schema_version]


def _iban_label(value: str) -> str:
    return " ".join(value[index : index + 4] for index in range(0, len(value), 4))


def pledge_render_payload(
    document: DonationPledgeDocument,
    *,
    issuer_logo: dict[str, object] | None = None,
    body_logo: dict[str, object] | None = None,
) -> dict[str, object]:
    """Presentation data of the pledge. Not an invoice: no tax lines, no
    "Rechnung" anywhere; the receiving body's data, never the issuer's.

    Logo placements come from ``place_logo``; a version 1 pledge has none.
    """

    body = document.body
    amount = money_label(
        document.amount.amount_minor,
        "€" if document.amount.currency == "EUR" else document.amount.currency,
    )
    _template_version, render_version = pledge_template(document)
    payload: dict[str, object] = {
        "renderVersion": render_version,
        "number": document.number,
        "title": f"Spendenzusage {document.number}",
        "issuedOn": date_label(document.issued_on),
        "amount": amount,
        "thanks": (
            f"Vielen Dank für Ihre Spende von {amount} für die Aktion "
            f"„{document.action_name}“ ({document.carrier_name})."
        ),
        "purpose": document.action_purpose,
        "request": (
            "Bitte überweisen Sie den Betrag auf das folgende Konto und geben "
            "Sie als Verwendungszweck die Nummer dieser Spendenzusage an."
        ),
        "notice": body.pledge_text,
        "donor": {
            "name": document.donor.name,
            "streetLine1": document.donor.street_line_1,
            "postalCode": document.donor.postal_code,
            "city": document.donor.city,
            "countryCode": document.donor.country_code,
        },
        "body": {
            "legalName": body.legal_name,
            "streetLine1": body.street_line_1,
            "postalCode": body.postal_code,
            "city": body.city,
            "countryCode": body.country_code,
            "taxOffice": body.tax_office,
            "taxNumber": body.tax_number,
        },
        "bank": {
            "accountHolder": body.bank_account_holder,
            "iban": _iban_label(body.iban),
            "bic": body.bic,
            "reference": document.number,
        },
    }
    if document.schema_version == 1:
        return payload
    if document.giro_code is None:
        raise TypstRenderError("Der Spendenzusage fehlt der GiroCode.")
    # The text next to the code shows what the code holds, read back from
    # the stored payload: whoever types it in transfers the same.
    fields = parse_payload(document.giro_code)
    payload["request"] = (
        "Bitte überweisen Sie den Betrag auf das folgende Konto. Mit einer "
        "Banking-App scannen Sie einfach den GiroCode; alle Angaben sind "
        "darin enthalten."
    )
    payload["giroCode"] = {
        "file": GIROCODE_ASSET,
        "size": GIROCODE_SIZE_MM,
        "beneficiary": fields.beneficiary_name,
        "iban": iban_label(fields.iban),
        "bic": fields.bic or None,
        "amount": amount if fields.amount else None,
        "reference": fields.remittance,
    }
    payload["issuerLogo"] = issuer_logo
    payload["bodyLogo"] = body_logo
    return payload


class TypstDonationPledgeRenderer:
    def __init__(
        self,
        *,
        executable: str = "typst",
        templates: Path = TEMPLATES,
        timeout_seconds: int = 30,
    ) -> None:
        self._templates = templates
        self._compiler = TypstCompiler(
            executable=executable, timeout_seconds=timeout_seconds
        )

    def render(
        self,
        document: DonationPledgeDocument,
        logos: Mapping[str, bytes] | None = None,
    ) -> RenderedDocument:
        """``logos`` holds the logo files by SHA-256."""

        template_version, render_version = pledge_template(document)
        assets: dict[str, bytes] = {}
        issuer_logo = body_logo = None
        if document.schema_version >= 2:
            try:
                issuer_logo = place_logo(
                    document.issuer_logo,
                    role="issuer",
                    contents=logos or {},
                    assets=assets,
                    max_width_mm=LOGO_MAX_WIDTH_MM,
                    max_height_mm=LOGO_HEIGHT_MM,
                )
                body_logo = place_logo(
                    document.body.logo,
                    role="body",
                    contents=logos or {},
                    assets=assets,
                    max_width_mm=LOGO_MAX_WIDTH_MM,
                    max_height_mm=LOGO_HEIGHT_MM,
                )
                assert document.giro_code is not None
                assets[GIROCODE_ASSET] = girocode_svg(document.giro_code)
            except DocumentAssetError as error:
                raise TypstRenderError(str(error)) from error
        content = self._compiler.compile(
            template=self._templates / f"{template_version}.typ",
            template_version=template_version,
            data_name="document.json",
            payload=pledge_render_payload(
                document, issuer_logo=issuer_logo, body_logo=body_logo
            ),
            created_at=document.issued_at,
            label=f"Spendenzusage {document.number}",
            assets=assets,
        )
        return RenderedDocument.create(
            content=content,
            filename=f"Spendenzusage-{document.number}.pdf",
            render_version=render_version,
        )
