#!/bin/sh
# Build the LeonAid images of tools/release/docker-bake.hcl in CI.
#
# bake.sh push   Push every image as <registry>/<name>:sha-$GITHUB_SHA (the
#                Build job; CACHE_WRITE=true on main also exports the registry
#                layer cache). Writes "images=<name>=<registry>/<name>@<digest>
#                ..." to $GITHUB_OUTPUT and LEONAID_PREBUILT_IMAGES to
#                $GITHUB_ENV (tools/testing/image_tags.py pulls from it).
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
    metadata="$RUNNER_TEMP/bake-metadata.json"
    TAG="sha-$GITHUB_SHA" REVISION="$GITHUB_SHA" \
      docker buildx bake --file "$root/tools/release/docker-bake.hcl" \
      --push --metadata-file "$metadata"
    images=$(python3 - "$metadata" <<'EOF'
import json, re, sys

metadata = json.load(open(sys.argv[1], encoding="utf-8"))
words = []
for name, entry in sorted(metadata.items()):
    if not isinstance(entry, dict) or "image.name" not in entry:
        continue
    digest = entry.get("containerimage.digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        sys.exit(f"bake: {name}: no pushed digest")
    repository = entry["image.name"].split(",")[0].rsplit(":", 1)[0]
    words.append(f"{name}={repository}@{digest}")
print(" ".join(words))
EOF
)
    echo "images=$images" >>"$GITHUB_OUTPUT"
    echo "LEONAID_PREBUILT_IMAGES=$images" >>"$GITHUB_ENV"
    printf '%s\n' $images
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
