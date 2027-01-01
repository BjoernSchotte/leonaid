#!/bin/sh
set -eu

root=${1:-/workspace}
checker="$root/tools/pins/check.py"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM

python "$checker" "$root"
PYTHONPATH="$root" python "$root/tools/pins/peer_policy_test.py"
PYTHONPATH="$root" python "$root/tools/pins/image_digests_test.py"

make_fixture() {
  name=$1
  fixture="$tmp/$name"
  mkdir -p "$fixture/infra/locks"
  cp "$root/.tool-versions" \
    "$root/bun.lock" \
    "$root/package.json" \
    "$root/pyproject.toml" \
    "$root/renovate.json" \
    "$root/uv.lock" \
    "$fixture/"
  cp "$root/infra/locks/browser-artifacts.lock" \
    "$root/infra/locks/external-systems.lock" \
    "$root/infra/locks/images.env" \
    "$fixture/infra/locks/"
}

expect_failure() {
  name=$1
  pattern=$2
  fixture="$tmp/$name"
  if python "$checker" "$fixture" >"$tmp/$name.out" 2>&1; then
    echo "pin-test: ERROR: negative case $name unexpectedly passed" >&2
    exit 1
  fi
  if ! grep -F "$pattern" "$tmp/$name.out" >/dev/null; then
    echo "pin-test: ERROR: negative case $name missed '$pattern'" >&2
    cat "$tmp/$name.out" >&2
    exit 1
  fi
}

make_fixture latest
sed -i 's/twenty:v[0-9][0-9.]*@/twenty:latest@/' \
  "$tmp/latest/infra/locks/external-systems.lock"
expect_failure latest "forbidden latest tag"

make_fixture frontend-range
sed -i 's/\"prettier\": \"3\.6\.2\"/\"prettier\": \"^3.6.2\"/' \
  "$tmp/frontend-range/package.json"
expect_failure frontend-range "is not exactly pinned"

make_fixture python-range
sed -i 's/\"fastapi==\([^\"]*\)\"/\"fastapi>=\1\"/' \
  "$tmp/python-range/pyproject.toml"
expect_failure python-range "is not exactly pinned with =="

make_fixture python-hash
sed -i 's/hash = \"sha256:[a-f0-9]*\"/hash = \"\"/g' \
  "$tmp/python-hash/uv.lock"
expect_failure python-hash "invalid artifact hash"

make_fixture review-overdue
sed -i 's/"reviewedAt": "[0-9-]*"/"reviewedAt": "2000-01-01"/;
  s/"nextReviewOn": "[0-9-]*"/"nextReviewOn": "2000-03-01"/' \
  "$tmp/review-overdue/infra/locks/external-systems.lock"
expect_failure review-overdue "pin review OVERDUE since 2000-03-01"

make_fixture review-too-far
sed -i 's/"nextReviewOn": "[0-9-]*"/"nextReviewOn": "2099-01-01"/' \
  "$tmp/review-too-far/infra/locks/external-systems.lock"
expect_failure review-too-far "at most six months after reviewedAt"

make_fixture unlocked-image
# Split so that this script itself carries no unlocked pinned reference.
stale_digest=4c2cf9917bd1cbacc5e9b07320025bdb7cdf2df7b0ceaccb55e9dd7e30987419
mkdir -p "$tmp/unlocked-image/.github/workflows"
printf '%s\n' \
  'jobs:' \
  '  check:' \
  '    steps:' \
  '      - run: >-' \
  '          docker run --rm' \
  "          docker.io/library/python:3.13.5-slim-bookworm@sha256:$stale_digest" \
  '          python --version' \
  >"$tmp/unlocked-image/.github/workflows/stale.yml"
expect_failure unlocked-image "pinned image is not listed in infra/locks/external-systems.lock"

# A re-pin must reach documentation and data files too, not only builds.
make_fixture stale-data-digest
mkdir -p "$tmp/stale-data-digest/infra/upgrade"
printf '{"targetImage": "%s"}\n' \
  "docker.io/library/postgres:16.15-alpine3.24@sha256:$stale_digest" \
  >"$tmp/stale-data-digest/infra/upgrade/compatibility-matrix.json"
expect_failure stale-data-digest "compatibility-matrix.json:1: pinned image is not listed"

echo "pin-test: OK: positive and eight policy-rejection cases passed"
