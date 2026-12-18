"""Job twenty-provision of the edge stack (specs/edge-argocd).

First sync: Twenty runs, but no integration key exists. Create the LeonAid
schema, roles and the integration key (what ./leonaid pilot-install does),
verify the key and store it in the Secret leonaid-twenty-key, which api and
worker read at start; they run one sync wave later.

Every later sync: apply the schema of this release, like the twenty-schema
phase of ./leonaid upgrade.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from tools.deploy.edge_k8s import create_secret, run, secret_exists

PREFIX = "edge-twenty"
SECRET = "leonaid-twenty-key"
KEY = "TWENTY_INTEGRATION_API_KEY"


def main() -> int:
    provision = (sys.executable, "tools/twenty/provision.py")
    if os.environ.get(KEY):
        run(PREFIX, *provision, "apply")
        print(f"{PREFIX}: OK: schema of this release applied")
        return 0
    if secret_exists(SECRET):
        # A retry after the key was stored: this pod started before it.
        print(
            f"{PREFIX}: ERROR: {SECRET} exists, but this pod has no key; the next attempt reads it",
            file=sys.stderr,
        )
        return 1
    with tempfile.TemporaryDirectory(dir="/tmp") as work:
        token_file = Path(work) / "integration.env"
        run(PREFIX, *provision, "apply", "--token-output", str(token_file))
        run(PREFIX, *provision, "verify-key", "--token-file", str(token_file))
        lines = [
            line
            for line in token_file.read_text(encoding="utf-8").splitlines()
            if line.startswith(f"{KEY}=")
        ]
        if len(lines) != 1:
            print(
                f"{PREFIX}: ERROR: expected one {KEY} line in the token file",
                file=sys.stderr,
            )
            return 1
        create_secret(SECRET, {KEY: lines[0].split("=", 1)[1]})
    print(
        f"{PREFIX}: OK: Twenty provisioned; integration key verified and stored in {SECRET}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
