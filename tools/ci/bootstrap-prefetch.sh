#!/bin/sh
# Prepare a runner for one job: the locked toolchains and the images its suite
# starts with, all at once. Unpacking images keeps the runner's four cores and
# its disk (about 220 MB/s) busy, so a profile names only what its jobs use:
#
#   toolchains  no image; the suite pulls the few it needs
#   seed        the test stack
#   emdash      the test stack and the campaign site
#   browser     the test stack and Playwright
#   survey      the test stack without Twenty (E-031) and Playwright
#   journey     the same, and Twenty for the survey journey, its last suite
#   pilot       the production stack: every own image, Twenty, backup, monitoring
#   release-upgrade, release-failure, release-rollback
#               the release the upgrade proof starts from, then what the part
#               needs later: Playwright, the current Twenty, or both
#
# The test stack includes the images the Build job pushed
# (LEONAID_PREBUILT_IMAGES); tools/testing/image_tags.py tags them later.
# Playwright (1 GB) is pulled last and not waited for: the stack starts
# meanwhile, and tools/testing/shared_stack.py waits for it before the first
# test. "$LEONAID_BROWSER_PREFETCH/status" appears when that pull ended. What a
# later suite needs follows it; Docker joins a pull already under way.
set -eu
root=$(cd "$(dirname "$0")/../.." && pwd)
. "$root/infra/locks/images.env"
. "$root/tools/testing/phase.sh"
# Else the first leaf pulls them (5-8 s).
stack="$POSTGRES_IMAGE $VALKEY_IMAGE $RUSTFS_IMAGE $MAILPIT_IMAGE $ALPINE_IMAGE"
for prebuilt in ${LEONAID_PREBUILT_IMAGES:-}; do
  case ${1:-}:$prebuilt in
    pilot:*) stack="$stack ${prebuilt#*=}" ;;
    emdash:pwa=* | emdash:survey-validator=* | survey:pwa=* | journey:pwa=*) ;;
    emdash:campaign-site=*) stack="$stack ${prebuilt#*=}" ;;
    *:campaign-site=*) ;;
    *) stack="$stack ${prebuilt#*=}" ;;
  esac
done
# The upgrade proof starts on the images of the previous release.
source="$TWENTY_UPGRADE_SOURCE_IMAGE $POSTGRES_UPGRADE_SOURCE_IMAGE $REDIS_UPGRADE_SOURCE_IMAGE"
source="$source $RUSTFS_UPGRADE_SOURCE_IMAGE $RESTIC_IMAGE"
browser="" later=""
case ${1:-} in
  toolchains) images="" ;;
  seed | emdash) images="$TWENTY_IMAGE $stack" ;;
  browser) images="$TWENTY_IMAGE $stack" browser=$PLAYWRIGHT_IMAGE ;;
  survey) images=$stack browser=$PLAYWRIGHT_IMAGE ;;
  journey) images=$stack browser=$PLAYWRIGHT_IMAGE later=$TWENTY_IMAGE ;;
  pilot) images="$TWENTY_IMAGE $stack $RESTIC_IMAGE $PROMETHEUS_IMAGE $ALERTMANAGER_IMAGE" ;;
  release-upgrade) images="$source $stack" browser=$PLAYWRIGHT_IMAGE later=$TWENTY_IMAGE ;;
  release-failure) images="$source $stack" browser=$TWENTY_IMAGE ;;
  release-rollback) images="$source $stack" browser=$PLAYWRIGHT_IMAGE ;;
  *) echo "unknown prefetch profile: ${1:-}" >&2; exit 64 ;;
esac
proof=$(mktemp -d)
pids=""
cleanup() {
  status=$?
  for pid in $pids; do kill "$pid" 2>/dev/null || true; done
  rm -rf "$proof"
  exit "$status"
}
trap cleanup EXIT HUP INT TERM
index=0
for reference in $images; do
  index=$((index + 1))
  phase image-prefetch docker pull "$reference" > "$proof/$index.log" 2>&1 &
  pids="$pids $!"
done
phase bootstrap "$root/leonaid" bootstrap
index=0
for pid in $pids; do
  index=$((index + 1))
  if ! wait "$pid"; then cat "$proof/$index.log" >&2; exit 1; fi
  tail -n 1 "$proof/$index.log"
done
pids=""
if [ -n "$browser" ]; then
  if [ -z "${LEONAID_BROWSER_PREFETCH:-}" ]; then
    phase image-prefetch docker pull --quiet "$browser"
    [ -z "$later" ] || phase image-prefetch docker pull --quiet "$later"
  else
    mkdir -p "$LEONAID_BROWSER_PREFETCH"
    # shellcheck disable=SC2016 # expanded by the inner shell
    nohup sh -c '
      status=0
      sh "$1/tools/ci/retry-infra.sh" docker pull --quiet "$2" >"$3/log" 2>&1 || status=$?
      echo "$status" >"$3/status.tmp"
      mv "$3/status.tmp" "$3/status"
      # A failure here costs nothing: the suite pulls what is missing.
      [ -z "$4" ] || docker pull --quiet "$4" >>"$3/log" 2>&1
    ' browser-prefetch "$root" "$browser" "$LEONAID_BROWSER_PREFETCH" "$later" </dev/null >/dev/null 2>&1 &
  fi
fi
