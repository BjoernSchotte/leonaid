#!/usr/bin/env python3
"""Proof that main's Build job built an inputs-<hash> image.

A tag says nothing about who pushed it: pull request builds hold
`packages: write` too, so a same-repository pull request with a changed
build script could push <name>:inputs-<hash> itself. Therefore the attest
job of ci.yml (runs on main only, after the Build job) signs one GitHub
artifact attestation (Sigstore, actions/attest) per Build run that names
every image it built: subject = <repository>@<digest>, predicate (type
PREDICATE_TYPE) = {"commit", "images": [{"name", "repository", "digest",
"key"}]}. The signing certificate carries the workflow file and the git ref
of the run; a pull request run signs as refs/pull/<n>/merge and cannot
obtain a certificate for refs/heads/main.

verify() accepts a digest only if `gh attestation verify` finds such an
attestation signed by this repository's .github/workflows/ci.yml on
refs/heads/main, on a GitHub-hosted runner, and its predicate names the
same repository, digest and input key. The key check stops a pull request
from retagging an older genuine main image under a newer key (a downgrade).
build_images.py reuses an inputs-<hash> image only if it verifies (else it
rebuilds and replaces the tag); promote.py (edge channel, release) refuses
any digest that does not verify.

Needs gh on PATH with GH_TOKEN (attestations: read) and the Docker
credentials of the registry (gh reads the manifest). Stdlib only.

  provenance.py verify REPOSITORY@DIGEST KEY   exit 0 if verified
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Callable, Iterable, Protocol

PREDICATE_TYPE = "https://leonaid.org/attestations/image-inputs/v1"
SIGNER_WORKFLOW = ".github/workflows/ci.yml"
SOURCE_REF = "refs/heads/main"
# gh fetches Sigstore's trust root on first use; that fetch fails now and then
# ("public good verifier is not available (initialization may have failed)").
# Such a failure says nothing about the image, so it is retried. A definite
# answer ("no attestations found", a mismatch) is never retried.
ATTEMPTS = 3
DEFINITE = ("no attestations found", "verification failed", "does not match")

Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def run(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(arguments, capture_output=True, text=True, check=False)


class Provenance(Protocol):
    def verify(self, repository: str, digest: str, key: str) -> str | None:
        """None if main's Build job attested REPOSITORY@DIGEST under KEY, else why not."""


def predicate(
    commit: str, images: Iterable[tuple[str, str, str, str]]
) -> dict[str, object]:
    """The attested statement of one Build run: (name, repository, digest, key) each."""
    return {
        "commit": commit,
        "images": [
            {"name": name, "repository": repository, "digest": digest, "key": key}
            for name, repository, digest, key in images
        ],
    }


class GitHubAttestations:
    """`gh attestation verify` against this repository's attestations."""

    def __init__(
        self,
        repository: str | None = None,
        runner: Runner = run,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        slug: str = repository or os.environ.get("GITHUB_REPOSITORY") or ""
        if slug.count("/") != 1:
            raise ValueError(
                "set GITHUB_REPOSITORY=<owner>/<repo>: attestations are verified "
                "against that repository"
            )
        self.repository = slug
        self.runner = runner
        self.sleep = sleep

    def verify(self, repository: str, digest: str, key: str) -> str | None:
        for attempt in range(1, ATTEMPTS + 1):
            result = self._gh_verify(repository, digest)
            if result.returncode == 0 or attempt == ATTEMPTS:
                break
            if any(answer in result.stderr.lower() for answer in DEFINITE):
                break
            print(
                f"provenance: gh attestation verify of {repository}@{digest} failed "
                f"without an answer (attempt {attempt}/{ATTEMPTS}); retrying",
                file=sys.stderr,
            )
            self.sleep(2.0 * attempt)
        if result.returncode != 0:
            reason = " ".join(result.stderr.split()) or f"exit {result.returncode}"
            return f"no attestation by main's Build job ({reason})"
        return self._match(result.stdout, repository, digest, key)

    def _gh_verify(
        self, repository: str, digest: str
    ) -> subprocess.CompletedProcess[str]:
        return self.runner(
            [
                "gh",
                "attestation",
                "verify",
                f"oci://{repository}@{digest}",
                "--repo",
                self.repository,
                "--signer-workflow",
                f"{self.repository}/{SIGNER_WORKFLOW}",
                "--source-ref",
                SOURCE_REF,
                "--deny-self-hosted-runners",
                "--predicate-type",
                PREDICATE_TYPE,
                "--format",
                "json",
            ]
        )

    @staticmethod
    def _match(stdout: str, repository: str, digest: str, key: str) -> str | None:
        try:
            verified = json.loads(stdout)
        except json.JSONDecodeError as error:
            return f"unreadable gh output ({error})"
        wanted = {"repository": repository, "digest": digest, "key": key}
        for entry in verified if isinstance(verified, list) else []:
            statement = entry.get("verificationResult", {}).get("statement", {})
            images = statement.get("predicate", {}).get("images")
            if statement.get("predicateType") != PREDICATE_TYPE or not isinstance(
                images, list
            ):
                continue
            for image in images:
                if isinstance(image, dict) and all(
                    image.get(field) == value for field, value in wanted.items()
                ):
                    return None
        return f"main's attestations of this digest do not name key {key}"


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 3 or arguments[0] != "verify" or "@" not in arguments[1]:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 64
    repository, digest = arguments[1].split("@", 1)
    try:
        problem = GitHubAttestations().verify(repository, digest, arguments[2])
    except ValueError as error:
        print(f"provenance: ERROR: {error}", file=sys.stderr)
        return 1
    if problem:
        print(f"provenance: NOT VERIFIED: {arguments[1]}: {problem}", file=sys.stderr)
        return 1
    print(f"provenance: OK: {arguments[1]} built by main's Build job as {arguments[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
