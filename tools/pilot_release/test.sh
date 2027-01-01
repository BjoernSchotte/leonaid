#!/bin/sh
set -eu

root=${1:-$(pwd)}
root=$(cd "$root" && pwd)
# all, or one part of tools/upgrade/test.sh: upgrade, failure, rollback.
part=${2:-all}
. "$root/infra/locks/images.env"
artifact_name=pilot043
[ "$part" = all ] || artifact_name=pilot043-$part
artifact_directory="$root/.artifacts/$artifact_name"

rm -rf "$artifact_directory"
mkdir -p "$artifact_directory"

docker run --rm \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  python tools/pilot_release/contract_test.py

LEONAID_UPGRADE_PART="$part" LEONAID_UPGRADE_ARTIFACT_DIR="$artifact_directory" \
  /bin/sh "$root/tools/upgrade/test.sh" "$root"

docker run --rm \
  --env PYTHONPATH=/workspace \
  --volume "$root:/workspace:ro" \
  --workdir /workspace \
  "$PYTHON_IMAGE" \
  python tools/pilot_release/verify_artifacts.py \
    /workspace "/workspace/.artifacts/$artifact_name" "$part"

echo "pilot-release-test: OK: part $part proven with two real release versions"
