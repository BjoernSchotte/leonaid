"""Tests of the edge campaign page seed (tools/deploy/edge_campaign_seed.py)."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.deploy import edge_campaign_seed as seed  # noqa: E402

ACTION = "267b6a5e-c820-475c-969d-ea7c253f417e"


def page(files: dict[str, bytes]) -> dict[str, Any]:
    media = [
        {
            "id": f"01M7GMYJMFPWNKNT8WGRRXK1{index:02d}",
            "storage_key": key,
            "author_id": "prod-user",
            "mime_type": "image/png",
        }
        for index, key in enumerate(sorted(files))
    ]
    return {
        "action_id": ACTION,
        "tables": {
            "media": media,
            "ec_campaign_pages": [{"id": "p", "author_id": "prod-user"}],
            "leonaid_campaign_media": [{"media_id": m["id"]} for m in media],
            "revisions": [{"id": "r", "author_id": "prod-user"}],
        },
    }


def mount(manifests: dict[str, str], directory: Path) -> None:
    """What the projected volume shows the Job: every key as a file."""
    for text in manifests.values():
        body = json.loads(text.split("\n", 1)[1])
        for key, value in (body.get("data") or {}).items():
            (directory / key).write_text(value, encoding="utf-8")
        for key, value in (body.get("binaryData") or {}).items():
            (directory / key).write_bytes(base64.b64decode(value))


class PackTest(unittest.TestCase):
    def test_round_trip_splits_large_files_and_drops_authors(self) -> None:
        files = {"big.png": bytes(range(256)) * 12000, "small.png": b"logo"}
        manifests = seed.pack(page(files), files)
        for name, text in manifests.items():
            body = json.loads(text.split("\n", 1)[1])
            self.assertLess(len(json.dumps(body)), 1024 * 1024, name)
        with tempfile.TemporaryDirectory() as directory:
            mount(manifests, Path(directory))
            loaded, blobs = seed.load(Path(directory))
        self.assertEqual(blobs, files)
        for rows in loaded["tables"].values():
            for row in rows:
                self.assertIsNone(row.get("author_id", None))
        manifest = json.loads(
            json.loads(manifests["edge-campaign.yaml"].split("\n", 1)[1])["data"][
                "manifest.json"
            ]
        )
        self.assertGreater(len(manifest["big.png"]["parts"]), 3)

    def test_load_refuses_a_corrupt_chunk(self) -> None:
        files = {"a.png": b"x" * 10}
        manifests = seed.pack(page(files), files)
        with tempfile.TemporaryDirectory() as directory:
            mount(manifests, Path(directory))
            part = json.loads((Path(directory) / "manifest.json").read_text())["a.png"][
                "parts"
            ][0]
            (Path(directory) / part).write_bytes(b"y" * 10)
            with self.assertRaises(ValueError):
                seed.load(Path(directory))

    def test_pack_needs_every_file(self) -> None:
        with self.assertRaises(ValueError):
            seed.pack(page({"a.png": b"1", "b.png": b"2"}), {"a.png": b"1"})

    def test_sha_is_of_the_whole_file(self) -> None:
        files = {"a.png": b"abc" * 400000}
        text = seed.pack(page(files), files)["edge-campaign.yaml"]
        manifest = json.loads(
            json.loads(text.split("\n", 1)[1])["data"]["manifest.json"]
        )
        self.assertEqual(
            manifest["a.png"]["sha256"], hashlib.sha256(files["a.png"]).hexdigest()
        )


class ExportTest(unittest.TestCase):
    def test_reads_only_the_published_page_of_the_action(self) -> None:
        sql = seed.export_sql(ACTION)
        self.assertIn(f"action_id = '{ACTION}'", sql)
        self.assertIn("status = 'published'", sql)
        for table in ("users", "leonaid_external_identity", "audit_logs"):
            self.assertNotIn(table, sql)
        with self.assertRaises(ValueError):
            seed.export_sql("x'; DROP TABLE media; --")


if __name__ == "__main__":
    unittest.main()
