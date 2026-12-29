"""Deterministic Typst renderer of the donation receipt
("Zuwendungsbestätigung"), following the official sample for money
donations to bodies of § 5 Abs. 1 Nr. 9 KStG.

The snapshot's schema version picks the template: version 1 receipts keep
``donation-receipt-v1`` exactly as they were issued; version 2 uses the
layout of the paper form (``donation-receipt-v2``): the receiving body's
logo on top, the amount table, the waiver checkboxes, a footer with the
body's address and account.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from leonaid.adapters.typst.document_assets import DocumentAssetError, place_logo
from leonaid.adapters.typst.invoice_renderer import (
    TYPST_VERSION,
    TypstCompiler,
    TypstRenderError,
    date_label,
    money_label,
)
from leonaid.application.rendered_documents import RenderedDocument
from leonaid.domain.donation_receipts import DonationReceiptDocument, amount_in_words
from leonaid.domain.girocode import iban_label

TEMPLATES = Path(__file__).with_name("templates")
RECEIPT_V1_TEMPLATE_VERSION = "donation-receipt-v1"
RECEIPT_V1_RENDER_VERSION = f"{RECEIPT_V1_TEMPLATE_VERSION}+typst-{TYPST_VERSION}"
RECEIPT_TEMPLATE_VERSION = "donation-receipt-v2"
RECEIPT_RENDER_VERSION = f"{RECEIPT_TEMPLATE_VERSION}+typst-{TYPST_VERSION}"
RECEIPT_TEMPLATES = {
    1: (RECEIPT_V1_TEMPLATE_VERSION, RECEIPT_V1_RENDER_VERSION),
    2: (RECEIPT_TEMPLATE_VERSION, RECEIPT_RENDER_VERSION),
}
RECEIPT_TEMPLATE = TEMPLATES / f"{RECEIPT_TEMPLATE_VERSION}.typ"
# The receiving body's logo heads the receipt, centred; the club's logo, if
# any, sits smaller on the left.
BODY_LOGO_HEIGHT_MM = 20.0
BODY_LOGO_MAX_WIDTH_MM = 80.0
ISSUER_LOGO_HEIGHT_MM = 14.0
ISSUER_LOGO_MAX_WIDTH_MM = 40.0


def receipt_template(document: DonationReceiptDocument) -> tuple[str, str]:
    """(template version, render version) of the document's schema."""

    return RECEIPT_TEMPLATES[document.schema_version]


RECEIPT_TITLE = "Bestätigung über Geldzuwendungen"
RECEIPT_SUBTITLE = (
    "im Sinne des § 10b des Einkommensteuergesetzes an eine der in § 5 Abs. 1 "
    "Nr. 9 des Körperschaftsteuergesetzes bezeichneten Körperschaften, "
    "Personenvereinigungen oder Vermögensmassen"
)
NO_WAIVER = "Es handelt sich nicht um den Verzicht auf Erstattung von Aufwendungen."


def receipt_render_payload(
    document: DonationReceiptDocument,
    *,
    issuer_logo: dict[str, object] | None = None,
    body_logo: dict[str, object] | None = None,
) -> dict[str, object]:
    """Presentation data of the receipt: the receiving body, the donor, the
    amount in figures and in words, the day of the donation, the notice
    paragraph of the body's kind of notice, the purposes, the signatory.

    Logo placements come from ``place_logo``; a version 1 receipt has none.
    """

    body = document.body
    machine = document.signed_by_machine
    _template_version, render_version = receipt_template(document)
    body_payload: dict[str, object] = {
        "legalName": body.legal_name,
        "streetLine1": body.street_line_1,
        "postalCode": body.postal_code,
        "city": body.city,
        "countryCode": body.country_code,
    }
    payload: dict[str, object] = {
        "renderVersion": render_version,
        "number": document.number,
        "documentTitle": f"Zuwendungsbestätigung {document.number}",
        "title": RECEIPT_TITLE,
        "subtitle": RECEIPT_SUBTITLE,
        "donationNumber": document.donation_number,
        "amount": money_label(document.amount.amount_minor, "€"),
        "amountInWords": amount_in_words(document.amount),
        "receivedOn": date_label(document.received_on),
        "noWaiver": NO_WAIVER,
        "notice": document.notice_paragraph(),
        "purpose": (
            f"Es wird bestätigt, dass die Zuwendung nur zur {body.purposes} "
            "verwendet wird."
        ),
        "placeAndDate": f"{body.city}, {date_label(document.issued_on)}",
        "signatory": f"{body.signatory_name}, {body.signatory_function}",
        "signedByMachine": machine,
        # By hand: an empty line to sign on. Machine: the sentence that names
        # the procedure notified to the tax office (R 10b.1 Abs. 4 EStR).
        "signatureNote": (
            "Diese Zuwendungsbestätigung wurde maschinell erstellt und trägt "
            "keine eigenhändige Unterschrift. Das Verfahren ist dem "
            f"{body.tax_office} angezeigt (R 10b.1 Abs. 4 EStR)."
            if machine
            else "(Ort, Datum und Unterschrift des Zuwendungsempfängers)"
        ),
        "liability": body.receipt_liability_text,
        "donor": {
            "name": document.donor.name,
            "streetLine1": document.donor.street_line_1,
            "postalCode": document.donor.postal_code,
            "city": document.donor.city,
            "countryCode": document.donor.country_code,
        },
        "body": body_payload,
    }
    if document.schema_version == 1:
        return payload
    # Version 2: the amount in words with its cents spelt out, the waiver
    # as the paper form's checkboxes, the footer with the account.
    payload["amountInWords"] = amount_in_words(document.amount, cents_in_words=True)
    payload["waiverQuestion"] = (
        "Es handelt sich um den Verzicht auf Erstattung von Aufwendungen:"
    )
    payload["issuerLogo"] = issuer_logo
    payload["bodyLogo"] = body_logo
    # "Zusatz zur Bezeichnung": a line under the legal name; None: none.
    payload["body"] = {
        **body_payload,
        "legalNameAddition": body.legal_name_addition,
    }
    payload["footer"] = {
        "address": (
            f"{body.legal_name} · {body.street_line_1} · {body.postal_code} {body.city}"
        ),
        "bank": " · ".join(
            part
            for part in (
                f"Spendenkonto: {body.bank_account_holder}",
                f"IBAN {iban_label(body.iban)}",
                f"BIC {body.bic}" if body.bic else "",
            )
            if part
        ),
        "tax": f"{body.tax_office} · StNr. {body.tax_number}",
    }
    return payload


class TypstDonationReceiptRenderer:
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
        document: DonationReceiptDocument,
        logos: Mapping[str, bytes] | None = None,
    ) -> RenderedDocument:
        """``logos`` holds the logo files by SHA-256."""

        template_version, render_version = receipt_template(document)
        assets: dict[str, bytes] = {}
        issuer_logo = body_logo = None
        if document.schema_version >= 2:
            try:
                issuer_logo = place_logo(
                    document.issuer_logo,
                    role="issuer",
                    contents=logos or {},
                    assets=assets,
                    max_width_mm=ISSUER_LOGO_MAX_WIDTH_MM,
                    max_height_mm=ISSUER_LOGO_HEIGHT_MM,
                )
                body_logo = place_logo(
                    document.body.logo,
                    role="body",
                    contents=logos or {},
                    assets=assets,
                    max_width_mm=BODY_LOGO_MAX_WIDTH_MM,
                    max_height_mm=BODY_LOGO_HEIGHT_MM,
                )
            except DocumentAssetError as error:
                raise TypstRenderError(str(error)) from error
        content = self._compiler.compile(
            template=self._templates / f"{template_version}.typ",
            template_version=template_version,
            data_name="document.json",
            payload=receipt_render_payload(
                document, issuer_logo=issuer_logo, body_logo=body_logo
            ),
            created_at=document.issued_at,
            label=f"Zuwendungsbestätigung {document.number}",
            assets=assets,
        )
        return RenderedDocument.create(
            content=content,
            filename=f"Zuwendungsbestaetigung-{document.number}.pdf",
            render_version=render_version,
        )
