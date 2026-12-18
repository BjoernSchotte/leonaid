#!/bin/sh
# The release files of one commit, for a CalVer release and the edge channel
# alike: release-images.env, release-manifest.json, release-manifest-cms.json
# and SHA256SUMS in $OUT.
#
#   release-files.sh VERSION TAG [--move|--dry-run] [--expect FILE]
#
# Promotes the CI-built <image>:tree-<git tree of $REVISION> of every image of
# tools/release/docker-bake.hcl to <image>:TAG by digest
# (tools/release/promote.py; --move lets an existing TAG move, --dry-run tags
# nothing, --expect refuses digests other than the scanned ones), renders infra/pilot/production.env.example with these images and
# creates both release manifests from the effective pilot Compose
# configuration. Needs REGISTRY, REVISION and OUT; the Docker CLI must be
# logged in to the registry.
set -eu

version=${1:?usage: release-files.sh VERSION TAG [--move|--dry-run]}
tag=${2:?usage: release-files.sh VERSION TAG [--move|--dry-run]}
shift 2
root=$(cd "$(dirname "$0")/../.." && pwd)
. "$root/infra/locks/images.env"
mkdir -p "$OUT"

source="tree-$(git -C "$root" rev-parse "$REVISION^{tree}")"
TAG=$source docker buildx bake --file "$root/tools/release/docker-bake.hcl" --print >"$OUT/bake.json"
python3 "$root/tools/release/promote.py" --bake "$OUT/bake.json" --source "$source" \
  --commit "$REVISION" --version "$version" --tag "$tag" \
  --output "$OUT/release-images.env" "$@"

# Stdlib Python without network on the repository, read-only.
offline_python() {
  docker run --rm --network none --user "$(id -u):$(id -g)" \
    -e PYTHONPATH=/workspace -v "$root:/workspace:ro" -v "$OUT:/out" \
    "$PYTHON_IMAGE" python "$@"
}
offline_python /workspace/tools/release/release_assets.py render-env \
  --template /workspace/infra/pilot/production.env.example \
  --images /out/release-images.env --output /out/compose.env

# Installations with campaign pages (LEONAID_CMS_ENABLED=true) deploy with the
# CMS release contract (schema 2) of the same images.
for schema in 1 2; do
  case $schema in
    1) suffix= profile= ;;
    2) suffix=-cms profile="--profile emdash" ;;
  esac
  # shellcheck disable=SC2086 # empty or one profile flag
  docker compose --env-file "$OUT/compose.env" \
    --file "$root/infra/compose/compose.yml" --file "$root/infra/pilot/compose.yml" \
    $profile config --format json >"$OUT/compose-config$suffix.json"
  offline_python /workspace/tools/pilot_release/manifest.py create \
    --root /workspace --release-id "leonaid-$version$suffix" \
    --version "$version" --git-commit "$REVISION" \
    --deployment-mode production --schema-version "$schema" \
    --compose-config "/out/compose-config$suffix.json" \
    --output "/out/release-manifest$suffix.json"
done
(cd "$OUT" && sha256sum release-images.env release-manifest.json release-manifest-cms.json >SHA256SUMS)
echo "release-files: OK: $version of $REVISION in $OUT"
