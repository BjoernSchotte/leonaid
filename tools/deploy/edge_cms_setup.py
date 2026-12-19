"""EmDash editor setup of the edge CMS (step 3 of pilot-cms-provision).

The pilot leaves this step to the designated System Admin in the browser.
Edge signs its System Admin in the real way, through the proxy: sign-in mail,
code from the edge Mailpit, then the setup request with that session, as
tools/dx/dev_cms_setup.py does for the dev stack. Runs in the post-sync Job
after edge_cms.sh arm, which wrote /work/cms-setup; does nothing when the
setup is complete. The session stays in memory and is never printed.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import ssl
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

from tools.dx.dev_cms_setup import CODE, LOGIN_SUBJECT, Failure

PREFIX = "edge-cms-setup"
STATE = Path("/work/cms-setup")
SESSION_COOKIE = "__Host-leonaid_session"


class Proxy:
    """The edge proxy, addressed with the public host name.

    It serves its local CA (LEONAID_EDGE_TLS); the check sends the host as
    SNI and Host and does not verify the certificate (edge_k8s.https_status).

    Why no verification although a session cookie goes over it: the local CA
    is generated inside the proxy's own volume, which no Job can mount, and
    it changes whenever that volume is recreated. Answering as the Service
    "proxy" takes write access to the namespace, and that access already
    exposes every Secret, a stronger credential than this session. The
    session exists only for the setup request and is logged out right after.
    The Mailpit code used to sign in travels over the same in-namespace path.
    """

    def __init__(self, origin: str, address: tuple[str, int] = ("proxy", 443)) -> None:
        self.address = address
        parsed = urllib.parse.urlsplit(origin)
        if parsed.scheme != "https" or not parsed.hostname:
            raise Failure(f"the admin origin {origin!r} is no https URL")
        self.origin = f"https://{parsed.netloc}"
        self.host = parsed.hostname
        self.context = ssl.create_default_context()
        self.context.check_hostname = False
        self.context.verify_mode = ssl.CERT_NONE

    def call(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        session: str | None = None,
    ) -> tuple[int, list[str], str]:
        raw = socket.create_connection(self.address, timeout=20)
        connection = http.client.HTTPConnection(self.host, timeout=20)
        connection.sock = self.context.wrap_socket(raw, server_hostname=self.host)
        headers = {"Host": self.host, "Origin": self.origin}
        if session is not None:
            headers["Cookie"] = f"{SESSION_COOKIE}={session}"
            headers["X-EmDash-Request"] = "1"
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            text = response.read().decode("utf-8", "replace")
            return response.status, response.headers.get_all("Set-Cookie") or [], text
        finally:
            connection.close()

    def expect(self, status: int, method: str, path: str, **options: Any) -> str:
        actual, _, text = self.call(method, path, **options)
        if actual != status:
            raise Failure(f"{method} {path} answered {actual}, expected {status}")
        return text


class Mailpit:
    """The edge Mailpit API (service mailpit, port 8025, UI basic auth)."""

    def __init__(self, auth: str, address: tuple[str, int] = ("mailpit", 8025)) -> None:
        self.address = address
        # MP_UI_AUTH holds "user:password" pairs separated by spaces.
        pair = auth.split()[0] if auth.split() else ""
        self.headers = {}
        if pair:
            token = base64.b64encode(pair.encode()).decode()
            self.headers["Authorization"] = f"Basic {token}"

    def get(self, path: str) -> Any:
        connection = http.client.HTTPConnection(*self.address, timeout=20)
        try:
            connection.request("GET", path, headers=self.headers)
            response = connection.getresponse()
            text = response.read().decode("utf-8", "replace")
        finally:
            connection.close()
        if response.status != 200:
            raise Failure(f"Mailpit answered {response.status} at {path.split('?')[0]}")
        return json.loads(text)

    def login_mails(self, email: str) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"query": f"to:{email} subject:{LOGIN_SUBJECT}"})
        return self.get(f"/api/v1/search?{query}").get("messages") or []


def sign_in(proxy: Proxy, mailpit: Mailpit, email: str) -> str:
    before = {message["ID"] for message in mailpit.login_mails(email)}
    proxy.expect(202, "POST", "/api/v1/auth/login", body={"email": email})
    # A System Admin who never signed in gets no new mail: the account
    # activates with the code of the sign-in mail its creation queued.
    # Without a new mail after 30 s the newest earlier one is the code.
    deadline = time.monotonic() + 120
    fallback_after = time.monotonic() + 30
    while True:
        mails = mailpit.login_mails(email)
        fresh = [m for m in mails if m["ID"] not in before]
        if fresh:
            break
        if mails and time.monotonic() > fallback_after:
            fresh = mails
            break
        if time.monotonic() > deadline:
            raise Failure(f"no sign-in mail for {email} within 120 s")
        time.sleep(2)
    newest = max(fresh, key=lambda message: message.get("Created") or "")
    detail = mailpit.get(f"/api/v1/message/{newest['ID']}")
    match = CODE.search(detail.get("Text") or "")
    if match is None:
        raise Failure("the sign-in mail carries no code")
    status, cookies, _ = proxy.call(
        "POST",
        "/api/v1/auth/login/complete",
        body={"email": email, "code": match.group(1)},
    )
    tokens = [
        cookie.split(";", 1)[0].split("=", 1)[1]
        for cookie in cookies
        if cookie.startswith(f"{SESSION_COOKIE}=")
    ]
    if status != 200 or len(tokens) != 1:
        raise Failure(f"the code sign-in answered {status}")
    return tokens[0]


def setup(origin: str, email: str, mailpit_auth: str) -> None:
    proxy = Proxy(origin)
    session = sign_in(proxy, Mailpit(mailpit_auth), email)
    try:
        status, _, _ = proxy.call("GET", "/_emdash/api/setup/status", session=session)
        if status != 200:
            raise Failure(
                f"the setup is not open for {email} (status {status}); "
                "the setup grant must be armed for this System Admin"
            )
        proxy.expect(
            200,
            "POST",
            "/_emdash/api/setup",
            session=session,
            body={"title": "LeonAid Edge", "tagline": "", "includeContent": False},
        )
    finally:
        # The session existed for the setup alone.
        proxy.call("POST", "/api/v1/auth/logout", session=session)


def main() -> int:
    state = STATE.read_text(encoding="utf-8").strip() if STATE.is_file() else ""
    if state == "complete":
        print(f"{PREFIX}: OK: the setup is complete; nothing to do")
        return 0
    if state != "needed":
        print(f"{PREFIX}: ERROR: edge_cms.sh arm left no state", file=sys.stderr)
        return 1
    email = os.environ["LEONAID_EDGE_ADMIN_EMAIL"]
    try:
        setup(
            os.environ["LEONAID_PUBLIC_BASE_URL"],
            email,
            os.environ.get("LEONAID_STAGING_MAILPIT_UI_AUTH", ""),
        )
    except (Failure, OSError, ValueError) as error:
        print(f"{PREFIX}: ERROR: {error}", file=sys.stderr)
        return 1
    print(f"{PREFIX}: OK: {email} completed the EmDash setup")
    return 0


if __name__ == "__main__":
    sys.exit(main())
