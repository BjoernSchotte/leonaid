#!/bin/sh
# Cut a LeonAid release: ./leonaid release [--dry-run] [--no-ci-check]
#   on main               -> vYYYY.M.N   (N counts releases within the UTC month)
#   on release/YYYY.M.N   -> vYYYY.M.N.P (fix release on top of vYYYY.M.N)
#
# Requires a clean tree whose HEAD is pushed and green in CI (every check run
# finished without failure and ci.yml's CI gate succeeded; a published edge
# build proves nothing, it does not wait for the checks). Sets an annotated
# tag with notes from the Conventional Commits and pushes it. The tag starts
# .github/workflows/release.yml, which promotes the images CI built and tested
# for HEAD's tree (tree-<git tree>) to the version by digest and publishes the GitHub
# release with the image references and manifests. Before any image tag that
# workflow requires the full vulnerability gate on exactly these digests and
# the pinned third-party images (the passed edge scan record of the same tree
# and digests, at most 24 hours old, or its own scan) and refuses the release
# on any unwaived fixable
# HIGH/CRITICAL finding (the green CI checked here blocks only findings in
# targets a change touched), so this refuses early while main's
# security-remediation issue (nightly-watchdog.yml) is open.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cd "$(git rev-parse --show-toplevel)"
. "$here/release-lib.sh"
die() {
  echo "release: $*" >&2
  exit 1
}

dry=0
ci_check=1
for argument in "$@"; do
  case $argument in
    --dry-run) dry=1 ;;
    --no-ci-check) ci_check=0 ;;
    *)
      echo "usage: ./leonaid release [--dry-run] [--no-ci-check]" >&2
      exit 2
      ;;
  esac
done

branch=$(git symbolic-ref --short -q HEAD) || die "detached HEAD"
[ -z "$(git status --porcelain)" ] || die "uncommitted changes"
# --force: the edge channel moves the git tag "edge"; release tags never move.
git fetch -q --force --tags origin
[ "$(git rev-parse HEAD)" = "$(git rev-parse -q --verify "origin/$branch" || true)" ] ||
  die "HEAD is not origin/$branch (push or pull first)"
case $branch in
  main) version=$(next_version) ;;
  release/*)
    base=${branch#release/}
    echo "$base" | grep -Eq "$_base_re" || die "releases come from main or release/YYYY.M.N, not $branch"
    git merge-base --is-ancestor "v$base" HEAD 2>/dev/null || die "v$base is not in this branch"
    version=$(next_fix "$base")
    ;;
  *) die "releases come from main or release/YYYY.M.N, not $branch" ;;
esac

# All check runs on the commit finished, none failed, the CI gate (the
# required check of ci.yml) succeeded, and so did the upgrade rehearsal (the
# newest release upgraded to this commit's edge build, ci.yml job
# upgrade-rehearsal): the edge channel publishes before the checks finish, so
# a published edge build says nothing about them.
# RELEASE_CHECK_RUNS (a file of "name<TAB>status<TAB>conclusion" lines)
# replaces the GitHub query in tests.
ci_state() {
  if [ -n "${RELEASE_CHECK_RUNS:-}" ]; then
    cat "$RELEASE_CHECK_RUNS"
  else
    gh api "repos/{owner}/{repo}/commits/$1/check-runs?per_page=100" --paginate \
      --jq '.check_runs[] | [.name, .status, (.conclusion // "")] | @tsv'
  fi | awk -F '\t' '
    $2 != "completed" { pending++ ; next }
    $3 != "success" && $3 != "skipped" && $3 != "neutral" { failed++ }
    $1 == "CI gate" && $3 == "success" { gate++ }
    $1 == "Upgrade rehearsal" && $3 == "success" { rehearsal++ }
    { total++ }
    END {
      if (failed) print "failed"
      else if (pending) print "pending"
      else if (!total) print "none"
      else if (!gate) print "no-gate"
      else if (!rehearsal) print "no-rehearsal"
      else print "green"
    }'
}

require_green_ci() {
  [ "$ci_check" = 1 ] || return 0
  state=$(ci_state "$1") || die "cannot read the CI state of $1"
  case $state in
    green) ;;
    pending) die "CI still runs on $1; wait for it" ;;
    none) die "no CI checks found on $1" ;;
    no-gate) die "no successful CI gate on $1; a release needs ci.yml's gate on this commit" ;;
    no-rehearsal) die "no successful upgrade rehearsal on $1; release a main commit whose push rehearsed the upgrade (ci.yml job upgrade-rehearsal)" ;;
    *) die "CI failed on $1; fix it before releasing" ;;
  esac
}

# The issue lists main's unwaived fixable HIGH/CRITICAL findings; release.yml
# would refuse the release after the tag. --no-ci-check skips this too.
require_no_known_vulnerability() {
  [ "$ci_check" = 1 ] || return 0
  issue=$(gh issue list --label security-remediation --state open --limit 1 \
    --json number --jq '.[0].number // empty') ||
    die "cannot read the security-remediation issues"
  [ -z "$issue" ] ||
    die "issue #$issue lists unwaived vulnerabilities on main; release.yml would refuse the release"
}

start_release_workflow() {
  if [ -n "${RELEASE_WORKFLOW_COMMAND:-}" ]; then
    $RELEASE_WORKFLOW_COMMAND "$1"
    return
  fi
  gh workflow run release.yml --ref "$1"
}

# Resume: a release tag on HEAD means an earlier run stopped after tagging.
# Push a tag that is missing on origin, or start the release workflow if the
# tag is there but the GitHub release is still missing. Never set a new tag.
done_tag=$(git tag --points-at HEAD | grep -E "$_release_re|$_fix_re" | sort_versions | tail -1 || true)
case $branch in
  release/*)
    [ "$done_tag" != "v$base" ] ||
      die "nothing to release: no commit since v$base on $branch"
    ;;
esac
if [ -n "$done_tag" ]; then
  echo "LeonAid ${done_tag#v} is tagged already: resuming"
  [ "$dry" = 0 ] || exit 0
  # A tag that never reached origin: pushing it starts the workflow (on:
  # push tags). Starting it once more would only run the same promotion twice.
  if [ -z "$(git ls-remote --tags origin "refs/tags/$done_tag")" ]; then
    git push -q origin "$done_tag"
    echo "release: pushed $done_tag; the release workflow promotes the images now"
    exit 0
  fi
  gh auth status >/dev/null 2>&1 || die "gh is not logged in"
  if gh release view "$done_tag" >/dev/null 2>&1; then
    echo "release: GitHub release $done_tag exists; nothing to do"
    exit 0
  fi
  start_release_workflow "$done_tag"
  echo "release: started the release workflow for $done_tag"
  exit 0
fi

previous=$(last_tag HEAD)
notes=$(release_notes "$previous" HEAD)
echo "LeonAid $version (since ${previous:-the beginning})"
printf '%s\n' "$notes"
[ "$dry" = 0 ] || exit 0

gh auth status >/dev/null 2>&1 || die "gh is not logged in"
require_green_ci "$(git rev-parse HEAD)"
require_no_known_vulnerability
# verbatim: the default cleanup would drop the "### " headings of the notes.
git tag -a --cleanup=verbatim "v$version" -m "LeonAid $version" -m "$notes"
git push -q origin "v$version"
echo "release: pushed v$version; the release workflow promotes the images now"
echo "release: follow it with: gh run list --workflow release.yml --limit 1"
