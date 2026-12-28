"""Files next to a Typst template: logos and the GiroCode.

Every asset is fixed by the document snapshot: a logo by its SHA-256, the
GiroCode by its payload. The renderer checks the bytes it receives against
the snapshot, so a changed or missing file can never slip into a PDF.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Mapping

import segno

from leonaid.domain.document_logos import DocumentLogo
from leonaid.domain.girocode import iban_label, parse_payload

# EPC069-12: QR code version 13 at most, error correction level M.
GIROCODE_MAX_VERSION = 13
GIROCODE_ASSET = "girocode.svg"
# Printed edge of the GiroCode including its quiet zone (four modules).
GIROCODE_SIZE_MM = 40.0


class DocumentAssetError(RuntimeError):
    """A file the snapshot names is missing or not the one it names."""


def place_logo(
    logo: DocumentLogo | None,
    *,
    role: str,
    contents: Mapping[str, bytes],
    assets: dict[str, bytes],
    max_width_mm: float,
    max_height_mm: float,
) -> dict[str, object] | None:
    """Adds the logo's file to ``assets`` and returns where the template
    draws it: the file name and the printed size in millimetres.

    The logo keeps its aspect ratio: as high as ``max_height_mm``, narrower
    when it would be wider than ``max_width_mm``. None without a logo.
    """

    if logo is None:
        return None
    content = contents.get(logo.sha256)
    if (
        content is None
        or len(content) != logo.size_bytes
        or hashlib.sha256(content).hexdigest() != logo.sha256
    ):
        raise DocumentAssetError(
            "Das Logo des Dokuments fehlt oder stimmt nicht mit dem Snapshot überein."
        )
    name = logo.asset_name(role)
    assets[name] = content
    ratio = logo.width / logo.height
    height = max_height_mm
    width = height * ratio
    if width > max_width_mm:
        width = max_width_mm
        height = width / ratio
    return {"file": name, "width": round(width, 3), "height": round(height, 3)}


def girocode_presentation(payload: str, *, amount_label: str) -> dict[str, object]:
    """What the template prints next to the GiroCode, read back from the
    stored payload: whoever types it in transfers the same. ``amount_label``
    is the document's formatted amount; it is shown only when the code
    carries an amount."""

    fields = parse_payload(payload)
    return {
        "file": GIROCODE_ASSET,
        "size": GIROCODE_SIZE_MM,
        "beneficiary": fields.beneficiary_name,
        "iban": iban_label(fields.iban),
        "bic": fields.bic or None,
        "amount": amount_label if fields.amount else None,
        "reference": fields.remittance,
    }


def girocode_svg(payload: str) -> bytes:
    """The GiroCode as SVG: QR code, error correction level M (never raised
    by the encoder), byte mode in UTF-8 without ECI, four modules quiet zone
    on a white background."""

    code = segno.make_qr(
        payload,
        error="m",
        boost_error=False,
        encoding="utf-8",
        eci=False,
    )
    if code.error != "M" or int(code.version) > GIROCODE_MAX_VERSION:
        raise DocumentAssetError("Der GiroCode passt nicht in die EPC-Vorgaben.")
    output = io.BytesIO()
    code.save(
        output,
        kind="svg",
        border=4,
        dark="#000000",
        light="#ffffff",
        xmldecl=False,
        svgclass=None,
        lineclass=None,
    )
    return output.getvalue()
