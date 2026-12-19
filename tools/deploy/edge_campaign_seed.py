"""Seed edge's CMS with the campaign page of a real action (specs/edge-argocd).

Companion of tools/deploy/edge_seed.py: that one copies the action's
configuration into Core, this one its published campaign page into the CMS.
The data lives outside this public repository, in ConfigMaps of the edge
namespace that the post-sync Job mounts at /campaign:

- ``leonaid-edge-campaign``: ``page.json`` (rows) and ``manifest.json``
  (every media file: storage key, SHA-256 and its chunk keys);
- ``leonaid-edge-campaign-1`` … ``-16``: the media files as binaryData,
  split into chunks, because a ConfigMap holds at most 1 MiB.

Copied: the published page row and its live revision, the media rows of the
page's images and their campaign binding, and the image files. Authors become
the edge System Admin's CMS user; no CMS users, identities, sessions, audit
records or other revisions.

Export on the source installation (read-only), see ``export-sql``,
``export-media-js`` and ``pack``. Import (post-sync Job): ``import DIR``; it
does nothing when edge has a campaign page already, so it runs every sync.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

PREFIX = "edge-campaign-seed"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
PAGE_CONFIG_MAP = "leonaid-edge-campaign"
MEDIA_CONFIG_MAPS = tuple(f"{PAGE_CONFIG_MAP}-{index}" for index in range(1, 17))
# Binary bytes per ConfigMap: base64 grows them by 4/3, and the whole object
# must stay below 1 MiB.
CHUNK_BYTES = 700 * 1024
# Insert order: a campaign revision needs its page (binding trigger), the page
# names its live revision; the page goes in without it, the revision after it,
# then the page points at it.
TABLES = ("media", "ec_campaign_pages", "leonaid_campaign_media", "revisions")


def export_sql(action_id: str) -> str:
    """One read-only query on the CMS database: the rows as one JSON object."""
    if not UUID.match(action_id):
        raise ValueError(f"not an action id: {action_id!r}")
    return f"""WITH page AS (
  SELECT * FROM ec_campaign_pages
  WHERE action_id = '{action_id}' AND status = 'published' AND deleted_at IS NULL
), linked AS (
  SELECT * FROM leonaid_campaign_media WHERE action_id = '{action_id}'
)
SELECT json_build_object(
  'action_id', '{action_id}',
  'tables', json_build_object(
    'revisions', COALESCE((SELECT json_agg(row_to_json(r)) FROM revisions r
      WHERE r.id IN (SELECT live_revision_id FROM page)), '[]'::json),
    'media', COALESCE((SELECT json_agg(row_to_json(m)) FROM media m
      WHERE m.id IN (SELECT media_id FROM linked) AND m.status = 'ready'), '[]'::json),
    'ec_campaign_pages', COALESCE((SELECT json_agg(row_to_json(p)) FROM page p), '[]'::json),
    'leonaid_campaign_media', COALESCE((SELECT json_agg(row_to_json(l)) FROM linked l), '[]'::json)
  )
);
"""


def export_media_js() -> str:
    """Node script for the source campaign-site container: reads the media
    rows' storage keys as JSON on stdin and prints {key: base64} (read-only
    S3 GetObject with the CMS's own key)."""
    return """import { S3Client, GetObjectCommand } from "@aws-sdk/client-s3";
const keys = JSON.parse(await new Response(process.stdin).text());
const s3 = new S3Client({
  endpoint: process.env.S3_ENDPOINT, region: process.env.S3_REGION,
  forcePathStyle: true,
  credentials: { accessKeyId: process.env.S3_ACCESS_KEY_ID,
                 secretAccessKey: process.env.S3_SECRET_ACCESS_KEY },
});
const out = {};
for (const key of keys) {
  const object = await s3.send(new GetObjectCommand({ Bucket: process.env.S3_BUCKET, Key: key }));
  out[key] = Buffer.from(await object.Body.transformToByteArray()).toString("base64");
}
process.stdout.write(JSON.stringify(out));
"""


def config_map(name: str, comment: str, **data: dict[str, str]) -> str:
    body = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": name},
        **{key: value for key, value in data.items() if value},
    }
    return f"# {comment}\n" + json.dumps(body, indent=1, sort_keys=True) + "\n"


def pack(page: dict[str, Any], files: dict[str, bytes]) -> dict[str, str]:
    """ConfigMap manifests (file name -> text) for the homelab repository."""
    # Production CMS users stay out: the import sets the edge author.
    page = json.loads(json.dumps(page))
    for rows in page["tables"].values():
        for row in rows:
            if "author_id" in row:
                row["author_id"] = None
    keys = {row["storage_key"]: row["id"] for row in page["tables"]["media"]}
    if set(keys) != set(files):
        raise ValueError("the media files do not match the media rows")
    manifest: dict[str, Any] = {}
    chunks: list[tuple[str, bytes]] = []
    for storage_key, media_id in sorted(keys.items()):
        blob = files[storage_key]
        parts = []
        for index in range(0, max(len(blob), 1), CHUNK_BYTES):
            part = f"{media_id}.{index // CHUNK_BYTES}"
            parts.append(part)
            chunks.append((part, blob[index : index + CHUNK_BYTES]))
        manifest[storage_key] = {
            "sha256": hashlib.sha256(blob).hexdigest(),
            "parts": parts,
        }
    # First fit: chunks into as few ConfigMaps as possible.
    bins: list[dict[str, bytes]] = []
    for part, data in chunks:
        target = next(
            (b for b in bins if sum(map(len, b.values())) + len(data) <= CHUNK_BYTES),
            None,
        )
        if target is None:
            target = {}
            bins.append(target)
        target[part] = data
    if len(bins) > len(MEDIA_CONFIG_MAPS):
        raise ValueError(f"the media need {len(bins)} ConfigMaps, at most 16")
    comment = (
        "Campaign page of production for edge (leonaid "
        "tools/deploy/edge_campaign_seed.py); generated by its pack command."
    )
    result = {
        "edge-campaign.yaml": config_map(
            PAGE_CONFIG_MAP,
            comment,
            data={
                "page.json": json.dumps(page, ensure_ascii=False, sort_keys=True),
                "manifest.json": json.dumps(manifest, sort_keys=True),
            },
        )
    }
    for name, contents in zip(MEDIA_CONFIG_MAPS, bins):
        binary = {
            key: base64.b64encode(value).decode() for key, value in contents.items()
        }
        result[f"edge-campaign-media-{name.rsplit('-', 1)[1]}.yaml"] = config_map(
            name, comment, binaryData=binary
        )
    return result


def load(directory: Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    """The page rows and the reassembled media files, checked by SHA-256."""
    page = json.loads((directory / "page.json").read_text(encoding="utf-8"))
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    files = {}
    for storage_key, entry in manifest.items():
        blob = b"".join((directory / part).read_bytes() for part in entry["parts"])
        if hashlib.sha256(blob).hexdigest() != entry["sha256"]:
            raise ValueError(f"media {storage_key}: SHA-256 mismatch")
        files[storage_key] = blob
    tables = page.get("tables") or {}
    if set(tables) != set(TABLES) or len(tables["ec_campaign_pages"]) != 1:
        raise ValueError("page.json must hold one campaign page and its tables")
    if {row["storage_key"] for row in tables["media"]} != set(files):
        raise ValueError("the media files do not match the media rows")
    return page, files


async def import_seed(directory: Path) -> str:
    import asyncpg
    import boto3
    from botocore.config import Config

    page, files = load(directory)
    tables = page["tables"]
    action_id = page["action_id"]
    cms = await asyncpg.connect(
        host="core-postgres",
        user="emdash",
        database="emdash",
        password=os.environ["CMS_POSTGRES_PASSWORD"],
    )
    try:
        if await cms.fetchval("SELECT EXISTS (SELECT 1 FROM ec_campaign_pages)"):
            return "edge has a campaign page already; nothing to do"
        author = await cms.fetchval(
            "SELECT u.id FROM users u JOIN leonaid_external_identity i "
            "ON i.cms_user_id = u.id ORDER BY u.role DESC, u.created_at LIMIT 1"
        )
        if author is None:
            raise SystemExit(f"{PREFIX}: the CMS has no mapped user; setup first")
        s3 = boto3.client(
            "s3",
            endpoint_url="http://rustfs:9000",
            aws_access_key_id="leonaid-emdash",
            aws_secret_access_key=os.environ["CMS_S3_SECRET_ACCESS_KEY"],
            region_name="us-east-1",
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        mime = {row["storage_key"]: row["mime_type"] for row in tables["media"]}
        for storage_key, blob in files.items():
            s3.put_object(
                Bucket="emdash-media",
                Key=storage_key,
                Body=blob,
                ContentType=mime[storage_key],
            )
        async with cms.transaction():
            for table in TABLES:
                columns = {
                    record["column_name"]
                    for record in await cms.fetch(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = $1",
                        table,
                    )
                }
                for source in tables[table]:
                    row = dict(source)
                    if "author_id" in row:
                        row["author_id"] = author
                    if table == "media":
                        row["folder_id"] = None
                    if table == "ec_campaign_pages":
                        # Draft revisions are not copied; bylines stay empty.
                        row["draft_revision_id"] = None
                        row["primary_byline_id"] = None
                        row["live_revision_id"] = None
                    names = sorted(set(row) & columns)
                    quoted = ", ".join(f'"{name}"' for name in names)
                    await cms.execute(
                        f"INSERT INTO {table} ({quoted}) SELECT {quoted} "
                        f"FROM json_populate_record(NULL::{table}, $1::json)",
                        json.dumps(row),
                    )
            page_row = tables["ec_campaign_pages"][0]
            if page_row.get("live_revision_id"):
                await cms.execute(
                    "UPDATE ec_campaign_pages SET live_revision_id = $1 WHERE id = $2",
                    page_row["live_revision_id"],
                    page_row["id"],
                )
            # Inside the CMS transaction: a failure here leaves no page, so
            # the next sync repeats both (a failed CMS commit after it is the
            # only, unlikely, gap).
            redirect = await use_campaign_page(action_id)
    finally:
        await cms.close()
    return (
        f"seeded the campaign page of {action_id} "
        f"({len(files)} media files; alias {redirect})"
    )


async def use_campaign_page(action_id: str) -> str:
    """Turn on the campaign page for the action's primary alias, as the
    production alias has it (the action seed turned it off)."""
    import asyncpg

    seed = Path("/seed/action.json")
    wanted = True
    if seed.is_file():
        aliases = json.loads(seed.read_text(encoding="utf-8"))["tables"].get(
            "public_action_alias", []
        )
        wanted = any(alias.get("campaign_redirect") for alias in aliases)
    if not wanted:
        return "keeps the public app (production does too)"
    core = await asyncpg.connect(os.environ["CORE_DATABASE_URL"])
    try:
        result = await core.execute(
            "UPDATE public_action_alias SET campaign_redirect = true, "
            "revision = revision + 1 WHERE action_id = $1::uuid AND is_primary "
            "AND enabled AND NOT campaign_redirect",
            action_id,
        )
    finally:
        await core.close()
    return "uses the campaign page" if result.endswith(" 1") else "unchanged"


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "export-sql":
        sys.stdout.write(export_sql(argv[1]))
        return 0
    if argv == ["export-media-js"]:
        sys.stdout.write(export_media_js())
        return 0
    if len(argv) == 4 and argv[0] == "pack":
        page = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        encoded = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
        files = {key: base64.b64decode(value) for key, value in encoded.items()}
        output = Path(argv[3])
        for name, text in pack(page, files).items():
            (output / name).write_text(text, encoding="utf-8")
            print(f"{PREFIX}: wrote {output / name}")
        return 0
    if len(argv) == 2 and argv[0] == "import":
        directory = Path(argv[1])
        if not (directory / "page.json").is_file():
            print(f"{PREFIX}: OK: no campaign seed mounted; nothing to do")
            return 0
        message = asyncio.run(import_seed(directory))
        print(f"{PREFIX}: OK: {message}", flush=True)
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
