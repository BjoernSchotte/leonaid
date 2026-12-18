FROM --platform=$BUILDPLATFORM docker.io/library/caddy:2.11.9-builder-alpine@sha256:9b3b78b3c3217d80a9c3b1ed0bef225f88a08b13b6ab49d2acb9c25236ce2d8b AS build
WORKDIR /src
ENV CGO_ENABLED=0 GOTOOLCHAIN=local GOMAXPROCS=1
COPY go.mod go.sum ./
RUN go mod download && go mod verify
COPY main.go ./
ARG TARGETOS
ARG TARGETARCH
RUN GOOS=$TARGETOS GOARCH=$TARGETARCH go build -mod=readonly -p=1 -trimpath -ldflags='-w -s' -o /out/caddy .
FROM docker.io/library/caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY --from=build /out/caddy /usr/bin/caddy
# Upstream caddy:2.11.9-alpine still ships OpenSSL 3.5.9-r0 (CVE-2026-107494,
# CVE-2026-124709) and busybox 1.37.0-r31 (CVE-2026-140044, CVE-2026-38754,
# CVE-2026-124747); take the fixed Alpine packages. The minimum versions keep
# a cached layer with older packages out of the image: raising one rebuilds
# the layer, and a repository without it fails the build. Drop once the base
# image digest ships them.
RUN apk add --no-cache --upgrade 'libcrypto3>=3.5.10-r0' 'libssl3>=3.5.10-r0' \
      'busybox>=1.37.0-r35' 'busybox-binsh>=1.37.0-r35' 'ssl_client>=1.37.0-r35'
