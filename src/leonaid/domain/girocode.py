"""The GiroCode: an EPC QR code for a SEPA credit transfer.

Follows EPC069-12 ("Quick Response Code: Guidelines to Enable Data Capture
for the Initiation of a SEPA Credit Transfer", version 3.1):

==  ===============================  ==========================================
 #  Element                          Value here
==  ===============================  ==========================================
 1  Service tag                      ``BCD``
 2  Version                          ``002`` (the BIC is optional in the EEA)
 3  Character set                    ``1`` (UTF-8)
 4  Identification                   ``SCT``
 5  BIC                              the configured BIC, else empty
 6  Name of the beneficiary          the account holder, at most 70 characters
 7  IBAN                             without spaces, checksum verified
 8  Amount                           ``EUR`` + 0.01 … 999999999.99, else empty
 9  Purpose code                     empty
10  Structured remittance reference  empty
11  Unstructured remittance          ``Spende <pledge number>``, at most 140
12  Beneficiary to originator info   omitted
==  ===============================  ==========================================

Elements are separated by a line feed; the last populated element is not
followed by a separator. The whole payload is at most 331 bytes and is
encoded with error correction level M.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from leonaid.domain.commitments import Money
from leonaid.domain.errors import DomainInvariantError

SERVICE_TAG = "BCD"
VERSION = "002"
CHARACTER_SET_UTF8 = "1"
IDENTIFICATION = "SCT"
MAX_NAME = 70
MAX_REMITTANCE = 140
MAX_PAYLOAD_BYTES = 331
MAX_AMOUNT_MINOR = 99_999_999_999
_IBAN_SHAPE = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")
_BIC_SHAPE = re.compile(r"^[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?$")


def _error(code: str, message: str) -> DomainInvariantError:
    return DomainInvariantError(f"girocode_{code}", message)


def normalized_iban(value: str) -> str:
    """The IBAN in electronic form: no spaces, upper case."""

    return "".join(value.split()).upper()


def iban_checksum_valid(value: str) -> bool:
    """ISO 13616 / ISO 7064 MOD 97-10 on the electronic form."""

    iban = normalized_iban(value)
    if _IBAN_SHAPE.fullmatch(iban) is None:
        return False
    rearranged = iban[4:] + iban[:4]
    return int("".join(str(int(character, 36)) for character in rearranged)) % 97 == 1


def iban_label(value: str) -> str:
    """The IBAN in paper form: groups of four characters."""

    iban = normalized_iban(value)
    return " ".join(iban[index : index + 4] for index in range(0, len(iban), 4))


def _single_line(value: str) -> str:
    return " ".join(value.split())


def epc_amount(amount: Money) -> str:
    """``EUR12.50`` from 1250 minor units: two decimals, a point, no
    grouping, no leading zeros."""

    if amount.currency != "EUR":
        raise _error("currency_unsupported", "Ein GiroCode lautet auf Euro.")
    if not 1 <= amount.amount_minor <= MAX_AMOUNT_MINOR:
        raise _error(
            "amount_invalid",
            "Der Betrag eines GiroCodes liegt zwischen 0,01 € und 999.999.999,99 €.",
        )
    major, minor = divmod(amount.amount_minor, 100)
    return f"EUR{major}.{minor:02d}"


@dataclass(frozen=True, slots=True)
class GiroCode:
    """The data of one credit transfer, normalised and checked."""

    beneficiary_name: str
    iban: str
    bic: str | None
    amount: Money | None
    remittance: str

    def __post_init__(self) -> None:
        name = _single_line(self.beneficiary_name)[:MAX_NAME].rstrip()
        if not name:
            raise _error("name_missing", "Der GiroCode benötigt einen Empfänger.")
        iban = normalized_iban(self.iban)
        if not iban_checksum_valid(iban):
            raise _error(
                "iban_invalid",
                "Die IBAN des Spendenkontos ist ungültig (Prüfziffer).",
            )
        bic = normalized_iban(self.bic) if self.bic else None
        if bic is not None and _BIC_SHAPE.fullmatch(bic) is None:
            raise _error("bic_invalid", "Die BIC des Spendenkontos ist ungültig.")
        remittance = _single_line(self.remittance)[:MAX_REMITTANCE].rstrip()
        if self.amount is not None:
            epc_amount(self.amount)
        object.__setattr__(self, "beneficiary_name", name)
        object.__setattr__(self, "iban", iban)
        object.__setattr__(self, "bic", bic)
        object.__setattr__(self, "remittance", remittance)
        # A long name of multi-byte characters could pass 331 bytes: the
        # name gives way, character by character, never the IBAN or amount.
        while len(self.payload().encode("utf-8")) > MAX_PAYLOAD_BYTES:
            shorter = self.beneficiary_name[:-1].rstrip()
            if not shorter:
                raise _error(
                    "payload_too_long", "Der GiroCode wird länger als 331 Bytes."
                )
            object.__setattr__(self, "beneficiary_name", shorter)

    @classmethod
    def for_donation(
        cls,
        *,
        account_holder: str,
        iban: str,
        bic: str | None,
        amount: Money | None,
        pledge_number: str,
    ) -> GiroCode:
        return cls(
            beneficiary_name=account_holder,
            iban=iban,
            bic=bic,
            amount=amount,
            remittance=f"Spende {pledge_number}",
        )

    @classmethod
    def for_invoice(
        cls,
        *,
        account_holder: str,
        iban: str,
        bic: str | None,
        amount: Money,
        payment_reference: str,
    ) -> GiroCode:
        """The transfer the invoice asks for: its gross total, and as the
        remittance exactly the payment reference the invoice tells the payer
        to quote."""

        return cls(
            beneficiary_name=account_holder,
            iban=iban,
            bic=bic,
            amount=amount,
            remittance=payment_reference,
        )

    def payload(self) -> str:
        elements = [
            SERVICE_TAG,
            VERSION,
            CHARACTER_SET_UTF8,
            IDENTIFICATION,
            self.bic or "",
            self.beneficiary_name,
            self.iban,
            epc_amount(self.amount) if self.amount is not None else "",
            "",  # purpose code
            "",  # structured remittance reference
            self.remittance,
        ]
        # The last populated element ends the payload.
        while elements and elements[-1] == "":
            elements.pop()
        return "\n".join(elements)


@dataclass(frozen=True, slots=True)
class GiroCodeFields:
    """A payload read back into its elements (tests, verification)."""

    service_tag: str
    version: str
    character_set: str
    identification: str
    bic: str
    beneficiary_name: str
    iban: str
    amount: str
    purpose: str
    structured_reference: str
    remittance: str
    information: str


def parse_payload(payload: str) -> GiroCodeFields:
    """Split an EPC payload (LF or CR LF) into its twelve elements."""

    lines = payload.replace("\r\n", "\n").split("\n")
    if len(lines) > 12:
        raise _error("payload_invalid", "Der GiroCode hat zu viele Elemente.")
    lines += [""] * (12 - len(lines))
    return GiroCodeFields(*lines)
