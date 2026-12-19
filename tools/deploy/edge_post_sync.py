"""Job post-sync of the edge stack (specs/edge-argocd).

Runs after every sync that left all workloads healthy, in two containers of
the Job around the CMS steps (tools/deploy/k8s_render.py):

``prepare``
    1. repair the CRM match keys (as ./leonaid upgrade does after the schema);
    2. make sure the edge System Admin exists (idempotent; the first run
       queues the sign-in mail, read it in Mailpit) and write its id to
       /work/admin-id for the CMS setup grant;
    3. with the ConfigMap leonaid-edge-seed, copy its action into an edge
       without one (tools/deploy/edge_seed.py).

``smoke``
    smoke test through the proxy, the way a browser reaches edge, CMS
    included.

A failure turns the Argo CD sync red and, with LEONAID_EDGE_NTFY_URL set,
sends a notification.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from tools.deploy.edge_k8s import https_status, notify, run

PREFIX = "edge-post-sync"
SEED = Path("/seed/action.json")
ADMIN_ID = Path("/work/admin-id")
# path -> accepted status codes
CHECKS = {
    "/api/health/ready": {200},
    "/login": {200},
    "/": {200, 301, 302, 303, 307, 308},
    # The CMS editor answers through the proxy (sign-in redirect or page).
    "/_emdash/admin/": {200, 301, 302, 303, 307, 308},
}


def version() -> str:
    return os.environ.get("LEONAID_SERVICE_VERSION", "?")


def fail(message: str) -> int:
    message = f"LeonAid edge {version()}: {message}"
    print(f"{PREFIX}: ERROR: {message}", file=sys.stderr)
    notify(os.environ.get("LEONAID_EDGE_NTFY_URL", ""), message)
    return 1


async def admin_id(email: str) -> str:
    import asyncpg

    connection = await asyncpg.connect(os.environ["CORE_DATABASE_URL"])
    try:
        value = await connection.fetchval(
            "SELECT id::text FROM user_account WHERE lower(email) = lower($1) "
            "AND status = 'active'",
            email,
        )
    finally:
        await connection.close()
    if not value:
        raise SystemExit(f"{PREFIX}: the System Admin {email} is not active")
    return str(value)


def prepare() -> int:
    email = os.environ["LEONAID_EDGE_ADMIN_EMAIL"]
    try:
        run(PREFIX, sys.executable, "-m", "leonaid.entrypoints.crm_match_keys")
        run(
            PREFIX,
            sys.executable,
            "-m",
            "leonaid.entrypoints.system_admin",
            "--email",
            email,
            "--display-name",
            os.environ["LEONAID_EDGE_ADMIN_NAME"],
            "--operator",
            "argocd@edge",
        )
        if SEED.is_file():
            run(
                PREFIX,
                sys.executable,
                "-m",
                "tools.deploy.edge_seed",
                "import",
                str(SEED),
            )
        ADMIN_ID.write_text(asyncio.run(admin_id(email)) + "\n", encoding="utf-8")
    except SystemExit as error:
        return fail(str(error))
    print(f"{PREFIX}: OK: prepared")
    return 0


def smoke() -> int:
    # The admin base URL names the one host edge serves.
    host = urlsplit(os.environ["LEONAID_PUBLIC_BASE_URL"]).hostname or ""
    failures = []
    for path, accepted in CHECKS.items():
        try:
            status = https_status("proxy", 443, host, path)
        except OSError as error:
            failures.append(f"{path}: {error}")
            continue
        print(f"{PREFIX}: GET https://{host}{path} -> {status}", flush=True)
        if status not in accepted:
            failures.append(f"{path}: HTTP {status}")
    if failures:
        return fail("smoke test failed: " + "; ".join(failures))
    print(f"{PREFIX}: OK: edge {version()} is live")
    return 0


def main(argv: list[str]) -> int:
    if argv == ["prepare"]:
        return prepare()
    if argv == ["smoke"]:
        return smoke()
    print("usage: edge_post_sync.py prepare|smoke", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
