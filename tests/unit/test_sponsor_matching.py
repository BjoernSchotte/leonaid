from __future__ import annotations

import asyncio
import json
from pathlib import Path
from uuid import UUID

import pytest

from leonaid.application.crm import (
    CompanyData,
    CompanyRecord,
    PersonData,
    PersonRecord,
    PostalAddress,
)
from leonaid.application.crm_matching import (
    candidate_company_query,
    company_base_key,
    company_match_key,
    company_matches,
    find_company_candidates,
    normalize_match_name,
    person_match_key,
    person_matches,
)
from leonaid.application.sponsor_matching import (
    SponsorDraft,
    SponsorMatchStatus,
    match_status,
)

GOLDEN_DATASET = (
    Path(__file__).parents[1] / "fixtures" / "golden" / "v1" / "dataset.json"
)


def test_match_key_normalizes_unicode_legal_form_whitespace_and_case() -> None:
    variants = (
        "Bäckerei Sonnenseite KG",
        "  BAECKEREI   SONNENSEITE K.G. ",
        "Bäckerei\u0308 Sonnenseite kg",
    )

    assert {normalize_match_name(value) for value in variants} == {
        "baeckerei sonnenseite kg"
    }
    assert candidate_company_query(variants[0]) == "sonnenseite"
    assert normalize_match_name("Ångström & Söhne") == "angstroem soehne"


def test_draft_uses_company_or_full_person_name_as_the_only_match_key() -> None:
    company = SponsorDraft(
        company_name=" Löwen-Apotheke GmbH ",
        given_name="Andere",
        family_name="Kontaktperson",
        email="kontakt@example.invalid",
        postal_code="48143",
    )
    person = SponsorDraft(
        given_name=" Max ",
        family_name=" MUSTERMANN ",
        email="anderes-postfach@example.invalid",
    )

    assert company.normalized_key == "loewen apotheke gmbh"
    assert person.normalized_key == "max mustermann"
    assert company.postal_code == "48143"
    with pytest.raises(ValueError, match="Vorname und Nachname"):
        SponsorDraft(given_name="Nurvorname")
    with pytest.raises(ValueError, match="Firmenkontakt"):
        SponsorDraft(
            company_name="Löwen-Apotheke GmbH",
            email="kontakt@example.invalid",
        )


def test_match_status_is_explicit_for_zero_one_and_multiple_candidates() -> None:
    assert match_status(0) is SponsorMatchStatus.NO_MATCH
    assert match_status(1) is SponsorMatchStatus.SINGLE_MATCH
    assert match_status(2) is SponsorMatchStatus.AMBIGUOUS_MATCH
    with pytest.raises(ValueError, match="nicht negativ"):
        match_status(-1)


def test_golden_company_and_person_conflicts_match_only_the_primary_key() -> None:
    dataset = json.loads(GOLDEN_DATASET.read_text(encoding="utf-8"))
    companies = tuple(
        CompanyRecord(
            twenty_id=UUID(item["id"]),
            data=CompanyData(
                name=item["name"],
                address=PostalAddress(
                    postal_code=item["postalCode"],
                    city=item["city"],
                ),
            ),
        )
        for item in dataset["companies"]
    )
    people = tuple(
        PersonRecord(
            twenty_id=UUID(item["id"]),
            data=PersonData(
                given_name=item["givenName"],
                family_name=item["familyName"],
                email=item["email"],
                company_twenty_id=(
                    UUID(item["companyId"]) if item["companyId"] is not None else None
                ),
            ),
        )
        for item in dataset["persons"]
    )
    company_scenario, person_scenario = dataset["matchScenarios"]

    company_result = company_matches(
        companies,
        company_scenario["normalizedKey"],
    )
    person_key = normalize_match_name(
        f"{person_scenario['input']['givenName']} "
        f"{person_scenario['input']['familyName']}"
    )
    person_result = person_matches(people, person_key)

    assert [str(item.twenty_id) for item in company_result] == (
        company_scenario["expectedCompanyIds"]
    )
    assert {str(item.twenty_id) for item in person_result} == set(
        person_scenario["expectedPersonIds"]
    )
    assert match_status(len(company_result)) is SponsorMatchStatus.SINGLE_MATCH
    assert match_status(len(person_result)) is SponsorMatchStatus.AMBIGUOUS_MATCH


def test_stored_match_keys_equal_the_draft_keys_for_every_spelling_variant() -> None:
    company = SponsorDraft(company_name="Großbäckerei Übermut K.G.")
    person = SponsorDraft(given_name="Jürgen", family_name="Müller-Lüdenscheidt")

    # The CRM adapter stores exactly these keys; lookups compare them verbatim.
    assert company_match_key("GROSSBAECKEREI uebermut kg") == company.normalized_key
    assert (
        company_match_key("Großbäckerei Übermut K.G.") == "grossbaeckerei uebermut kg"
    )
    assert person_match_key("JUERGEN", "Mueller Luedenscheidt") == person.normalized_key
    assert person_match_key("", "") == ""
    # The ASCII-folded token is the name-search fallback for unkeyed records.
    assert candidate_company_query("Großbäckerei Übermut K.G.") == "grossbaeckerei"


@pytest.mark.parametrize(
    ("name", "base"),
    [
        ("Baeckerei Sonnenseite", "baeckerei sonnenseite"),
        ("Bäckerei Sonnenseite KG", "baeckerei sonnenseite"),
        ("Bäckerei Sonnenseite K. G.", "baeckerei sonnenseite"),
        ("Müller GmbH & Co. KG", "mueller"),
        ("Müller UG (haftungsbeschränkt)", "mueller"),
        ("Sportfreunde Stein e.V.", "sportfreunde stein"),
        ("KG Stein", "kg stein"),
        ("AG", "ag"),
        ("Verlag", "verlag"),
    ],
)
def test_base_key_drops_only_trailing_legal_forms(name: str, base: str) -> None:
    assert company_base_key(name) == base


def test_similar_companies_differ_only_in_the_legal_form() -> None:
    def company(number: int, name: str) -> CompanyRecord:
        return CompanyRecord(twenty_id=UUID(int=number), data=CompanyData(name=name))

    stored = (
        company(1, "Müller"),
        company(2, "Müller GmbH"),
        company(3, "Mueller OHG"),
        company(4, "Müller Bau GmbH"),
        company(5, "Müllerei GmbH"),
    )
    # Created in the CRM since the last key repair: found by name only.
    unkeyed = company(6, "Bäckerei Sonnenseite KG")

    class Crm:
        async def search_companies(
            self, name_query: str, *, correlation_id: str
        ) -> tuple[CompanyRecord, ...]:
            return tuple(
                item
                for item in (*stored, unkeyed)
                if name_query in item.data.name.casefold()
            )

        async def find_companies_by_match_key(
            self, match_key: str, *, correlation_id: str
        ) -> tuple[CompanyRecord, ...]:
            return tuple(
                item
                for item in stored
                if company_match_key(item.data.name) == match_key
            )

        async def find_companies_by_match_key_prefix(
            self, match_key: str, *, correlation_id: str
        ) -> tuple[CompanyRecord, ...]:
            return tuple(
                item
                for item in stored
                if company_match_key(item.data.name).startswith(f"{match_key} ")
            )

    def similar(name: str) -> list[str]:
        found = asyncio.run(find_company_candidates(Crm(), name, correlation_id="test"))
        assert not (found.exact and found.similar)
        return [item.data.name for item in found.similar]

    assert similar("Mueller") == []
    assert similar("Mueller Bau") == ["Müller Bau GmbH"]
    assert similar("Müller GbR") == ["Müller GmbH", "Mueller OHG", "Müller"]
    # An exact match needs no hint.
    assert similar("Müller GmbH") == []
    assert similar("Baeckerei Sonnenseite") == ["Bäckerei Sonnenseite KG"]
    assert similar("Sonnenseite Bäckerei UG (haftungsbeschränkt)") == []
    assert similar("Bäckerei Sonnenseite UG (haftungsbeschränkt)") == [
        "Bäckerei Sonnenseite KG"
    ]
    assert similar("Meier") == []
