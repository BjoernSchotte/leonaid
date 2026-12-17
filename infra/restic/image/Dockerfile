# syntax=docker/dockerfile:1.7
# Restic 0.20.0 from its release source, built with Go 1.27.5 and
# golang.org/x/net 0.64.0 (go.mod/go.sum here; CVE-2026-97044, -97047,
# -97048, -97049, -97053). The upstream image is built with Go 1.27.4 and
# no fixed release exists yet. The binary replaces the one in the official
# image, so entrypoint, user and packages stay those of restic/restic.
# Drop this image once upstream ships a release built with Go >= 1.27.5.
FROM docker.io/library/caddy:2.11.9-builder-alpine@sha256:9b3b78b3c3217d80a9c3b1ed0bef225f88a08b13b6ab49d2acb9c25236ce2d8b AS build
ENV CGO_ENABLED=0 GOTOOLCHAIN=local
ADD --checksum=sha256:7def5bbe05e62640f7b030b865b6f304701fd876f7836f5a6a603b56e1f4e30a \
  https://github.com/restic/restic/releases/download/v0.20.0/restic-0.20.0.tar.gz /tmp/restic.tar.gz
RUN tar -xzf /tmp/restic.tar.gz -C /tmp && mv /tmp/restic-0.20.0 /src
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download && go mod verify
RUN go build -mod=readonly -trimpath \
      -ldflags='-s -w -X main.version=0.20.0' -o /out/restic ./cmd/restic \
    && /out/restic version | grep -q 'restic 0.20.0 compiled with go1.27.5'
FROM docker.io/restic/restic:0.20.0@sha256:93999df80d4ac6cb148e82d2ef1fe6a81996f17ff535e772723538211b31555a
COPY --from=build /out/restic /usr/bin/restic
# Security update the upstream image does not have yet: busybox 1.37.0-r35
# (CVE-2026-38753, CVE-2026-38754). The minimum version fails the build if
# the repository lacks it. Drop once the upstream image ships it.
RUN apk add --no-cache --upgrade \
      'busybox>=1.37.0-r35' 'busybox-binsh>=1.37.0-r35' 'ssl_client>=1.37.0-r35'
