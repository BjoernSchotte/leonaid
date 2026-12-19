"""Tests of the edge action seed (tools/deploy/edge_seed.py)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.deploy import edge_seed  # noqa: E402


def document() -> dict[str, Any]:
    return {
        "slug": "krapfentaxi-2027",
        "tables": {
            "charity_action": [
                {"id": "a", "name": "Krapfentaxi", "actual_value": 1234}
            ],
            "action_template_snapshot": [
                {"action_id": "a", "copied_from_action_id": "old"}
            ],
            "public_action_alias": [{"action_id": "a", "campaign_redirect": True}],
            "offering": [{"action_id": "a", "name": "Box"}],
        },
    }


class ExportTest(unittest.TestCase):
    def test_one_query_covers_every_table(self) -> None:
        sql = edge_seed.export_sql("krapfentaxi-2027")
        for table in edge_seed.TABLES:
            self.assertIn(f"'{table}'", sql)
        self.assertIn("archive_slug = 'krapfentaxi-2027'", sql)

    def test_no_tables_with_personal_data(self) -> None:
        sql = edge_seed.export_sql("krapfentaxi-2027")
        for table in (
            "commitment",
            "user_account",
            "action_membership",
            "donation",
            "invoice",
        ):
            self.assertNotIn(f" {table} ", sql)

    def test_refuses_a_slug_that_is_not_one(self) -> None:
        for slug in ("x'; DROP TABLE charity_action; --", "", "Upper"):
            with self.assertRaises(ValueError):
                edge_seed.export_sql(slug)


class PrepareTest(unittest.TestCase):
    def test_adjusts_rows_to_an_empty_installation(self) -> None:
        rows = edge_seed.prepare(document())
        self.assertEqual(rows["charity_action"][0]["actual_value"], 0)
        self.assertIsNone(rows["action_template_snapshot"][0]["copied_from_action_id"])
        self.assertFalse(rows["public_action_alias"][0]["campaign_redirect"])
        self.assertEqual(rows["beneficiary"], [])
        self.assertEqual(rows["offering"], [{"action_id": "a", "name": "Box"}])

    def test_needs_exactly_one_action(self) -> None:
        seed = document()
        seed["tables"]["charity_action"] = []
        with self.assertRaises(ValueError):
            edge_seed.prepare(seed)

    def test_refuses_unknown_tables(self) -> None:
        seed = document()
        seed["tables"]["commitment"] = [{"id": "c"}]
        with self.assertRaises(ValueError):
            edge_seed.prepare(seed)


if __name__ == "__main__":
    unittest.main()
