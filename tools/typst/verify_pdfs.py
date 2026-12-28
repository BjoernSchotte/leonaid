"""Verify Typst invoices, cancellation invoices, donation pledges and donation
receipts with two independent real PDF engines."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

import fitz  # type: ignore[import-untyped]
import zxingcpp
from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

from leonaid.adapters.typst import (
    CANCELLATION_RENDER_VERSION,
    RENDER_VERSION,
    cancellation_render_payload,
    pledge_render_payload,
    pledge_template,
    receipt_render_payload,
    receipt_template,
    render_payload,
)
from leonaid.application.invoice_documents import InvoiceDocumentSnapshot
from leonaid.domain.donation_receipts import DonationReceiptDocument
from leonaid.domain.donations import DonationPledgeDocument
from leonaid.domain.girocode import iban_label, parse_payload
from leonaid.domain.invoice_cancellation_documents import InvoiceCancellationDocument

A4_WIDTH_POINTS = 595.28
A4_HEIGHT_POINTS = 841.89
FORBIDDEN_PDF_KEYS = frozenset(
    {"/AA", "/GoToR", "/JavaScript", "/JS", "/Launch", "/OpenAction", "/URI"}
)


class PdfVerificationError(RuntimeError):
    pass


def _normal_text(value: str) -> str:
    return " ".join(value.replace("\u00a0", " ").split())


def _compact_text(value: str) -> str:
    """The text without whitespace and without hyphens at line ends."""

    return re.sub(r"\s+", "", re.sub(r"(?<=\w)-[ \t]*\n", "", value))


def _forbidden_keys(value: Any, seen: set[tuple[int, int]]) -> set[str]:
    if isinstance(value, IndirectObject):
        identity = (value.idnum, value.generation)
        if identity in seen:
            return set()
        seen.add(identity)
        value = value.get_object()
    if isinstance(value, DictionaryObject):
        dictionary_keys = {str(key) for key in value if str(key) in FORBIDDEN_PDF_KEYS}
        for nested in value.values():
            if not hasattr(nested, "get_data"):
                dictionary_keys.update(_forbidden_keys(nested, seen))
        return dictionary_keys
    if isinstance(value, ArrayObject):
        array_keys: set[str] = set()
        for nested in value:
            array_keys.update(_forbidden_keys(nested, seen))
        return array_keys
    return set()


@dataclass(frozen=True, slots=True)
class Subject:
    """What one rendered document must show, whatever its kind."""

    number: str
    title: str
    author: str
    render_version: str
    created_at: datetime
    expected_text: tuple[str, ...]
    # The multi-page edge cases must break the page.
    needs_page_break: bool
    # Words the document must not show: a pledge is no invoice.
    forbidden_text: tuple[str, ...] = ()
    # A letter that must stay on one page.
    single_page: bool = False
    # How many logos (raster images) the first page shows.
    logos: int = 0
    # The GiroCode the first page must carry, byte for byte; None: no QR
    # code at all. ``giro_fields`` are the elements it must hold.
    giro_code: str | None = None
    giro_fields: tuple[tuple[str, str], ...] = ()


def _giro_fields(
    *, bic: str, beneficiary: str, iban: str, amount: str, remittance: str
) -> tuple[tuple[str, str], ...]:
    """Every element of an EPC069-12 credit transfer as the document names
    it, written here independently of the payload builder."""

    return (
        ("service_tag", "BCD"),
        ("version", "002"),
        ("character_set", "1"),
        ("identification", "SCT"),
        ("bic", bic),
        ("beneficiary_name", beneficiary[:70]),
        ("iban", iban),
        ("amount", amount),
        ("purpose", ""),
        ("structured_reference", ""),
        ("remittance", remittance),
        ("information", ""),
    )


def _invoice_subject(snapshot: InvoiceDocumentSnapshot) -> Subject:
    presentation = render_payload(snapshot)
    payment_details = cast(dict[str, object], presentation["paymentDetails"])
    expected = [
        "Rechnung",
        snapshot.number,
        snapshot.issuer.legal_name,
        snapshot.issuer.street_line_1,
        snapshot.recipient.recipient_name,
        snapshot.recipient.street_line_1,
        presentation["issuedOn"],
        presentation["serviceOn"],
        presentation["dueOn"],
        presentation["net"],
        presentation["tax"],
        presentation["gross"],
        snapshot.tax_note,
        snapshot.payment_reference,
        snapshot.payment_details.account_holder,
        payment_details["iban"],
    ]
    if snapshot.payment_details.bic is not None:
        expected.append(snapshot.payment_details.bic)
    expected.extend(line.description for line in snapshot.lines)
    giro_code = snapshot.payment_details.giro_code
    giro_fields: tuple[tuple[str, str], ...] = ()
    if giro_code is not None:
        # The transfer the invoice asks for: its gross total under exactly
        # the payment reference it names.
        expected += ["GiroCode", "Verwendungszweck"]
        gross = snapshot.gross.amount_minor
        giro_fields = _giro_fields(
            bic=snapshot.payment_details.bic or "",
            beneficiary=snapshot.payment_details.account_holder,
            iban=snapshot.payment_details.iban,
            amount=f"EUR{gross // 100}.{gross % 100:02d}",
            remittance=snapshot.payment_reference,
        )
    rendered_lines = cast(list[dict[str, object]], presentation["lines"])
    expected.extend(str(line["gross"]) for line in rendered_lines)
    return Subject(
        number=snapshot.number,
        title=f"Rechnung {snapshot.number}",
        author=snapshot.issuer.legal_name,
        render_version=RENDER_VERSION,
        created_at=snapshot.issued_at,
        expected_text=tuple(str(value) for value in expected),
        needs_page_break=snapshot.number == "KT26-LAYOUT-0001",
        logos=1 if snapshot.issuer.logo is not None else 0,
        giro_code=giro_code,
        giro_fields=giro_fields,
        # The GiroCode box must not push a usual invoice onto a second page.
        single_page=giro_code is not None,
    )


def _cancellation_subject(document: InvoiceCancellationDocument) -> Subject:
    presentation = cancellation_render_payload(document)
    expected = [
        "Stornorechnung",
        document.number,
        presentation["reference"],
        presentation["introduction"],
        document.original_number,
        document.issuer.legal_name,
        document.issuer.street_line_1,
        document.recipient.recipient_name,
        document.recipient.street_line_1,
        presentation["issuedOn"],
        presentation["originalIssuedOn"],
        # Negative amounts: the minus sign is part of the proof.
        presentation["net"],
        presentation["tax"],
        presentation["gross"],
        document.tax_note,
        presentation["closing"],
    ]
    expected.extend(line.description for line in document.lines)
    rendered_lines = cast(list[dict[str, object]], presentation["lines"])
    expected.extend(str(line["gross"]) for line in rendered_lines)
    return Subject(
        number=document.number,
        title=f"Stornorechnung {document.number}",
        author=document.issuer.legal_name,
        render_version=CANCELLATION_RENDER_VERSION,
        created_at=document.issued_at,
        expected_text=tuple(str(value) for value in expected),
        needs_page_break=document.number == "KT26-LAYOUT-0002",
        logos=1 if document.issuer.logo is not None else 0,
    )


def _pledge_subject(document: DonationPledgeDocument) -> Subject:
    presentation = pledge_render_payload(document)
    bank = cast(dict[str, object], presentation["bank"])
    expected = [
        "Spendenzusage",
        document.number,
        presentation["issuedOn"],
        presentation["amount"],
        presentation["thanks"],
        presentation["purpose"],
        presentation["request"],
        presentation["notice"],
        document.donor.name,
        document.donor.street_line_1,
        # The receiving body, never the invoice issuer.
        document.body.legal_name,
        document.body.street_line_1,
        document.body.tax_office,
        document.body.tax_number,
        document.body.bank_account_holder,
        bank["iban"],
        "Verwendungszweck",
    ]
    if document.body.bic is not None:
        expected.append(document.body.bic)
    giro_fields: tuple[tuple[str, str], ...] = ()
    if document.giro_code is not None:
        # Schema 2: the code and, next to it, the same data to type in.
        expected += [
            "GiroCode",
            f"Spende {document.number}",
            iban_label(document.body.iban),
        ]
        amount_minor = document.amount.amount_minor
        giro_fields = _giro_fields(
            bic=document.body.bic or "",
            beneficiary=document.body.bank_account_holder,
            iban=document.body.iban,
            amount=f"EUR{amount_minor // 100}.{amount_minor % 100:02d}",
            remittance=f"Spende {document.number}",
        )
    logos = sum(
        logo is not None
        for logo in (
            (document.issuer_logo, document.body.logo)
            if document.schema_version >= 2
            else ()
        )
    )
    return Subject(
        number=document.number,
        title=f"Spendenzusage {document.number}",
        author=document.body.legal_name,
        render_version=pledge_template(document)[1],
        created_at=document.issued_at,
        expected_text=tuple(str(value) for value in expected),
        # The longest values need a second page; a usual pledge is one letter.
        needs_page_break=document.number == "SP26-LAYOUT-0001",
        # "Rechnung" appears only in the body's own sentence "keine Rechnung".
        forbidden_text=(
            "Rechnungsnummer",
            "Rechnungsdatum",
            "Umsatzsteuer",
            "Netto",
            "Brutto",
            "Zahlbar bis",
        ),
        single_page=document.number != "SP26-LAYOUT-0001",
        logos=logos,
        giro_code=document.giro_code,
        giro_fields=giro_fields,
    )


def _receipt_subject(document: DonationReceiptDocument) -> Subject:
    presentation = receipt_render_payload(document)
    expected = [
        presentation["title"],
        presentation["subtitle"],
        document.number,
        document.donation_number,
        document.donor.name,
        document.donor.street_line_1,
        document.body.legal_name,
        document.body.street_line_1,
        presentation["amount"],
        presentation["amountInWords"],
        presentation["receivedOn"],
        # Schema 1 says it in a sentence, schema 2 with the paper form's
        # checkboxes "Ja" / "Nein".
        *(
            (presentation["waiverQuestion"], "Ja", "Nein")
            if document.schema_version >= 2
            else (presentation["noWaiver"],)
        ),
        presentation["notice"],
        presentation["purpose"],
        presentation["placeAndDate"],
        presentation["signatory"],
        presentation["signatureNote"],
        presentation["liability"],
    ]
    return Subject(
        number=document.number,
        title=f"Zuwendungsbestätigung {document.number}",
        author=document.body.legal_name,
        render_version=receipt_template(document)[1],
        created_at=document.issued_at,
        expected_text=tuple(str(value) for value in expected),
        needs_page_break=False,
        # A receipt is no invoice and names no tax amounts.
        forbidden_text=("Rechnung", "Umsatzsteuer", "Netto", "Brutto"),
        # The official sample is one page.
        single_page=True,
        logos=sum(
            logo is not None
            for logo in (
                (document.issuer_logo, document.body.logo)
                if document.schema_version >= 2
                else ()
            )
        ),
    )


def _assert_expected_text(
    *,
    subject: Subject,
    extracted: str,
    engine: str,
) -> None:
    normalized = _normal_text(extracted)
    # A long German number word ("eintausendzweihundert…") wraps inside its
    # table cell: one engine hyphenates it, pypdf drops the space at the
    # line end. The compact reading compares the characters in order.
    compact = _compact_text(extracted)
    missing = [
        value
        for value in subject.expected_text
        if _normal_text(value) not in normalized and _compact_text(value) not in compact
    ]
    if missing:
        raise PdfVerificationError(
            f"{engine} is missing in {subject.number}: {missing[:4]}"
        )
    shown = [value for value in subject.forbidden_text if value in normalized]
    if shown:
        raise PdfVerificationError(
            f"{engine} finds invoice wording in {subject.number}: {shown}"
        )


def _subject_from_manifest(item: dict[str, object]) -> Subject:
    snapshot = item.get("snapshot")
    if not isinstance(snapshot, dict) or not all(
        isinstance(key, str) for key in snapshot
    ):
        raise PdfVerificationError("Renderer manifest contains no snapshot.")
    kind = item.get("kind", "invoice")
    if kind == "invoice":
        return _invoice_subject(InvoiceDocumentSnapshot.from_payload(snapshot))
    if kind == "invoice_cancellation":
        return _cancellation_subject(InvoiceCancellationDocument.from_payload(snapshot))
    if kind == "donation_pledge":
        return _pledge_subject(DonationPledgeDocument.from_payload(snapshot))
    if kind == "donation_receipt":
        return _receipt_subject(DonationReceiptDocument.from_payload(snapshot))
    raise PdfVerificationError(f"Renderer manifest names an unknown kind: {kind}")


def _verify_metadata(
    *,
    subject: Subject,
    reader: PdfReader,
) -> None:
    metadata = reader.metadata
    if metadata is None:
        raise PdfVerificationError(f"metadata missing: {subject.number}")
    if metadata.title != subject.title:
        raise PdfVerificationError(f"PDF title is wrong: {subject.number}")
    if metadata.author != subject.author:
        raise PdfVerificationError(f"PDF author is wrong: {subject.number}")
    keywords = str(metadata.get("/Keywords", ""))
    if "LeonAid" not in keywords or subject.render_version not in keywords:
        raise PdfVerificationError(f"render version missing: {subject.number}")
    creation_date = metadata.creation_date
    if creation_date is None or creation_date != subject.created_at:
        raise PdfVerificationError(
            f"PDF creation time is not the issue time: {subject.number}"
        )


def _verify_girocode(document: fitz.Document, subject: Subject) -> None:
    """Decodes the QR codes of the first page with an independent decoder
    (ZXing) and compares them with the snapshot: the exact bytes, error
    correction level M, no ECI, and every element."""

    page = document[0]
    pixmap = page.get_pixmap(dpi=150, colorspace=fitz.csGRAY, alpha=False)
    view = memoryview(pixmap.samples).cast("B", (pixmap.height, pixmap.width))
    found = zxingcpp.read_barcodes(
        view, formats=zxingcpp.barcode_formats_from_str("QRCode")
    )
    if subject.giro_code is None:
        if found:
            raise PdfVerificationError(
                f"unexpected QR code in {subject.number}: {found[0].text!r}"
            )
        return
    if len(found) != 1:
        raise PdfVerificationError(
            f"{subject.number}: {len(found)} QR codes instead of one GiroCode"
        )
    code = found[0]
    if code.bytes != subject.giro_code.encode("utf-8"):
        raise PdfVerificationError(
            f"{subject.number}: the decoded GiroCode differs from the snapshot"
        )
    if code.ec_level != "M" or code.symbology_identifier != "]Q1":
        raise PdfVerificationError(
            f"{subject.number}: GiroCode with level {code.ec_level} and "
            f"{code.symbology_identifier} instead of M without ECI"
        )
    fields = parse_payload(code.bytes.decode("utf-8"))
    wrong = [
        name for name, value in subject.giro_fields if getattr(fields, name) != value
    ]
    if wrong:
        raise PdfVerificationError(
            f"{subject.number}: GiroCode elements differ from the pledge: {wrong}"
        )


def _verify_logos(document: fitz.Document, subject: Subject) -> None:
    """The first page embeds exactly the logos the snapshot names (the
    GiroCode is vector graphics, not an image)."""

    images = document[0].get_images(full=True)
    if len(images) != subject.logos:
        raise PdfVerificationError(
            f"{subject.number}: {len(images)} images instead of {subject.logos} logos"
        )


def _render_pages(
    document: fitz.Document, image_directory: Path, number: str
) -> list[Path]:
    paths: list[Path] = []
    matrix = fitz.Matrix(2, 2)
    for page_index, page in enumerate(document):
        pixmap = page.get_pixmap(matrix=matrix, alpha=False, colorspace=fitz.csRGB)
        target = image_directory / f"{number}-page-{page_index + 1}.png"
        pixmap.save(target)
        paths.append(target)
    return paths


def _assert_golden_images(
    *,
    rendered: list[Path],
    golden_directory: Path,
    number: str,
) -> None:
    golden = sorted(golden_directory.glob(f"{number}-page-*.png"))
    if not golden:
        raise PdfVerificationError(f"approved golden images missing: {number}")
    if len(rendered) != len(golden):
        raise PdfVerificationError(f"page count differs from golden image: {number}")
    for actual, expected in zip(rendered, golden, strict=True):
        actual_pixmap = fitz.Pixmap(str(actual))
        expected_pixmap = fitz.Pixmap(str(expected))
        same_geometry = (
            actual_pixmap.width == expected_pixmap.width
            and actual_pixmap.height == expected_pixmap.height
            and actual_pixmap.n == expected_pixmap.n
        )
        if not same_geometry or actual_pixmap.samples != expected_pixmap.samples:
            actual_digest = hashlib.sha256(actual_pixmap.samples).hexdigest()[:12]
            expected_digest = hashlib.sha256(expected_pixmap.samples).hexdigest()[:12]
            raise PdfVerificationError(
                f"visual difference {actual.name}: "
                f"{actual_digest} instead of {expected_digest}"
            )


def _verify_one(
    *,
    pdf_path: Path,
    snapshot: Subject,
    image_directory: Path,
    golden_directory: Path | None,
) -> dict[str, object]:
    reader = PdfReader(pdf_path, strict=True)
    if not reader.pages:
        raise PdfVerificationError(f"pypdf finds no pages: {snapshot.number}")
    for page in reader.pages:
        width = float(page.mediabox.width)
        height = float(page.mediabox.height)
        if abs(width - A4_WIDTH_POINTS) > 0.5 or abs(height - A4_HEIGHT_POINTS) > 0.5:
            raise PdfVerificationError(f"page format is not A4: {snapshot.number}")
    pypdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    _assert_expected_text(subject=snapshot, extracted=pypdf_text, engine="pypdf")
    _verify_metadata(subject=snapshot, reader=reader)
    forbidden = _forbidden_keys(reader.trailer, set())
    if forbidden:
        raise PdfVerificationError(
            f"external/active PDF resources found: {sorted(forbidden)}"
        )

    with fitz.open(pdf_path) as document:
        if document.page_count != len(reader.pages):
            raise PdfVerificationError(f"PDF engines disagree on {snapshot.number}.")
        mupdf_text = "\n".join(page.get_text("text") for page in document)
        _assert_expected_text(subject=snapshot, extracted=mupdf_text, engine="MuPDF")
        font_xrefs = {
            int(font[0])
            for page in document
            for font in page.get_fonts(full=True)
            if int(font[0]) > 0
        }
        if not font_xrefs:
            raise PdfVerificationError(f"PDF uses no font: {snapshot.number}")
        for xref in font_xrefs:
            _name, extension, _font_type, content = document.extract_font(xref)
            if not extension or not content:
                raise PdfVerificationError(
                    f"font is not embedded: {snapshot.number}, XRef {xref}"
                )
        _verify_logos(document, snapshot)
        _verify_girocode(document, snapshot)
        images = _render_pages(document, image_directory, snapshot.number)

    if snapshot.needs_page_break and len(images) < 2:
        raise PdfVerificationError(
            f"The layout edge case produces no page break: {snapshot.number}"
        )
    if snapshot.single_page and len(images) != 1:
        raise PdfVerificationError(
            f"The letter does not fit on one page: {snapshot.number}"
        )
    # Every rendered document has approved reference images.
    if golden_directory is not None:
        _assert_golden_images(
            rendered=images,
            golden_directory=golden_directory,
            number=snapshot.number,
        )
    return {
        "number": snapshot.number,
        "pages": len(images),
        "fonts": len(font_xrefs),
        "pypdfTextCharacters": len(pypdf_text),
        "mupdfTextCharacters": len(mupdf_text),
    }


def verify(
    *,
    pdf_directory: Path,
    image_directory: Path,
    golden_directory: Path | None,
    templates: list[Path],
) -> list[dict[str, object]]:
    for template in templates:
        template_source = template.read_text(encoding="utf-8")
        # Images come only from files the snapshot names (logos, the
        # GiroCode), never from a fixed path or the network.
        if re.search(r"https?://|@preview|image\s*\(\s*\"", template_source, re.I):
            raise PdfVerificationError(
                f"The template {template.name} references an external runtime resource."
            )
    manifest_value: Any = json.loads(
        (pdf_directory / "contract-manifest.json").read_text(encoding="utf-8")
    )
    if not isinstance(manifest_value, list):
        raise PdfVerificationError("Renderer manifest is not a list.")
    image_directory.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, object]] = []
    for value in manifest_value:
        if not isinstance(value, dict) or not all(
            isinstance(key, str) for key in value
        ):
            raise PdfVerificationError("Renderer manifest contains an invalid entry.")
        snapshot = _subject_from_manifest(value)
        pdf_path = pdf_directory / str(value.get("filename"))
        expected_digest = str(value.get("sha256"))
        actual_digest = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        if actual_digest != expected_digest:
            raise PdfVerificationError(f"PDF checksum is wrong: {snapshot.number}")
        results.append(
            _verify_one(
                pdf_path=pdf_path,
                snapshot=snapshot,
                image_directory=image_directory,
                golden_directory=golden_directory,
            )
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf_directory", type=Path)
    parser.add_argument("image_directory", type=Path)
    parser.add_argument(
        "--golden-directory",
        type=Path,
        default=None,
    )
    parser.add_argument(
        "--template",
        type=Path,
        action="append",
        required=True,
        help="A versioned Typst template; repeat for every document kind.",
    )
    arguments = parser.parse_args()
    try:
        results = verify(
            pdf_directory=arguments.pdf_directory,
            image_directory=arguments.image_directory,
            golden_directory=arguments.golden_directory,
            templates=arguments.template,
        )
    except (OSError, PdfVerificationError, ValueError) as error:
        print(f"typst-pdf-verification: ERROR: {error}", file=sys.stderr)
        return 1
    page_counts = [item["pages"] for item in results]
    total_pages = sum(value for value in page_counts if isinstance(value, int))
    print(
        "typst-pdf-verification: OK: "
        f"{len(results)} PDFs opened in pypdf and MuPDF; "
        f"{total_pages} pages checked"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
