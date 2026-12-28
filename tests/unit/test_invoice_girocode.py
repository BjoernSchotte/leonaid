"""The GiroCode (EPC069-12) of every newly issued invoice.

Hand-written payloads, the snapshot round trip, the guards that keep code
and invoice consistent, and a ZXing decode of the rendered QR code. The
IBANs are published example accounts.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

import pytest

from leonaid.adapters.typst import cancellation_render_payload, render_payload
from leonaid.adapters.typst.document_assets import girocode_svg
from leonaid.application.invoice_documents import InvoiceDocumentSnapshot
from leonaid.domain.commitments import Money
from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.girocode import parse_payload
from leonaid.domain.invoices import (
    Invoice,
    InvoicePaymentDetailsSnapshot,
    InvoiceProfile,
)
from tests.unit.invoice_builders import (
    ADMIN_ID,
    INVOICE_ID,
    ISSUED_AT,
    commitment,
    profile,
)
from tests.unit.test_girocode import decode_svg
from tests.unit.test_invoice_cancellation_documents import document as cancellation

HOLDER = "Lions Hilfswerk LeonAid Golden e.V."


def issue(
    invoice_profile: InvoiceProfile | None = None, number: str = "KT26-0004"
) -> Invoice:
    return Invoice.issue(
        id=INVOICE_ID,
        number=number,
        commitment=commitment(),
        profile=invoice_profile or profile(),
        approved_by_user_id=ADMIN_ID,
        issued_at=ISSUED_AT,
        service_on=date(2026, 11, 15),
    )


def with_account(bic: str | None, iban: str = "DE89370400440532013000"):  # type: ignore[no-untyped-def]
    base = profile()
    return replace(
        base,
        payment_details=InvoicePaymentDetailsSnapshot(
            account_holder=HOLDER, iban=iban, bic=bic
        ),
    )


def code_of(error: pytest.ExceptionInfo[DomainInvariantError]) -> str:
    return error.value.code


def test_an_issued_invoice_freezes_its_girocode() -> None:
    assert issue().payment_details.giro_code == (
        "BCD\n002\n1\nSCT\nCOBADEFFXXX\n"
        "Lions Hilfswerk LeonAid Golden e.V.\n"
        "DE89370400440532013000\nEUR108.00\n\n\nKT26-0004"
    )


def test_without_a_bic_the_element_stays_empty() -> None:
    assert issue(with_account(None)).payment_details.giro_code == (
        "BCD\n002\n1\nSCT\n\n"
        "Lions Hilfswerk LeonAid Golden e.V.\n"
        "DE89370400440532013000\nEUR108.00\n\n\nKT26-0004"
    )


def test_the_remittance_is_exactly_the_payment_reference() -> None:
    invoice = issue(number="KT26-12345")
    fields = parse_payload(invoice.payment_details.giro_code or "")
    assert invoice.payment_reference == "KT26-12345"
    assert fields.remittance == invoice.payment_reference
    assert fields.amount == "EUR108.00"
    assert fields.beneficiary_name == HOLDER
    assert fields.iban == "DE89370400440532013000"
    assert fields.bic == "COBADEFFXXX"
    assert (fields.purpose, fields.structured_reference, fields.information) == (
        "",
        "",
        "",
    )


@pytest.mark.parametrize(
    ("minor", "amount"),
    ((1, "EUR0.01"), (1_250, "EUR12.50"), (99_999_999_999, "EUR999999999.99")),
)
def test_the_amount_is_the_gross_total(minor: int, amount: str) -> None:
    details = with_account("COBADEFFXXX").payment_details
    assert details is not None
    coded = details.with_giro_code(
        amount=Money(minor, "EUR"), payment_reference="KT26-0001"
    )
    assert parse_payload(coded.giro_code or "").amount == amount


def test_no_girocode_without_a_transfer_to_ask_for() -> None:
    details = with_account("COBADEFFXXX").payment_details
    assert details is not None
    assert (
        details.with_giro_code(amount=Money(0, "EUR"), payment_reference="KT1")
    ).giro_code is None
    # An IBAN with wrong check digits from an older configuration still
    # issues, but never as a scannable transfer to a wrong account.
    wrong = with_account("COBADEFFXXX", iban="DE89370400440532013001")
    assert issue(wrong).payment_details.giro_code is None


def test_the_snapshot_round_trips_and_old_snapshots_keep_their_form() -> None:
    invoice = issue()
    snapshot = InvoiceDocumentSnapshot.from_invoice(invoice)
    payload = json.loads(json.dumps(snapshot.payload()))
    assert InvoiceDocumentSnapshot.from_payload(payload) == snapshot
    details = dict(payload["paymentDetails"])
    del details["giroCode"]
    old = InvoiceDocumentSnapshot.from_payload({**payload, "paymentDetails": details})
    assert old.payment_details.giro_code is None
    assert old.payload()["paymentDetails"] == details
    presentation = render_payload(old)
    assert "giroCode" not in presentation
    assert presentation["paymentDetails"] == {
        "accountHolder": HOLDER,
        "iban": "DE89 3704 0044 0532 0130 00",
        "bic": "COBADEFFXXX",
    }


def test_a_girocode_that_differs_from_the_invoice_is_refused() -> None:
    invoice = issue()
    other = replace(invoice.payment_details, giro_code=None).with_giro_code(
        amount=Money(10_801, "EUR"), payment_reference=invoice.payment_reference
    )
    with pytest.raises(DomainInvariantError) as error:
        replace(invoice, payment_details=other)
    assert code_of(error) == "invoice_payment_girocode_invalid"
    renamed = replace(invoice.payment_details, giro_code=None).with_giro_code(
        amount=invoice.gross, payment_reference="KT26-9999"
    )
    with pytest.raises(DomainInvariantError) as error:
        replace(InvoiceDocumentSnapshot.from_invoice(invoice), payment_details=renamed)
    assert code_of(error) == "invoice_payment_girocode_invalid"
    with pytest.raises(DomainInvariantError) as error:
        replace(
            invoice.payment_details,
            iban="DE02120300000000202051",
        )
    assert code_of(error) == "invoice_payment_girocode_invalid"


def test_the_invoice_prints_what_the_girocode_holds() -> None:
    presentation = render_payload(InvoiceDocumentSnapshot.from_invoice(issue()))
    assert presentation["giroCode"] == {
        "file": "girocode.svg",
        "size": 40.0,
        "beneficiary": HOLDER,
        "iban": "DE89 3704 0044 0532 0130 00",
        "bic": "COBADEFFXXX",
        "amount": "108,00 EUR",
        "reference": "KT26-0004",
    }


@pytest.mark.parametrize("bic", ("COBADEFFXXX", None))
def test_the_invoice_qr_code_decodes_byte_for_byte(bic: str | None) -> None:
    payload = issue(with_account(bic)).payment_details.giro_code
    assert payload is not None
    found = decode_svg(girocode_svg(payload))
    assert len(found) == 1
    assert found[0].bytes == payload.encode("utf-8")
    assert found[0].ec_level == "M"
    assert parse_payload(found[0].text).bic == (bic or "")


def test_a_cancellation_carries_no_girocode() -> None:
    document = cancellation()
    assert "giroCode" not in json.dumps(document.payload())
    assert "giroCode" not in cancellation_render_payload(document)
