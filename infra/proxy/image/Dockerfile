FROM --platform=$BUILDPLATFORM docker.io/library/caddy:2.11.9-builder-alpine@sha256:eb9c50343f779a125fd9d5fc3fbafcde2bafb6d61454af0bdad174f3a4eb6ae6 AS build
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
# CVE-2026-124709) and busybox 1.37.0-r31 (CVE-2026-140044); take the fixed
# Alpine packages. Drop once the base image digest ships them.
RUN apk upgrade --no-cache libcrypto3 libssl3 busybox busybox-binsh ssl_client
