"""`./leonaid upgrade VERSION`: release download check, pin merge, change plan."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tools.pilot_release.upgrade import (
    IMAGE_KEYS,
    PIN_KEYS,
    UpgradeError,
    compose_targets,
    digest_only,
    image_plan,
    merge_pins,
    parse_pins,
    parse_states,
    plan,
    verify_assets,
)

TAG = "v2026.12.5"
COMMIT = "a" * 40
DIGEST = "b" * 64


def pins(version: str = "2026.12.5", commit: str = COMMIT) -> dict[str, str]:
    values = {"LEONAID_SERVICE_VERSION": version, "LEONAID_RELEASE_COMMIT": commit}
    for key in PIN_KEYS[2:]:
        name = (
            key.removeprefix("LEONAID_")
            .removesuffix("_IMAGE")
            .lower()
            .replace("_", "-")
        )
        values[key] = f"ghcr.io/bjoernschotte/leonaid/{name}:{version}@sha256:{DIGEST}"
    return values


def write_release(directory: Path, *, images: dict[str, str] | None = None) -> None:
    values = pins() if images is None else images
    (directory / "release-images.env").write_text(
        "".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8"
    )
    for name in ("release-manifest.json", "release-manifest-cms.json"):
        (directory / name).write_text(
            json.dumps({"version": "2026.12.5", "gitCommit": COMMIT}), encoding="utf-8"
        )
    write_sums(directory)


def write_sums(directory: Path, names: tuple[str, ...] | None = None) -> None:
    names = names or (
        "release-images.env",
        "release-manifest.json",
        "release-manifest-cms.json",
    )
    (directory / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256((directory / name).read_bytes()).hexdigest()}  {name}\n"
            for name in names
        ),
        encoding="utf-8",
    )


def test_verify_assets_returns_the_release_commit(tmp_path: Path) -> None:
    write_release(tmp_path)
    assert verify_assets(tmp_path, TAG) == (TAG, COMMIT)


def test_verify_assets_refuses_a_changed_file(tmp_path: Path) -> None:
    write_release(tmp_path)
    with (tmp_path / "release-manifest.json").open("a", encoding="utf-8") as handle:
        handle.write(" ")
    with pytest.raises(UpgradeError, match="SHA-256 mismatch"):
        verify_assets(tmp_path, TAG)


def test_verify_assets_refuses_incomplete_sums(tmp_path: Path) -> None:
    write_release(tmp_path)
    write_sums(tmp_path, ("release-images.env", "release-manifest.json"))
    with pytest.raises(UpgradeError, match="does not cover"):
        verify_assets(tmp_path, TAG)


def test_verify_assets_refuses_another_version(tmp_path: Path) -> None:
    write_release(tmp_path)
    with pytest.raises(UpgradeError, match="not 2026.12.6"):
        verify_assets(tmp_path, "v2026.12.6")


@pytest.mark.parametrize("tag", ["2026.12.5", "v2026.13.1", "v2026.12.5-rc1", "latest"])
def test_verify_assets_refuses_a_malformed_tag(tmp_path: Path, tag: str) -> None:
    write_release(tmp_path)
    with pytest.raises(UpgradeError, match="not a release tag"):
        verify_assets(tmp_path, tag)


@pytest.mark.parametrize(
    "image",
    [
        "ghcr.io/bjoernschotte/leonaid/core:2026.12.5",
        f"ghcr.io/x/core:2026.12.5@sha256:{DIGEST}$(id)",
        f"ghcr.io/x/core:2026.12.5@sha256:{DIGEST} extra",
    ],
)
def test_verify_assets_refuses_an_unpinned_or_unsafe_image(
    tmp_path: Path, image: str
) -> None:
    values = pins()
    values["LEONAID_CORE_IMAGE"] = image
    write_release(tmp_path, images=values)
    with pytest.raises(UpgradeError, match="LEONAID_CORE_IMAGE"):
        verify_assets(tmp_path, TAG)


def test_parse_pins_refuses_unknown_and_missing_keys() -> None:
    with pytest.raises(UpgradeError, match="unknown key"):
        parse_pins("LEONAID_SECRET_KEY=x\n")
    with pytest.raises(UpgradeError, match="lacks"):
        parse_pins("LEONAID_SERVICE_VERSION=2026.12.5\n")


def test_merge_pins_replaces_only_pin_lines_and_appends_missing() -> None:
    old = pins("2026.12.4", "c" * 40)
    env = "\n".join(
        [
            "# operator file",
            "LEONAID_SECRET_KEY=keep-me",
            *(
                f"{key}={value}"
                for key, value in old.items()
                if key != "LEONAID_CAMPAIGN_SITE_IMAGE"
            ),
            "LEONAID_CLUB_NAME=Club",
        ]
    )
    merged = merge_pins(env, pins())
    lines = merged.splitlines()
    assert lines[0] == "# operator file"
    assert "LEONAID_SECRET_KEY=keep-me" in lines
    assert "LEONAID_CLUB_NAME=Club" in lines
    for key, value in pins().items():
        expected = digest_only(value) if key in IMAGE_KEYS else value
        assert lines.count(f"{key}={expected}") == 1
    assert "2026.12.4" not in merged
    assert lines[-1].startswith("LEONAID_CAMPAIGN_SITE_IMAGE=")
    assert merge_pins(merged, pins()) == merged


def test_merge_pins_writes_images_by_digest_alone() -> None:
    # Two releases with the same image digest under different tags give the
    # same pin line, so Compose does not recreate the container.
    first = merge_pins("", pins("2026.12.4"))
    second = merge_pins(first, pins("2026.12.5"))
    image_lines = [line for line in second.splitlines() if "_IMAGE=" in line]
    assert image_lines == [line for line in first.splitlines() if "_IMAGE=" in line]
    assert f"LEONAID_CORE_IMAGE=ghcr.io/bjoernschotte/leonaid/core@sha256:{DIGEST}" in (
        image_lines
    )
    assert "LEONAID_SERVICE_VERSION=2026.12.5" in second.splitlines()


@pytest.mark.parametrize(
    ("image", "expected"),
    [
        (f"ghcr.io/x/core:main@sha256:{DIGEST}", f"ghcr.io/x/core@sha256:{DIGEST}"),
        (f"ghcr.io/x/core@sha256:{DIGEST}", f"ghcr.io/x/core@sha256:{DIGEST}"),
        (
            f"localhost:5000/x/core:1@sha256:{DIGEST}",
            f"localhost:5000/x/core@sha256:{DIGEST}",
        ),
        (
            f"localhost:5000/core@sha256:{DIGEST}",
            f"localhost:5000/core@sha256:{DIGEST}",
        ),
        ("core:latest", "core:latest"),
    ],
)
def test_digest_only_drops_the_tag_and_keeps_registry_ports(
    image: str, expected: str
) -> None:
    assert digest_only(image) == expected


def test_verify_assets_accepts_images_pinned_by_digest_alone(tmp_path: Path) -> None:
    values = {
        key: digest_only(value) if key in IMAGE_KEYS else value
        for key, value in pins().items()
    }
    write_release(tmp_path, images=values)
    assert verify_assets(tmp_path, TAG) == (TAG, COMMIT)


def test_compose_targets_reads_decisive_services() -> None:
    configuration = {
        "services": {
            "api": {"image": "core@x"},
            "twenty-server": {"image": "twenty@y"},
            "web": {"image": "web@z"},
        }
    }
    assert compose_targets(configuration) == {
        "api": "core@x",
        "twenty-server": "twenty@y",
        "web": "web@z",
    }


def test_plan_skips_unchanged_components_only() -> None:
    states = parse_states(
        "\n".join(
            [
                "api sha256:old sha256:new",
                "worker sha256:old sha256:new",
                "core-postgres sha256:pg sha256:pg",
                "twenty-server sha256:t sha256:t",
                "twenty-worker sha256:t sha256:t",
                "twenty-postgres sha256:pg sha256:pg",
                "twenty-redis sha256:v sha256:v",
                "rustfs sha256:r sha256:r2",
                "campaign-site sha256:c sha256:c",
            ]
        )
    )
    assert plan(states) == {"core": True, "twenty": False, "rustfs": True, "cms": False}


def test_plan_treats_unknown_as_changed() -> None:
    states = parse_states(
        "twenty-server - sha256:t\ntwenty-worker sha256:t sha256:t\ncampaign-site sha256:c -\n"
    )
    result = plan(states)
    assert result["twenty"] is True
    assert result["cms"] is True


def test_plan_without_a_component_has_nothing_to_migrate() -> None:
    assert plan(parse_states("rustfs sha256:r sha256:r\n"))["cms"] is False


def test_plan_treats_a_missing_service_line_as_changed() -> None:
    states = parse_states(
        "twenty-server sha256:t sha256:t\n"
        "twenty-worker sha256:t sha256:t\n"
        "twenty-postgres sha256:pg sha256:pg\n"
    )
    assert plan(states)["twenty"] is True


def test_image_plan_lists_changed_and_unchanged_images_of_the_stack() -> None:
    states = parse_states(
        "\n".join(
            [
                "api sha256:c sha256:c",
                "worker sha256:c sha256:c",
                "web sha256:w sha256:w2",
                "pwa sha256:p sha256:p",
                "public sha256:u sha256:u",
                "proxy sha256:x sha256:x",
                "survey-validator - sha256:s",
                "twenty-server sha256:t sha256:t",
            ]
        )
    )
    # No campaign-site line: the stack runs no CMS, so it is not listed.
    assert image_plan(states) == {
        "core": False,
        "web": True,
        "pwa": False,
        "public": False,
        "proxy": False,
        "survey-validator": True,
    }
    # Core is unchanged only when both of its services run the release image.
    worker_behind = parse_states("api sha256:c sha256:c\nworker sha256:o sha256:c\n")
    assert image_plan(worker_behind) == {"core": True}


def test_parse_states_refuses_malformed_lines() -> None:
    with pytest.raises(UpgradeError):
        parse_states("api sha256:a\n")


def edge_pins(version: str = "edge-aaaaaaa") -> dict[str, str]:
    values = pins(version)
    for key in PIN_KEYS[2:]:
        values[key] = values[key].replace(":2026.12.5@", ":edge@")
    return values


def write_edge(directory: Path, version: str = "edge-aaaaaaa") -> None:
    write_release(directory, images=edge_pins(version))
    for name in ("release-manifest.json", "release-manifest-cms.json"):
        (directory / name).write_text(
            json.dumps({"version": version, "gitCommit": COMMIT}), encoding="utf-8"
        )
    write_sums(directory)


def test_verify_assets_accepts_the_edge_channel_and_one_edge_build(
    tmp_path: Path,
) -> None:
    write_edge(tmp_path)
    assert verify_assets(tmp_path, "edge") == ("edge-aaaaaaa", COMMIT)
    assert verify_assets(tmp_path, "edge-aaaaaaa") == ("edge-aaaaaaa", COMMIT)
    with pytest.raises(UpgradeError, match="not edge-aaaaaab"):
        verify_assets(tmp_path, "edge-aaaaaab")


def test_verify_assets_refuses_an_edge_version_of_another_commit(
    tmp_path: Path,
) -> None:
    write_edge(tmp_path, "edge-bbbbbbb")
    with pytest.raises(UpgradeError, match="not edge-<shortsha>"):
        verify_assets(tmp_path, "edge")


def test_verify_assets_refuses_an_edge_build_for_a_tag(tmp_path: Path) -> None:
    write_edge(tmp_path)
    with pytest.raises(UpgradeError, match="not 2026.12.5"):
        verify_assets(tmp_path, TAG)
