#!/bin/sh
# The canonical Compose application's images: in CI the ones the Build job
# pushed (LEONAID_PREBUILT_IMAGES), otherwise built; then the production
# runtime checks of the public and proxy images.
set -eu

root=$(cd "$(dirname "$0")/../.." && pwd)
artifact_directory=${LEONAID_CI_ARTIFACT_DIR:-"$root/.artifacts/ci/build"}
case "$artifact_directory" in
  /*) ;;
  *) artifact_directory="$root/$artifact_directory" ;;
esac
mkdir -p "$artifact_directory"

project=leonaid-ci-build
compose() {
  docker compose --project-name "$project" --env-file "$root/.env.local" \
    --file "$root/infra/compose/compose.yml" "$@"
}
. "$root/tools/testing/owned_teardown.sh"

build_shared_images
compose config --images | sort >"$artifact_directory/compose-images.txt"

/bin/sh "$root/tools/ci/public-runtime.sh" "$project-public"
/bin/sh "$root/tools/ci/proxy-runtime.sh" "$project-proxy" "$root/.env.local"

echo "ci-build: OK: kanonische Compose-Anwendung gebaut"
