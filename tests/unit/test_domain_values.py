from __future__ import annotations

import json
from pathlib import Path

from pytest import raises

from leonaid.domain.errors import DomainInvariantError
from leonaid.domain.identifiers import EntityId
from leonaid.domain.platform import PlatformIdentity

ROOT = Path(__file__).resolve().parents[2]


def test_entity_ids_accept_real_golden_domain_objects() -> None:
    dataset = json.loads(
        (ROOT / "tests/fixtures/golden/v1/dataset.json").read_text(encoding="utf-8")
    )

    values = (
        dataset["users"][0]["id"],
        dataset["actions"][0]["id"],
        dataset["companies"][0]["id"],
        dataset["invoices"][0]["id"],
    )

    assert [str(EntityId.parse(value)) for value in values] == list(values)


def test_entity_id_rejects_non_uuid4() -> None:
    with raises(DomainInvariantError) as captured:
        EntityId.parse("00000000-0000-0000-0000-000000000000")

    assert captured.value.code == "entity_id_version_invalid"


def test_platform_identity_enforces_stable_contract_versions() -> None:
    identity = PlatformIdentity(
        service="leonaid-api",
        release="0.0.0",
        api_version="v1",
    )

    assert identity.service == "leonaid-api"

    with raises(DomainInvariantError) as captured:
        PlatformIdentity(
            service="LeonAid API",
            release="next",
            api_version="latest",
        )

    assert captured.value.code == "service_name_invalid"


def test_platform_identity_accepts_releases_and_edge_builds_only() -> None:
    for release in ("2026.12.5", "0.0.0", "edge-6a8cc33", "edge-" + "a" * 40):
        assert PlatformIdentity("leonaid-api", release, "v1").release == release

    for release in ("next", "edge-", "edge-XYZ1234", "edge-abc", "1.2", "v2026.12.5"):
        with raises(DomainInvariantError) as captured:
            PlatformIdentity("leonaid-api", release, "v1")
        assert captured.value.code == "release_version_invalid"
