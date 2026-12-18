#!/bin/sh
# Point the branch deploy/edge, which Argo CD deploys (specs/edge-argocd), at
# the build the CI job edge just published.
#
# Usage: publish-edge-branch.sh RELEASE_IMAGES_ENV
# Environment: GITHUB_SHA, GITHUB_REPOSITORY, GH_TOKEN (contents: write).
#
# The new commit holds deploy/k8s of GITHUB_SHA plus the release component
# with the digests of release-images.env. Its parent is the previous
# deploy/edge commit, so `git log deploy/edge` is the deployment history and
# `git revert` there rolls edge back. Push without force: a concurrent writer
# makes this fail instead of being overwritten.
set -eu
release_images=$1
: "${GITHUB_SHA:?}" "${GITHUB_REPOSITORY:?}" "${GH_TOKEN:?}"
root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$root"
branch=deploy/edge
auth="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$GH_TOKEN" | base64 | tr -d '\n')"
remote="https://github.com/$GITHUB_REPOSITORY.git"
git_auth() { git -c "http.https://github.com/.extraheader=$auth" "$@"; }

# Same rule as the edge release: only main's tip moves edge, so a late run
# never deploys an older build over a newer one.
tip=$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)
if [ "$tip" != "$GITHUB_SHA" ]; then
  echo "publish-edge-branch: main moved to $tip; its own run deploys edge"
  exit 0
fi

parent=
if git_auth fetch --quiet --depth 1 "$remote" "refs/heads/$branch:refs/remotes/edge-deploy/current" 2>/dev/null; then
  parent=$(git rev-parse refs/remotes/edge-deploy/current)
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
python3 tools/deploy/edge_release.py "$release_images" "$work/release.yaml"
blob=$(git hash-object -w "$work/release.yaml")
export GIT_INDEX_FILE="$work/index"
git read-tree --empty
git read-tree --prefix=deploy/k8s/ "$GITHUB_SHA:deploy/k8s"
git update-index --add --cacheinfo "100644,$blob,deploy/k8s/overlays/edge/release/kustomization.yaml"
tree=$(git write-tree)
unset GIT_INDEX_FILE

if [ -n "$parent" ] && [ "$(git rev-parse "$parent^{tree}")" = "$tree" ]; then
  echo "publish-edge-branch: $branch already deploys this build"
  exit 0
fi
short=$(printf '%.7s' "$GITHUB_SHA")
message="edge-$short: deploy main at $GITHUB_SHA"
if [ -n "$parent" ]; then
  commit=$(GIT_AUTHOR_NAME=leonaid-edge GIT_AUTHOR_EMAIL=noreply@github.com \
    GIT_COMMITTER_NAME=leonaid-edge GIT_COMMITTER_EMAIL=noreply@github.com \
    git commit-tree "$tree" -p "$parent" -m "$message")
else
  commit=$(GIT_AUTHOR_NAME=leonaid-edge GIT_AUTHOR_EMAIL=noreply@github.com \
    GIT_COMMITTER_NAME=leonaid-edge GIT_COMMITTER_EMAIL=noreply@github.com \
    git commit-tree "$tree" -m "$message")
fi
git_auth push --quiet "$remote" "$commit:refs/heads/$branch"
echo "publish-edge-branch: $branch -> $commit ($message)"
