---
title: Release a version
description: Cut a CalVer release that publishes digest-pinned images and a release manifest.
docId: DOC-P038
audience: [ops, dev]
diataxis: how-to
contentRevision: 5
reviewedRevision: 5
verifiedAgainst: 79ca0c235cd333c3ac2ab5616d42a9b958d8afdd
reviewer: Claude Code (Prüfung durch Björn Schotte offen)
---

LeonAid versions use CalVer. A release is `vYYYY.M.N`: the UTC year and month
without a leading zero, and `N` counting the releases in that month from 1. A
fix release is `vYYYY.M.N.P` on top of exactly one release. Tags are annotated
and are never moved, deleted or reused.

## Release from main

1. Merge everything for the release into `main`, pull it and wait until CI on
   the last commit is green.
2. Run `./leonaid release --dry-run`. It shows the next version and the notes
   grouped from the Conventional Commits since the previous release.
3. Run `./leonaid release`. It checks a clean tree, that `HEAD` equals
   `origin/main`, green CI with a successful `CI gate` check on `HEAD`, no
   open `security-remediation` issue and a `gh` login, then pushes the tag.
4. The tag starts the `Release` workflow. It builds nothing. CI's Build job
   pushed each of the seven LeonAid images as
   `ghcr.io/<owner>/leonaid/<name>:inputs-<hash>` on `main`, and CI tested
   these on `main`. The hash covers only the committed files that image's
   build reads (its Dockerfile, the sources it copies, the lockfiles) and the
   build procedure (bake file, build scripts, CI Build job), so an image that
   a commit does not touch keeps its tag and its digest, and an upgrade
   leaves its service running. Only builds on `main` push `inputs-<hash>`;
   a pull request pushes `branch-inputs-<hash>` for its own tests. The price:
   `main` builds the images a merge changed once more (from the layer
   cache). A tag alone proves nothing, because pull request builds may push
   images too. So after each build on `main` the CI job `attest` signs a
   GitHub artifact attestation for the images it built. The attestation
   names the image, its digest and its input key, and only a run of
   `ci.yml` on `refs/heads/main` can sign it.
   The workflow first requires the successful `CI gate` of the tagged commit
   again. Then it checks the attestation of every digest
   (`gh attestation verify`) and refuses the whole release if one is
   missing. So code that is not merged can never place an image that a
   release promotes, not even under the right tag. Then the full
   vulnerability gate must have passed on exactly these
   digests: the workflow reuses the scan record of the `edge` pre-release
   when it names the same commit content and digests, passed and is at most
   24 hours old (the job summary says "reusing the edge scan record");
   otherwise it scans the images itself, which takes about three minutes
   more. The workflow tags each one as `<name>:<version>` with the same digest,
   reads every tag back and publishes the GitHub release with four files:
   - `release-images.env`: the version, the commit and the seven image
     references with tag and digest (`./leonaid upgrade` writes them into the
     environment file by digest alone);
   - `release-manifest.json`: the production release manifest;
   - `release-manifest-cms.json`: the manifest for installations with
     campaign pages;
   - `SHA256SUMS` for these three files;
   - `vulnerability-scan.json`: the record of the full scan the release
     relies on (not part of `SHA256SUMS`; `./leonaid upgrade` does not read
     it).

The workflow stops before it tags anything when an image of the commit is
missing ("main's Build job has not pushed images for <commit>"): wait for the
CI run of the commit, or rerun it. It also stops when an image has no
attestation from `main`'s Build job ("refusing images that main's Build job
did not attest"): the next CI run on `main` (a push, the nightly run or
`gh workflow run ci.yml --ref main`) rebuilds such an image and attests it;
then start the release again. It never moves a version tag to another
digest.

To check a commit before tagging it, start the workflow by hand with
`gh workflow run release.yml --ref main -f dry-run=true`. It resolves the
commit's images, builds the release files and shows them in the job
summary; it tags and publishes nothing.

## Edge channel

Every push to `main` also publishes the GitHub pre-release `edge` for
staging, about two minutes after the push: right after CI's Build job, before
the other checks finish. Edge is an early warning, not a tested build; a red
check on `main` stays visible in the CI run and in the watchdog issue, and a
release still requires the green `CI gate` of its commit. Edge has the same
four files as a release, with the version `edge-<short commit>` and images
tagged `main`, pinned by digest, plus `vulnerability-scan.json` a few minutes
later, once the vulnerability gate of the push has finished. Edge waits for
the attestation of the images the push built and, like a release, publishes
only images that `main`'s Build job attested. It moves with
every push and is never the latest release. Production installs only CalVer
releases.

## Fix release

1. Land the fix on `main` first through a pull request.
2. Create the release branch once from its tag:
   `git switch -c release/2026.11.1 v2026.11.1`.
3. Apply the fix with `git cherry-pick -x <commit>` and push the branch.
4. Start CI for the branch with `gh workflow run ci.yml --ref
   release/2026.11.1` and wait until it is green. Note: the release workflow
   promotes only images that `main`'s Build job built and attested. A
   branch run neither pushes `inputs-<hash>` nor signs. An image whose
   inputs the fix changes is therefore refused. Such a fix currently goes
   out as a regular release from `main`.
5. Run `./leonaid release` on the branch. The result is `v2026.11.1.1`. Fix
   releases are not marked as the latest GitHub release.

## Resume a stopped release

If the tag exists but the GitHub release is missing, run `./leonaid release`
again on the tagged commit. It pushes the tag again and starts the workflow
for it; it never creates a second tag. Images promoted by the stopped run
keep their digest and are not tagged again.

## Deploy the release

Copy the lines of `release-images.env` unchanged into the private environment
file and continue with
[Deploy a pilot installation](/en/ops/how-to/deploy-pilot/) using
`release-manifest.json`. An installation that already runs gets the release
with one command, `./leonaid upgrade`: see
[Upgrade an installation](/en/ops/how-to/upgrade-and-rollback/#upgrade-an-installation).
