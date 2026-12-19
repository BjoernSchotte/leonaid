"""Seed edge with the configuration of a real action (specs/edge-argocd).

Edge starts empty. With the optional ConfigMap leonaid-edge-seed (key
action.json, kept outside this public repository), the post-sync Job copies
one action's configuration into edge once: the action, its offerings, order
form, delivery settings and windows, beneficiaries, buyer mail settings and
public alias (campaign page off: the page itself is CMS content). No
orders, contacts, members, documents or files: those tables are not
exported. The edge System Admin becomes the action's charity admin.

Export on the source installation (read-only):

    python3 tools/deploy/edge_seed.py export-sql krapfentaxi-2027 \\
      | docker exec -i <core-postgres container> psql -U leonaid -d leonaid -tA \\
      > action.json

Import (the post-sync Job): python -m tools.deploy.edge_seed import FILE. It
does nothing when edge has an action already, so it runs on every sync.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

PREFIX = "edge-seed"
# Parents before children (foreign keys). Each table has an action_id column
# except charity_action itself (id).
TABLES = (
    "charity_action",
    "charity_action_capability",
    "action_template_snapshot",
    "offering",
    "order_form_configuration",
    "action_delivery_configuration",
    "action_delivery_window",
    "action_buyer_mail_configuration",
    "beneficiary",
    "public_action_alias",
)
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def export_sql(slug: str) -> str:
    """One query that prints the action's configuration as one JSON object."""
    if not SLUG.match(slug):
        raise ValueError(f"not an archive slug: {slug!r}")
    parts = []
    for table in TABLES:
        key = "id" if table == "charity_action" else "action_id"
        parts.append(
            f"'{table}', COALESCE((SELECT json_agg(row_to_json(t)) FROM {table} t "
            f"WHERE t.{key} = (SELECT id FROM a)), '[]'::json)"
        )
    return (
        f"WITH a AS (SELECT id FROM charity_action WHERE archive_slug = '{slug}')\n"
        f"SELECT json_build_object('slug', '{slug}', 'tables', json_build_object(\n  "
        + ",\n  ".join(parts)
        + "));\n"
    )


def prepare(document: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The rows to insert, adjusted to an installation without its history."""
    tables = document.get("tables")
    if not isinstance(tables, dict) or set(tables) - set(TABLES):
        raise ValueError(f"tables must be a subset of {TABLES}")
    actions = tables.get("charity_action") or []
    if len(actions) != 1:
        raise ValueError("the seed must hold exactly one charity_action")
    rows = {table: [dict(row) for row in tables.get(table) or []] for table in TABLES}
    # Edge has none of the source's orders: progress starts at zero.
    rows["charity_action"][0]["actual_value"] = 0
    for snapshot in rows["action_template_snapshot"]:
        # The action it was copied from does not exist here.
        snapshot["copied_from_action_id"] = None
    for alias in rows["public_action_alias"]:
        # Edge's CMS holds no campaign page for it (only the configuration
        # is copied): the public app renders the action.
        alias["campaign_redirect"] = False
    return rows


async def import_seed(path: Path, admin_email: str) -> str:
    import asyncpg

    rows = prepare(json.loads(path.read_text(encoding="utf-8")))
    action_id = rows["charity_action"][0]["id"]
    connection = await asyncpg.connect(os.environ["CORE_DATABASE_URL"])
    try:
        if await connection.fetchval("SELECT EXISTS (SELECT 1 FROM charity_action)"):
            return "edge has an action already; nothing to do"
        async with connection.transaction():
            for table in TABLES:
                columns = {
                    record["column_name"]
                    for record in await connection.fetch(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = $1",
                        table,
                    )
                }
                for row in rows[table]:
                    # Columns this schema no longer has are dropped; columns
                    # it added since the export take their defaults.
                    names = sorted(set(row) & columns)
                    quoted = ", ".join(f'"{name}"' for name in names)
                    await connection.execute(
                        f"INSERT INTO {table} ({quoted}) "
                        f"SELECT {quoted} FROM json_populate_record(NULL::{table}, $1::json)",
                        json.dumps(row),
                    )
            granted = await connection.execute(
                """
                INSERT INTO action_membership (id, action_id, user_id, role)
                SELECT gen_random_uuid(), $1::uuid, id, 'charity_admin'
                FROM user_account WHERE lower(email) = lower($2)
                """,
                action_id,
                admin_email,
            )
        counts = ", ".join(f"{table} {len(rows[table])}" for table in TABLES)
        admin = "charity admin set" if granted.endswith(" 1") else "no admin found"
        return (
            f"seeded action {rows['charity_action'][0]['name']!r} ({counts}; {admin})"
        )
    finally:
        await connection.close()


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "export-sql":
        sys.stdout.write(export_sql(argv[1]))
        return 0
    if len(argv) == 2 and argv[0] == "import":
        message = asyncio.run(
            import_seed(Path(argv[1]), os.environ["LEONAID_EDGE_ADMIN_EMAIL"])
        )
        print(f"{PREFIX}: OK: {message}", flush=True)
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
