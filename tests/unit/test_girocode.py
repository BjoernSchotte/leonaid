"""The GiroCode (EPC069-12) of every donation pledge.

The payload builder is checked against hand-written payloads; the QR code is
decoded with an independent decoder (ZXing) and compared byte for byte.
Every IBAN here is a published example account, no real one.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import fitz  # type: ignore[import-untyped]
import pytest
import zxingcpp

from leonaid.adapters.typst.document_assets import (
    GIROCODE_MAX_VERSION,
    girocode_svg,
)
from leonaid.adapters.typst.donation_pledge_renderer import (
    PLEDGE_RENDER_VERSION,
    PLEDGE_V1_RENDER_VERSION,
    pledge_render_payload,
    pledge_template,
)
from leonaid.domain.commitments import Money
from leonaid.domain.donations import DonationPledgeDocument
from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.girocode import (
    MAX_PAYLOAD_BYTES,
    GiroCode,
    epc_amount,
    iban_checksum_valid,
    iban_label,
    normalized_iban,
    parse_payload,
)
from tests.unit.test_donations import body, pledged

IBAN = "DE02120300000000202051"
HOLDER = "Förderverein Lions Club Musterstadt e. V."


def code(**changes: object) -> GiroCode:
    values: dict[str, object] = {
        "account_holder": HOLDER,
        "iban": IBAN,
        "bic": "BYLADEM1001",
        "amount": Money(5_000, "EUR"),
        "pledge_number": "SP26-0001",
    }
    values.update(changes)
    return GiroCode.for_donation(**values)  # type: ignore[arg-type]


def code_of(error: pytest.ExceptionInfo[DomainInvariantError]) -> str:
    return error.value.code


# --- the payload, element by element ----------------------------------------


def test_the_payload_follows_epc069_12_exactly() -> None:
    assert code().payload() == (
        "BCD\n"
        "002\n"
        "1\n"
        "SCT\n"
        "BYLADEM1001\n"
        "Förderverein Lions Club Musterstadt e. V.\n"
        "DE02120300000000202051\n"
        "EUR50.00\n"
        "\n"
        "\n"
        "Spende SP26-0001"
    )


def test_without_a_bic_the_element_stays_empty() -> None:
    assert code(bic=None).payload() == (
        "BCD\n002\n1\nSCT\n\n"
        "Förderverein Lions Club Musterstadt e. V.\n"
        "DE02120300000000202051\nEUR50.00\n\n\nSpende SP26-0001"
    )
    assert code(bic="").payload() == code(bic=None).payload()


def test_without_an_amount_the_element_stays_empty() -> None:
    assert code(amount=None).payload() == (
        "BCD\n002\n1\nSCT\nBYLADEM1001\n"
        "Förderverein Lions Club Musterstadt e. V.\n"
        "DE02120300000000202051\n\n\n\nSpende SP26-0001"
    )


def test_the_last_populated_element_ends_the_payload() -> None:
    payload = code().payload()
    assert not payload.endswith("\n")
    assert "\r" not in payload
    assert payload.count("\n") == 10  # eleven elements, info omitted
    bare = GiroCode(
        beneficiary_name="Hilfe e. V.",
        iban=IBAN,
        bic=None,
        amount=None,
        remittance="",
    )
    assert bare.payload() == "BCD\n002\n1\nSCT\n\nHilfe e. V.\nDE02120300000000202051"


def test_umlauts_and_sharp_s_travel_as_utf8() -> None:
    payload = code(
        account_holder="Straßenkinder-Hilfe Müller-Öztürk e. V.",
        pledge_number="SP26-0042",
    ).payload()
    assert payload.split("\n")[2] == "1"  # character set: UTF-8
    assert "Straßenkinder-Hilfe Müller-Öztürk e. V." in payload
    encoded = payload.encode("utf-8")
    assert "ß".encode() in encoded and "Ö".encode() in encoded
    assert encoded.decode("utf-8") == payload


@pytest.mark.parametrize(
    ("minor", "expected"),
    (
        (1, "EUR0.01"),
        (100, "EUR1.00"),
        (1_250, "EUR12.50"),
        (12_550, "EUR125.50"),
        (100_000_000, "EUR1000000.00"),
        (99_999_999_999, "EUR999999999.99"),
    ),
)
def test_amounts_are_written_from_minor_units(minor: int, expected: str) -> None:
    assert epc_amount(Money(minor, "EUR")) == expected
    assert code(amount=Money(minor, "EUR")).payload().split("\n")[7] == expected


@pytest.mark.parametrize(
    ("major", "expected"),
    (
        (Decimal("1"), "EUR1.00"),
        (Decimal("12.5"), "EUR12.50"),
        (Decimal("0.005"), "EUR0.01"),
        (Decimal("19.994"), "EUR19.99"),
        (Decimal("19.995"), "EUR20.00"),
        (Decimal("999999999.99"), "EUR999999999.99"),
    ),
)
def test_amounts_from_euros_are_rounded_to_cents_first(
    major: Decimal, expected: str
) -> None:
    assert epc_amount(Money.from_major(major, "EUR")) == expected


@pytest.mark.parametrize("minor", (0, 100_000_000_000))
def test_amounts_outside_the_epc_range_are_refused(minor: int) -> None:
    with pytest.raises(DomainInvariantError) as error:
        code(amount=Money(minor, "EUR"))
    assert code_of(error) == "girocode_amount_invalid"


def test_only_euro_is_transferred() -> None:
    with pytest.raises(DomainInvariantError) as error:
        code(amount=Money(5_000, "CHF"))
    assert code_of(error) == "girocode_currency_unsupported"


def test_the_beneficiary_name_is_cut_at_70_characters() -> None:
    name = "Förderverein der Freunde und Förderer des Lions Clubs Musterstadt an der Beispielach e. V."
    assert len(name) > 70
    built = code(account_holder=name)
    assert built.beneficiary_name == name[:70].rstrip()
    assert len(built.beneficiary_name) <= 70
    assert built.payload().split("\n")[5] == name[:70].rstrip()


def test_line_breaks_in_names_never_split_an_element() -> None:
    built = code(account_holder="  Hilfe\nfür   Kinder\r\ne. V. ")
    assert built.beneficiary_name == "Hilfe für Kinder e. V."
    assert len(built.payload().split("\n")) == 11


def test_the_remittance_is_cut_at_140_characters() -> None:
    built = GiroCode(
        beneficiary_name="Hilfe e. V.",
        iban=IBAN,
        bic=None,
        amount=Money(100, "EUR"),
        remittance="Spende " + "X" * 200,
    )
    assert built.remittance == ("Spende " + "X" * 200)[:140]
    assert built.payload().split("\n")[10] == built.remittance


def test_the_payload_stays_within_331_bytes_the_name_gives_way() -> None:
    # 70 three-byte characters: the name alone would be 210 bytes.
    built = GiroCode(
        beneficiary_name="€" * 70,
        iban="DE02120300000000202051",
        bic="BYLADEM1001",
        amount=Money(99_999_999_999, "EUR"),
        remittance="Spende " + "R" * 133,
    )
    payload = built.payload().encode("utf-8")
    assert len(payload) <= MAX_PAYLOAD_BYTES
    assert len(payload) > MAX_PAYLOAD_BYTES - 3
    fields = parse_payload(built.payload())
    assert fields.iban == "DE02120300000000202051"
    assert fields.amount == "EUR999999999.99"
    assert fields.remittance == "Spende " + "R" * 133
    assert set(fields.beneficiary_name) == {"€"}


@pytest.mark.parametrize(
    ("given", "electronic"),
    (
        ("DE02120300000000202051", "DE02120300000000202051"),
        ("de02 1203 0000 0000 2020 51", "DE02120300000000202051"),
        ("  DE02\t1203 0000\n0000 2020 51 ", "DE02120300000000202051"),
        ("de89370400440532013000", "DE89370400440532013000"),
    ),
)
def test_the_iban_is_normalised(given: str, electronic: str) -> None:
    assert normalized_iban(given) == electronic
    assert code(iban=given).iban == electronic
    assert code(iban=given).payload().split("\n")[6] == electronic


@pytest.mark.parametrize(
    "iban",
    (
        "DE02120300000000202051",
        "DE89370400440532013000",
        "AT611904300234573201",
        "GB82WEST12345698765432",
        "CH9300762011623852957",
    ),
)
def test_published_example_ibans_pass_the_checksum(iban: str) -> None:
    assert iban_checksum_valid(iban)


@pytest.mark.parametrize(
    "iban",
    (
        "DE02120300000000202052",  # last digit changed
        "DE20120300000000202051",  # check digits swapped
        "DE00000000000000000000",
        "DE0212030000000020205",  # too short
        "XX02120300000000202051",
        "",
    ),
)
def test_an_iban_with_a_wrong_check_digit_is_refused(iban: str) -> None:
    assert not iban_checksum_valid(iban)
    with pytest.raises(DomainInvariantError) as error:
        code(iban=iban)
    assert code_of(error) == "girocode_iban_invalid"


def test_the_bic_is_normalised_and_checked() -> None:
    assert code(bic=" byladem1001 ").bic == "BYLADEM1001"
    assert code(bic="BYLADEM1").payload().split("\n")[4] == "BYLADEM1"
    with pytest.raises(DomainInvariantError) as error:
        code(bic="BYLA")
    assert code_of(error) == "girocode_bic_invalid"


def test_the_iban_is_printed_in_groups_of_four() -> None:
    assert iban_label("de02120300000000202051") == "DE02 1203 0000 0000 2020 51"


def test_a_payload_reads_back_into_its_elements() -> None:
    fields = parse_payload(code().payload())
    assert fields.service_tag == "BCD"
    assert fields.version == "002"
    assert fields.character_set == "1"
    assert fields.identification == "SCT"
    assert fields.bic == "BYLADEM1001"
    assert fields.beneficiary_name == HOLDER
    assert fields.iban == IBAN
    assert fields.amount == "EUR50.00"
    assert fields.purpose == ""
    assert fields.structured_reference == ""
    assert fields.remittance == "Spende SP26-0001"
    assert fields.information == ""
    # CR LF separators are allowed by the guideline as well.
    assert parse_payload(code().payload().replace("\n", "\r\n")) == fields


# --- the QR code, decoded by ZXing ------------------------------------------


def decode_svg(svg: bytes, *, zoom: float = 6.0) -> list[zxingcpp.Barcode]:
    """Rasterises the SVG with MuPDF and decodes it with ZXing."""

    with fitz.open(stream=svg, filetype="svg") as document:
        pixmap = document[0].get_pixmap(
            matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False
        )
    view = memoryview(pixmap.samples).cast("B", (pixmap.height, pixmap.width))
    return list(
        zxingcpp.read_barcodes(
            view, formats=zxingcpp.barcode_formats_from_str("QRCode")
        )
    )


ROUND_TRIPS = (
    code(),
    code(bic=None),
    code(amount=None),
    code(account_holder="Straßenkinder-Hilfe Müller-Öztürk e. V."),
    code(account_holder="X" * 90, pledge_number="SP26-99999999"),
    GiroCode(
        beneficiary_name="€" * 70,
        iban="GB82WEST12345698765432",
        bic="BYLADEM1001",
        amount=Money(99_999_999_999, "EUR"),
        remittance="Spende " + "R" * 133,
    ),
)


@pytest.mark.parametrize("giro_code", ROUND_TRIPS)
def test_the_qr_code_decodes_to_the_payload_byte_for_byte(
    giro_code: GiroCode,
) -> None:
    payload = giro_code.payload()
    found = decode_svg(girocode_svg(payload))
    assert len(found) == 1
    decoded = found[0]
    assert decoded.bytes == payload.encode("utf-8")
    assert decoded.text == payload
    # Error correction level M, QR model 2 without ECI (EPC069-12).
    assert decoded.ec_level == "M"
    assert decoded.symbology_identifier == "]Q1"
    assert decoded.format == zxingcpp.BarcodeFormat.QRCode


def test_the_qr_code_has_version_13_at_most_and_a_quiet_zone() -> None:
    svg = girocode_svg(ROUND_TRIPS[-1].payload())
    text = svg.decode("ascii")
    # Version 13 has 69 modules; four modules of quiet zone on each side.
    size = int(text.split('width="', 1)[1].split('"', 1)[0])
    assert size <= 4 * GIROCODE_MAX_VERSION + 17 + 8
    # The white background covers the quiet zone as well.
    assert f'<path fill="#fff" d="M0 0h{size}v{size}h-{size}z"/>' in text


def test_a_coarse_scan_still_decodes() -> None:
    # About 150 dpi for a 40 mm code: what a phone sees from a printout.
    payload = code().payload()
    assert decode_svg(girocode_svg(payload), zoom=5.0)[0].bytes == payload.encode()


# --- the pledge -------------------------------------------------------------


def pledge(**changes: object) -> DonationPledgeDocument:
    values: dict[str, object] = {
        "body": body(),
        "action_name": "Krapfentaxi 2026",
        "action_purpose": "Erlös für die Jugendarbeit im Ort",
        "carrier_name": "Lions Club Musterstadt",
    }
    values.update(changes)
    donation = values.pop("donation", pledged())
    return DonationPledgeDocument.issue(donation, **values)  # type: ignore[arg-type]


def test_every_pledge_carries_its_girocode_in_the_snapshot() -> None:
    document = pledge()
    assert document.schema_version == 2
    assert document.giro_code is not None
    fields = parse_payload(document.giro_code)
    configured = body()
    assert fields.beneficiary_name == configured.bank_account_holder
    assert fields.iban == configured.iban == IBAN
    assert fields.bic == configured.bic == "BYLADEM1001"
    assert fields.amount == "EUR50.00"
    assert fields.remittance == f"Spende {document.number}"
    # The snapshot keeps the payload; a later configuration cannot change it.
    again = DonationPledgeDocument.from_payload(document.payload())
    assert again == document
    assert again.giro_code == document.giro_code


def test_the_pledge_girocode_follows_the_configured_account() -> None:
    document = pledge(
        body=body(
            bank_account_holder="Kinderhilfe Musterstadt e. V.",
            iban="DE89 3704 0044 0532 0130 00",
            bic=None,
        ),
        donation=pledged(pledged=Money(12_550, "EUR"), number="SP26-0042"),
    )
    assert document.giro_code == (
        "BCD\n002\n1\nSCT\n\nKinderhilfe Musterstadt e. V.\n"
        "DE89370400440532013000\nEUR125.50\n\n\nSpende SP26-0042"
    )


def test_a_pledge_to_an_account_with_a_wrong_check_digit_is_refused() -> None:
    with pytest.raises(DomainInvariantError) as error:
        pledge(body=body(iban="DE02120300000000202052"))
    assert code_of(error) == "girocode_iban_invalid"


def test_version_1_pledges_keep_their_template_and_carry_no_girocode() -> None:
    current = pledge()
    old_payload = {
        key: value
        for key, value in current.payload().items()
        if key not in {"issuerLogo", "giroCode"}
    }
    old = DonationPledgeDocument.from_payload({**old_payload, "schemaVersion": 1})
    assert old.schema_version == 1 and old.giro_code is None
    assert old.payload() == {**old_payload, "schemaVersion": 1}
    assert pledge_template(old) == ("donation-pledge-v1", PLEDGE_V1_RENDER_VERSION)
    presentation = pledge_render_payload(old)
    assert presentation["renderVersion"] == PLEDGE_V1_RENDER_VERSION
    assert "giroCode" not in presentation and "issuerLogo" not in presentation
    with pytest.raises(DomainInvariantError) as error:
        replace(old, giro_code=current.giro_code)
    assert code_of(error) == "donation_pledge_document_payload_invalid"
    with pytest.raises(DomainInvariantError) as error:
        replace(current, giro_code=None)
    assert code_of(error) == "donation_pledge_document_payload_invalid"


def test_the_pledge_prints_what_the_girocode_holds() -> None:
    presentation = pledge_render_payload(pledge())
    assert presentation["renderVersion"] == PLEDGE_RENDER_VERSION
    giro = presentation["giroCode"]
    assert isinstance(giro, dict)
    assert giro == {
        "file": "girocode.svg",
        "size": 40.0,
        "beneficiary": "Förderverein Lions Club Musterstadt e. V.",
        "iban": "DE02 1203 0000 0000 2020 51",
        "bic": "BYLADEM1001",
        "amount": "50,00 €",
        "reference": "Spende SP26-0001",
    }
    assert presentation["issuerLogo"] is None
    assert presentation["bodyLogo"] is None
