"""Small helpers for the edge Jobs on Kubernetes (specs/edge-argocd).

Standard library only: the Jobs run in the Core image with a checkout of the
repository and nothing else.
"""

from __future__ import annotations

import base64
import http.client
import json
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
API_SERVER = "https://kubernetes.default.svc"


class KubernetesError(Exception):
    """The Kubernetes API refused a request."""


def _request(
    method: str, path: str, body: dict[str, object] | None = None
) -> dict[str, object] | None:
    token = (SERVICE_ACCOUNT / "token").read_text(encoding="utf-8").strip()
    context = ssl.create_default_context(cafile=str(SERVICE_ACCOUNT / "ca.crt"))
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        API_SERVER + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, context=context, timeout=15) as response:
            payload: dict[str, object] = json.loads(response.read() or b"{}")
            return payload
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise KubernetesError(f"{method} {path}: HTTP {error.code}") from error


def namespace() -> str:
    return (SERVICE_ACCOUNT / "namespace").read_text(encoding="utf-8").strip()


def secret_exists(name: str) -> bool:
    return (
        _request("GET", f"/api/v1/namespaces/{namespace()}/secrets/{name}") is not None
    )


def create_secret(name: str, values: dict[str, str]) -> None:
    body: dict[str, object] = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "labels": {"app.kubernetes.io/part-of": "leonaid"}},
        "type": "Opaque",
        "data": {
            key: base64.b64encode(value.encode()).decode()
            for key, value in values.items()
        },
    }
    _request("POST", f"/api/v1/namespaces/{namespace()}/secrets", body)


def run(prefix: str, *command: str) -> None:
    """Run one step; its own output goes straight to the Job log."""
    print(f"{prefix}: running {' '.join(command[:4])}", flush=True)
    completed = subprocess.run(command, check=False)
    if completed.returncode != 0:
        raise SystemExit(
            f"{prefix}: FAILED ({completed.returncode}): {' '.join(command[:4])}"
        )


def https_status(address: str, port: int, host: str, path: str) -> int:
    """Status of GET https://host/path, connected to address:port.

    The proxy serves its local CA (LEONAID_EDGE_TLS) and only names it knows
    (strict SNI), so the check sends the public host name as SNI and Host but
    does not verify the certificate; the cluster ingress verifies nothing else.
    """
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((address, port), timeout=10) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            connection = http.client.HTTPConnection(host)
            connection.sock = tls
            connection.request(
                "GET", path, headers={"Host": host, "User-Agent": "leonaid-edge-smoke"}
            )
            return connection.getresponse().status


def notify(url: str, message: str) -> None:
    if not url:
        return
    request = urllib.request.Request(url, data=message.encode(), method="POST")
    try:
        urllib.request.urlopen(request, timeout=10).close()
    except OSError as error:
        print(f"edge: NOTE: the notification failed: {error}", file=sys.stderr)
