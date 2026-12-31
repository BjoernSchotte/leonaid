#!/usr/bin/env python3
"""Open one browser session per persona and sign each in with its own account.

    sign_in.py start --url https://host:28081 [--public-url URL]
                     [--ca-file CRT] [ID ...]
    sign_in.py stop [--collect REPORT_DIR]
    sign_in.py wait --report REPORT_DIR [--minutes M]

`start` gives every selected persona its own playwright-cli session
(`persona-<id>`, an isolated browser profile) that requests only the
persona's host (PLAYWRIGHT_MCP_ALLOWED_ORIGINS, a guard rail, not a security
boundary: Playwright does not apply it to redirects), sized to its device. An app
persona is signed in the real way: sign-in mail, code from the instance's
Mailpit at /mail/, completion through the API, and the session cookie handed
to its browser. The persona agent never sees a code or a cookie. The run
state for the hooks goes to .local/persona-panel/sessions.json.

Every session is filmed at its persona's viewport and traced. `stop --collect
DIR` saves each persona's video (<ID>.webm), final screenshot
(<ID>-final.png), Playwright trace (<ID>-trace.jsonl) and command log
(<ID>-actions.jsonl) to DIR, the run's report folder; `stop` alone discards
them. Either way it closes
and deletes the sessions and the state.

Only for a local or LAN dev instance: every host must resolve to a loopback,
private or Tailscale address, and the instance must serve Mailpit at /mail/.
The HTTPS calls trust the Caddy root of the local proxy container that
publishes the port (or --ca-file) besides the system store; each browser
accepts only the server key verified that way (SPKI pin), never any
certificate error.
"""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.persona_panel.film import reduce_trace
from tools.persona_panel.sheets import Sheet, SheetError, load, select

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".local" / "persona-panel" / "sessions.json"
RECORDINGS = STATE.parent / "recordings"
# Written by hooks.py guard-bash: every persona command with its description.
ACTIONS = STATE.parent / "actions"
SESSION_COOKIE = "__Host-leonaid_session"
LOGIN_SUBJECT = "LeonAid-Login"
CODE = re.compile(r"\bCode ([0-9]{6})\b")
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")
CADDY_ROOT = "/data/caddy/pki/authorities/local/root.crt"
# The Chrome that playwright-cli uses by default (channel "chrome").
CHROME = "/opt/google/chrome/chrome"
MAIL_WAIT_SECONDS = 90


class Failure(Exception):
    pass


def origin_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Failure(f"{url!r} is no http(s) address")
    return f"{parts.scheme}://{parts.netloc}"


def require_dev_host(origin: str) -> None:
    """Refuse every host that does not resolve to a local or LAN address."""
    host = urllib.parse.urlsplit(origin).hostname or ""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as error:
        raise Failure(f"{host} does not resolve: {error}") from error
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not (
            address.is_loopback
            or address.is_private
            or address.is_link_local
            or address in TAILSCALE
        ):
            raise Failure(
                f"{host} resolves to {address}: the persona panel runs only "
                "against a local or LAN dev instance"
            )


def caddy_root(origin: str) -> Path:
    """The root certificate of the local Caddy CA that serves `origin`.

    Dev stacks sign with their own Caddy CA. The proxy container that
    publishes the origin's port on this machine holds it; nothing else is
    trusted besides the system store.
    """
    port = urllib.parse.urlsplit(origin).port or 443
    names = subprocess.run(
        ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    ).stdout.split()
    if len(names) != 1:
        raise Failure(
            f"expected one local container publishing port {port}, found "
            f"{names or 'none'}; pass --ca-file with the stack's Caddy root"
        )
    result = subprocess.run(
        ["docker", "exec", names[0], "cat", CADDY_ROOT],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0 or "BEGIN CERTIFICATE" not in result.stdout:
        raise Failure(f"{names[0]} holds no Caddy root at {CADDY_ROOT}")
    path = STATE.parent / f"caddy-root-{port}.crt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout, encoding="utf-8")
    return path


class Instance:
    """HTTP access to one dev instance, its API and its Mailpit."""

    def __init__(self, origin: str, ca_file: Path | None) -> None:
        self.origin = origin
        self.tls = ssl.create_default_context(
            cafile=str(ca_file) if ca_file is not None else None
        )

    def call(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        agent: str = "leonaid-persona-panel",
    ) -> tuple[int, list[str], str]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.origin + path, data=data, method=method)
        request.add_header("Origin", self.origin)
        # The login rate limit keys on address and User-Agent: one bucket
        # per persona keeps a full panel under the per-client limit.
        request.add_header("User-Agent", agent)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=20, context=self.tls) as reply:
                return (
                    reply.status,
                    reply.headers.get_all("Set-Cookie") or [],
                    reply.read().decode("utf-8", "replace"),
                )
        except urllib.error.HTTPError as error:
            return error.code, [], error.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise Failure(f"{self.origin}{path} does not answer: {error}") from error

    def require_app(self) -> None:
        status, _, _ = self.call("GET", "/api/v1/platform")
        if status != 200:
            raise Failure(f"{self.origin} answered {status}; start the dev stack first")
        status, _, _ = self.call("GET", "/mail/api/v1/messages?limit=1")
        if status != 200:
            raise Failure(
                f"no Mailpit at {self.origin}/mail/ (status {status}); start the "
                "dev-mail profile (see the persona-panel skill)"
            )

    def login_mail_ids(self, email: str) -> set[str]:
        query = urllib.parse.urlencode({"query": f"to:{email} subject:{LOGIN_SUBJECT}"})
        status, _, text = self.call("GET", f"/mail/api/v1/search?{query}")
        if status != 200:
            raise Failure(f"Mailpit search answered {status}")
        return {message["ID"] for message in json.loads(text).get("messages") or []}

    def sign_in(self, email: str, agent: str) -> str:
        """The session token of a fresh code sign-in; never printed."""
        before = self.login_mail_ids(email)
        status, _, text = self.call(
            "POST", "/api/v1/auth/login", body={"email": email}, agent=agent
        )
        if status != 202:
            raise Failure(
                f"sign-in request for {email} answered {status}: {text[:200]}"
            )
        deadline = time.monotonic() + MAIL_WAIT_SECONDS
        while not (fresh := self.login_mail_ids(email) - before):
            if time.monotonic() > deadline:
                raise Failure(
                    f"no sign-in mail for {email}; is the account seeded "
                    "('./leonaid seed') and the worker running?"
                )
            time.sleep(1)
        codes = []
        for message_id in fresh:
            status, _, detail = self.call("GET", f"/mail/api/v1/message/{message_id}")
            if status == 200:
                found = CODE.search(json.loads(detail).get("Text") or "")
                if found:
                    created = json.loads(detail).get("Date") or ""
                    codes.append((created, found.group(1)))
        if not codes:
            raise Failure(f"the sign-in mail for {email} carries no code")
        code = max(codes)[1]
        status, cookies, text = self.call(
            "POST",
            "/api/v1/auth/login/complete",
            body={"email": email, "code": code},
            agent=agent,
        )
        tokens = [
            cookie.split(";", 1)[0].split("=", 1)[1]
            for cookie in cookies
            if cookie.startswith(SESSION_COOKIE + "=")
        ]
        if status != 200 or len(tokens) != 1:
            raise Failure(f"code sign-in for {email} answered {status}: {text[:200]}")
        return tokens[0]


def spki_pin(origin: str, tls: ssl.SSLContext) -> str:
    """The SPKI pin of the leaf certificate `origin` serves, verified by `tls`.

    Chromium does not trust the stack's Caddy CA. Instead of ignoring
    certificate errors, the persona browser accepts exactly this server key,
    just verified against the Caddy root. Only the leaf is pinned: a CA key
    would accept every certificate that CA issues. Caddy renews its internal
    leaf certificates after hours; a run longer than that needs a new start.
    """
    parts = urllib.parse.urlsplit(origin)
    host, port = parts.hostname or "", parts.port or 443
    try:
        with socket.create_connection((host, port), timeout=20) as raw:
            with tls.wrap_socket(raw, server_hostname=host) as secure:
                leaf = secure.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError) as error:
        raise Failure(f"no verified TLS to {origin}: {error}") from error
    if not leaf:
        raise Failure(f"{origin} sent no certificate")
    data = leaf
    for step in (
        ["openssl", "x509", "-inform", "der", "-pubkey", "-noout"],
        ["openssl", "pkey", "-pubin", "-outform", "der"],
        ["openssl", "dgst", "-sha256", "-binary"],
    ):
        result = subprocess.run(step, input=data, capture_output=True, timeout=30)
        if result.returncode != 0:
            raise Failure(f"openssl failed: {result.stderr.decode()[-200:]}")
        data = result.stdout
    return base64.b64encode(data).decode()


def browser(
    session: str,
    *args: str,
    allowed_origin: str | None = None,
    pin: str | None = None,
    viewport: tuple[int, int] | None = None,
) -> str:
    """Run one playwright-cli command in a persona session."""
    env = dict(os.environ)
    if viewport is not None:
        # Read when the session's browser starts: the whole session is filmed
        # at the persona's viewport; the video is written when it ends.
        # Owner-only before the browser starts: the raw trace holds the
        # session cookie until stop reduces it.
        RECORDINGS.mkdir(mode=0o700, parents=True, exist_ok=True)
        RECORDINGS.chmod(0o700)
        recordings = RECORDINGS / session
        shutil.rmtree(recordings, ignore_errors=True)
        recordings.mkdir(mode=0o700)
        env["PLAYWRIGHT_MCP_OUTPUT_DIR"] = str(recordings)
        env["PLAYWRIGHT_MCP_SAVE_VIDEO"] = f"{viewport[0]}x{viewport[1]}"
        # The trace gives every action's time, click point and key, so a film
        # can be composed from the video (tools/persona_panel/film.py).
        env["PLAYWRIGHT_MCP_SAVE_TRACE"] = "true"
    if allowed_origin is not None:
        # Read when the session's browser starts; it then aborts requests to
        # other origins. Redirects are not covered: the merge step flags any
        # address outside the app from the persona's visited list.
        env["PLAYWRIGHT_MCP_ALLOWED_ORIGINS"] = allowed_origin
    if pin is not None:
        # playwright-cli passes no launch arguments to its session daemon, so
        # the browser starts through a wrapper that adds the pin.
        chrome = os.environ.get("LEONAID_PERSONA_CHROME", CHROME)
        if not Path(chrome).is_file():
            raise Failure(f"no Chrome at {chrome}; set LEONAID_PERSONA_CHROME")
        wrapper = STATE.parent / f"chrome-{session}.sh"
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_text(
            "#!/bin/sh\n"
            f"exec {shlex.quote(chrome)} "
            f'--ignore-certificate-errors-spki-list={shlex.quote(pin)} "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o700)
        env["PLAYWRIGHT_MCP_EXECUTABLE_PATH"] = str(wrapper)
    result = subprocess.run(
        ["playwright-cli", f"--session={session}", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    output = result.stdout + result.stderr
    if result.returncode != 0 or "### Error" in output:
        # Playwright's call log can echo request headers: never print a cookie.
        shown = re.sub(r"(leonaid_session=)[^;\s\"']+", r"\1<redacted>", output)
        raise Failure(f"playwright-cli {args[0]} in {session} failed: {shown[-400:]}")
    return output


def discard_session(session: str) -> None:
    for command in ("session-stop", "session-delete"):
        subprocess.run(
            ["playwright-cli", command, session],
            cwd=ROOT,
            capture_output=True,
            timeout=60,
            check=False,
        )


def prepare(
    sheet: Sheet, origin: str, instance: Instance | None, pin: str | None
) -> None:
    discard_session(sheet.session)
    (ACTIONS / f"{sheet.session}.jsonl").unlink(missing_ok=True)
    browser(
        sheet.session,
        "open",
        origin + "/",
        allowed_origin=origin,
        pin=pin,
        viewport=sheet.viewport,
    )
    browser(sheet.session, "resize", *map(str, sheet.viewport))
    if sheet.account is None or instance is None:
        return
    token = instance.sign_in(sheet.account, f"leonaid-persona-panel/{sheet.id.lower()}")
    cookie = {
        "name": SESSION_COOKIE,
        "value": token,
        "url": origin + "/",
        "secure": True,
        "httpOnly": True,
        "sameSite": "Lax",
    }
    check = (
        "async page => {"
        f" await page.context().addCookies([{json.dumps(cookie)}]);"
        f" await page.goto({json.dumps(origin + '/')});"
        # In the page, so the request goes through the browser and its pin.
        " return await page.evaluate(async () =>"
        " (await fetch('/api/v1/identity/me', {credentials: 'same-origin'})).status);"
        " }"
    )
    output = browser(sheet.session, "run-code", check)
    if "### Result\n200" not in output:
        raise Failure(f"{sheet.id}: the browser is not signed in after the handoff")


def start(
    url: str, public_url: str | None, wanted: list[str], ca_file: Path | None
) -> int:
    if shutil.which("playwright-cli") is None:
        raise Failure("playwright-cli is not installed (npm i -g @playwright/cli)")
    origin = origin_of(url)
    public_origin = origin_of(public_url) if public_url else None
    sheets = select(load(), wanted)
    skipped = [s.id for s in sheets if s.host == "public" and public_origin is None]
    if skipped and wanted:
        raise Failure(f"{', '.join(skipped)} need --public-url")
    sheets = [s for s in sheets if s.id not in skipped]
    if not sheets:
        raise Failure("no persona to prepare")
    require_dev_host(origin)
    if origin.startswith("https://") and ca_file is None:
        ca_file = caddy_root(origin)
    instance = Instance(origin, ca_file)
    instance.require_app()
    if public_origin is not None and any(s.host == "public" for s in sheets):
        require_dev_host(public_origin)
        status, _, _ = Instance(public_origin, ca_file).call("GET", "/")
        if status >= 400:
            raise Failure(f"the public host {public_origin} answered {status}")
    prepared: dict[str, dict[str, Any]] = {}
    pins: dict[str, str | None] = {}
    try:
        for sheet in sheets:
            persona_origin = origin if sheet.host == "app" else public_origin
            assert persona_origin is not None
            if persona_origin not in pins:
                pins[persona_origin] = (
                    spki_pin(persona_origin, instance.tls)
                    if persona_origin.startswith("https://")
                    else None
                )
            prepare(
                sheet,
                persona_origin,
                instance if sheet.account else None,
                pins[persona_origin],
            )
            prepared[sheet.id] = {
                "session": sheet.session,
                "origin": persona_origin,
                "device": sheet.device,
                "signedIn": sheet.account is not None,
            }
            print(f"{sheet.id}: ready in session {sheet.session} at {persona_origin}")
    except BaseException:
        for sheet_id in prepared:
            discard_session(prepared[sheet_id]["session"])
        raise
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(
        json.dumps({"url": origin, "personas": prepared}, indent=1) + "\n",
        encoding="utf-8",
    )
    if skipped:
        print(f"skipped without --public-url: {', '.join(skipped)}")
    return 0


def collect(sheet_id: str, session: str, out: Path) -> list[str]:
    """Final screenshot and session video of one persona, saved under `out`.

    Call before the session stops; the video is written when it stops.
    """
    final = out / f"{sheet_id}-final.png"
    saved = []
    try:
        browser(
            session,
            "run-code",
            f"async page => {{ await page.screenshot({{ path: {json.dumps(str(final))} }}); }}",
        )
        final.chmod(0o600)
        saved.append(final.name)
    except Failure as error:
        print(f"{sheet_id}: no final screenshot: {error}", file=sys.stderr)
    return saved


def sign_out(sheet_id: str, session: str, origin: str) -> None:
    """End the persona's server session from its page, before the browser goes.

    The page may have left the app (a blank tab, a download), so it returns
    to the app's origin first: only there does the fetch carry the cookie.
    """
    target = json.dumps(origin)
    try:
        output = browser(
            session,
            "run-code",
            # run-code has no URL global, so the address is compared as text.
            f"async page => {{ if (!(page.url() + '/').startsWith({target} + '/')) "
            f"await page.goto({target} + '/'); "
            "return page.evaluate(async () => (await fetch("
            "'/api/v1/auth/logout', {method: 'POST', credentials: 'same-origin'}"
            ")).status); }",
        )
        if "### Result\n200" not in output:
            raise Failure("the app did not confirm it; the session stays valid")
    except Failure as error:
        print(f"{sheet_id}: sign-out failed: {error}", file=sys.stderr)


def stop(out: Path | None = None) -> int:
    if not STATE.exists():
        print("no persona sessions are open")
        return 0
    state = json.loads(STATE.read_text(encoding="utf-8"))
    personas = state.get("personas", {})
    if out is not None:
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
    saved: dict[str, list[str]] = {}
    for sheet_id, persona in personas.items():
        if out is not None:
            saved[sheet_id] = collect(sheet_id, persona["session"], out)
        if persona.get("signedIn"):
            sign_out(sheet_id, persona["session"], persona["origin"])
        discard_session(persona["session"])
        recordings = RECORDINGS / persona["session"]
        videos = sorted(recordings.glob("videos/*.webm"))
        traces = sorted(recordings.glob("traces/*.trace"))
        actions = ACTIONS / f"{persona['session']}.jsonl"
        if out is not None:
            if traces:
                # Never the raw trace: it holds the session cookie of the
                # sign-in handoff and every typed text.
                reduced = reduce_trace(
                    [
                        json.loads(line)
                        for line in traces[-1].read_text("utf-8").splitlines()
                        if line.strip()
                    ]
                )
                target = out / f"{sheet_id}-trace.jsonl"
                target.write_text(
                    "".join(json.dumps(e) + "\n" for e in reduced), encoding="utf-8"
                )
                target.chmod(0o600)
                saved[sheet_id].append(target.name)
            for found, name in (
                (videos, f"{sheet_id}.webm"),
                ([actions] if actions.exists() else [], f"{sheet_id}-actions.jsonl"),
            ):
                if found:
                    shutil.move(found[-1], out / name)
                    (out / name).chmod(0o600)
                    saved[sheet_id].append(name)
        actions.unlink(missing_ok=True)
    STATE.unlink()
    shutil.rmtree(RECORDINGS, ignore_errors=True)
    print(f"closed {len(personas)} persona sessions")
    for sheet_id, names in saved.items():
        print(f"{sheet_id}: {', '.join(names) or 'no recording'}")
    return 0


def wait(report: Path, minutes: float) -> int:
    """Block until the run's synthesis exists: 0 when it does, 3 if not yet.

    A headless session ends with its turn and takes the background workflow
    with it; it calls this until the run is done.
    """
    deadline = time.monotonic() + minutes * 60
    synthesis = report / "synthesis.md"
    while time.monotonic() < deadline:
        if synthesis.exists():
            print(f"done: {synthesis}")
            return 0
        time.sleep(10)
    reports = sorted(path.name for path in report.glob("*.md"))
    print(f"still running: {len(reports)} reports so far; call wait again")
    return 3


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    start_parser = commands.add_parser("start")
    start_parser.add_argument("--url", required=True)
    start_parser.add_argument("--public-url")
    start_parser.add_argument("--ca-file", type=Path)
    start_parser.add_argument("ids", nargs="*")
    stop_parser = commands.add_parser("stop")
    stop_parser.add_argument(
        "--collect",
        type=Path,
        help="report folder for each persona's video and final screenshot",
    )
    wait_parser = commands.add_parser("wait")
    wait_parser.add_argument("--report", type=Path, required=True)
    wait_parser.add_argument(
        "--minutes", type=float, default=1.5, help="at most this long (default 1.5)"
    )
    options = parser.parse_args(argv)
    try:
        if options.command == "wait":
            return wait(options.report, options.minutes)
        if options.command == "stop":
            return stop(options.collect)
        return start(options.url, options.public_url, options.ids, options.ca_file)
    except (Failure, SheetError) as error:
        print(f"persona-panel: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
