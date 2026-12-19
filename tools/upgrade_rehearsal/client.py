"""HTTP steps of the release rehearsal (tools/upgrade_rehearsal/rehearse.sh).

Talks to the rehearsal installation as its System Admin would: sign-in mail,
code from the staging Mailpit, then the request with that session. Usage:

    client.py cms-setup|seed|verify ORIGIN HTTPS_PORT MAILPIT_CONTAINER EMAIL

An isolated test project publishes only the proxy, so Mailpit's API is read
inside its container (docker exec, busybox wget). The Mailpit UI credentials
come from LEONAID_STAGING_MAILPIT_UI_AUTH in the environment and reach the
container by name, never in argv; the session stays in memory. seed writes
the new action's id to the file LEONAID_REHEARSAL_ACTION_FILE names; verify
reads that action back after the upgrade.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tools.deploy.edge_cms_setup import Mailpit, Proxy, sign_in
from tools.dx.dev_cms_setup import Failure

PREFIX = "upgrade-rehearsal"


class ContainerMailpit(Mailpit):
    """The Mailpit API read inside the Mailpit container."""

    def __init__(self, auth: str, container: str) -> None:
        super().__init__(auth)
        self.container = container

    def get(self, path: str) -> Any:
        authorization = self.headers.get("Authorization", "")
        completed = subprocess.run(
            [
                "docker",
                "exec",
                "--env",
                "MAILPIT_AUTHORIZATION",
                self.container,
                "sh",
                "-c",
                'exec wget -qO- --header "Authorization: $MAILPIT_AUTHORIZATION" "$0"',
                f"http://127.0.0.1:8025{path}",
            ],
            env={**os.environ, "MAILPIT_AUTHORIZATION": authorization},
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if completed.returncode != 0:
            raise Failure(f"Mailpit did not answer at {path.split('?')[0]}")
        return json.loads(completed.stdout)


SLUG = "rehearsal-2027"


def cms_setup(proxy: Proxy, session: str) -> None:
    status, _, _ = proxy.call("GET", "/_emdash/api/setup/status", session=session)
    if status != 200:
        raise Failure(f"the CMS setup is not open (status {status})")
    proxy.expect(
        200,
        "POST",
        "/_emdash/api/setup",
        session=session,
        body={"title": "LeonAid Rehearsal", "tagline": "", "includeContent": False},
    )
    print(f"{PREFIX}: the System Admin completed the CMS setup")


def seed(proxy: Proxy, session: str) -> None:
    """An action from the Krapfentaxi template: data the upgrade must keep."""
    text = proxy.expect(
        201,
        "POST",
        "/api/v1/actions/from-template",
        session=session,
        body={
            "templateKey": "krapfentaxi",
            "carrierName": "Lions Club Rehearsal e.V.",
            "name": "Rehearsal 2027",
            "purpose": "Data that the release upgrade must keep.",
            "startsOn": "2027-01-10",
            "endsOn": "2027-02-10",
            "archiveSlug": SLUG,
            "beneficiaries": [
                {"organizationName": "Kinderhilfe", "publicDescription": "Rehearsal"}
            ],
            "goal": {"goalValue": "1000", "unit": "boxes"},
        },
    )
    action_id = json.loads(text)["action"]["id"]
    Path(os.environ["LEONAID_REHEARSAL_ACTION_FILE"]).write_text(f"{action_id}\n")
    print(f"{PREFIX}: created action {action_id} ({SLUG})")


def verify(proxy: Proxy, session: str) -> None:
    action_id = Path(os.environ["LEONAID_REHEARSAL_ACTION_FILE"]).read_text().strip()
    status, _, text = proxy.call("GET", f"/api/v1/actions/{action_id}", session=session)
    if status != 200:
        raise Failure(f"the action {action_id} answered {status} after the upgrade")
    if SLUG not in text:
        raise Failure(f"the action {action_id} lost its archive slug {SLUG}")
    proxy.expect(200, "GET", "/api/health/ready")
    status, _, _ = proxy.call("GET", "/_emdash/admin/", session=session)
    if status != 200:
        raise Failure(f"the CMS editor answered {status} after the upgrade")
    print(f"{PREFIX}: the action, the API and the CMS editor survived the upgrade")


STEPS: dict[str, Callable[[Proxy, str], None]] = {
    "cms-setup": cms_setup,
    "seed": seed,
    "verify": verify,
}


def main(argv: list[str]) -> int:
    if len(argv) != 5 or argv[0] not in STEPS:
        print(__doc__.strip(), file=sys.stderr)
        return 64
    step, origin, https_port, mailpit_container, email = argv
    proxy = Proxy(origin, ("127.0.0.1", int(https_port)))
    mailpit = ContainerMailpit(
        os.environ.get("LEONAID_STAGING_MAILPIT_UI_AUTH", ""), mailpit_container
    )
    try:
        session = sign_in(proxy, mailpit, email)
        try:
            STEPS[step](proxy, session)
        finally:
            proxy.call("POST", "/api/v1/auth/logout", session=session)
    except (Failure, OSError, ValueError, KeyError) as error:
        print(f"{PREFIX}: ERROR: {step}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
