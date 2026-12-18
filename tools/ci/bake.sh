#!/bin/sh
# Build the LeonAid images of tools/release/docker-bake.hcl in CI.
#
# bake.sh push   Make sure every image exists as <registry>/<name>:inputs-<hash
#                of the files its build reads at HEAD>, building only missing
#                ones (tools/release/build_images.py,
#                tools/release/image_inputs.py; the Build job; CACHE_WRITE=true
#                on main also exports the registry layer cache). Writes
#                "images=<name>=<registry>/<name>@<digest>
#                ..." to $GITHUB_OUTPUT and LEONAID_PREBUILT_IMAGES to
#                $GITHUB_ENV (tools/testing/image_tags.py pulls from it).
#                CACHE_REFRESH=true (nightly) re-exports the layer cache
#                even when every image was reused.
# bake.sh warm [TARGET...]
#                Without push rights (fork pull requests): only fill this job's
#                builder from the registry cache, so the Compose builds of the
#                test harness hit it; the images are discarded.
set -eu

root=$(cd "$(dirname "$0")/../.." && pwd)
mode=${1:?usage: bake.sh push|warm [TARGET...]}
shift
# The repository's own registry; pull requests run in the base repository.
REGISTRY="ghcr.io/$(printf '%s' "$GITHUB_REPOSITORY_OWNER" | tr '[:upper:]' '[:lower:]')/leonaid"
export REGISTRY
case $mode in
  push)
    # Content-addressed per image: a commit that leaves an image's inputs
    # alone (docs, CI, another image) reuses that image and its digest; an
    # input tag never moves.
    REVISION=$GITHUB_SHA
    export REVISION
    bake="$root/tools/release/docker-bake.hcl"
    docker buildx bake --file "$bake" --print >"$RUNNER_TEMP/bake.json"
    images=$(python3 "$root/tools/release/build_images.py" --file "$bake" \
      --bake "$RUNNER_TEMP/bake.json" --revision HEAD \
      --metadata "$RUNNER_TEMP/bake-metadata.json")
    echo "images=$images" >>"$GITHUB_OUTPUT"
    echo "LEONAID_PREBUILT_IMAGES=$images" >>"$GITHUB_ENV"
    printf '%s\n' $images
    # A push to main mostly reuses the images its pull request built, so it
    # builds and exports nothing and the layer cache would go stale. The
    # nightly run (CACHE_REFRESH=true) re-exports it: a cache-only bake from
    # the current cache; nothing is pushed or tagged.
    if [ "${CACHE_REFRESH:-false}" = true ] && [ "${CACHE_WRITE:-false}" = true ]; then
      docker buildx bake --file "$bake" --provenance=false --sbom=false \
        --set '*.output=type=cacheonly' >&2
    fi
    ;;
  warm)
    docker buildx bake --file "$root/tools/release/docker-bake.hcl" \
      --provenance=false --sbom=false \
      --set '*.output=type=oci,dest=/dev/null' "$@"
    ;;
  *)
    echo "bake: ERROR: unknown mode $mode" >&2
    exit 64
    ;;
esac
