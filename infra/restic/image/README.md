# Restic image

`ghcr.io/bjoernschotte/leonaid/restic` is restic 0.20.0, unchanged source,
compiled with a fixed Go toolchain and `golang.org/x/net`, on top of the
official `restic/restic:0.20.0` image. The upstream build carries Go
vulnerabilities published on 2026-12-15 that no restic release fixes yet.

- `Dockerfile` downloads the release tarball by SHA-256 and builds it.
- The runtime stage upgrades busybox to 1.37.0-r35 (CVE-2026-38754), which
  the upstream image does not ship yet.
- `go.mod`/`go.sum` are restic's, after `go get golang.org/x/net@v0.64.0`
  and `go mod tidy`.
- `.github/workflows/restic-image.yml` builds and pushes the image with
  provenance and SBOM when this folder changes; `infra/locks/images.env`
  pins the pushed digest.

Return to `docker.io/restic/restic` once upstream ships a release built with
Go >= 1.27.5 and remove this folder and the workflow.
