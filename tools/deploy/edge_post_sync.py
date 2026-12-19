"""Job post-sync of the edge stack (specs/edge-argocd).

Runs after every sync that left all workloads healthy:

1. repair the CRM match keys (as ./leonaid upgrade does after the schema);
2. make sure the edge System Admin exists (idempotent; the first run queues
   the sign-in mail, read it in Mailpit);
3. with the ConfigMap leonaid-edge-seed, copy its action into an edge
   without one (tools/deploy/edge_seed.py);
4. smoke test through the proxy, the way a browser reaches edge.

A failure turns the Argo CD sync red and, with LEONAID_EDGE_NTFY_URL set,
sends a notification.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from tools.deploy.edge_k8s import https_status, notify, run

PREFIX = "edge-post-sync"
SEED = Path("/seed/action.json")
# path -> accepted status codes
CHECKS = {
    "/api/health/ready": {200},
    "/login": {200},
    "/": {200, 301, 302, 303, 307, 308},
}


def smoke(host: str) -> list[str]:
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
    return failures


def main() -> int:
    version = os.environ.get("LEONAID_SERVICE_VERSION", "?")
    # The admin base URL names the one host edge serves.
    host = urlsplit(os.environ["LEONAID_PUBLIC_BASE_URL"]).hostname or ""
    try:
        run(PREFIX, sys.executable, "-m", "leonaid.entrypoints.crm_match_keys")
        run(
            PREFIX,
            sys.executable,
            "-m",
            "leonaid.entrypoints.system_admin",
            "--email",
            os.environ["LEONAID_EDGE_ADMIN_EMAIL"],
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
    except SystemExit as error:
        notify(
            os.environ.get("LEONAID_EDGE_NTFY_URL", ""),
            f"LeonAid edge {version}: {error}",
        )
        raise
    failures = smoke(host)
    if failures:
        message = f"LeonAid edge {version}: smoke test failed: " + "; ".join(failures)
        print(f"{PREFIX}: ERROR: {message}", file=sys.stderr)
        notify(os.environ.get("LEONAID_EDGE_NTFY_URL", ""), message)
        return 1
    print(f"{PREFIX}: OK: edge {version} is live")
    return 0


if __name__ == "__main__":
    sys.exit(main())
