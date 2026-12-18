// The LeonAid images, the single list of them. The CI Build job
// (.github/actions/build-cache, tools/release/build_images.py) pushes each
// image once per input key as <registry>/<name>:inputs-<hash> (the hash of
// exactly the committed files its build reads, this file included:
// tools/release/image_inputs.py); the test jobs use exactly these images, and
// .github/workflows/release.yml promotes them by digest to
// <registry>/<name>:<version>. Installations pin <name>@sha256:<digest>.
// Nothing here may vary per commit except REVISION (an OCI label, set only
// when an image is actually built; a reused image keeps the label of the
// commit that built it).
variable "REGISTRY" { default = "ghcr.io/bjoernschotte/leonaid" }
variable "TAG" { default = "dev" }
variable "REVISION" { default = "" }
variable "SOURCE" { default = "https://github.com/BjoernSchotte/leonaid" }
// Only builds on main export the layer cache; every other build reads it.
variable "CACHE_WRITE" { default = "false" }

group "default" { targets = ["image"] }

target "image" {
  // Campaign pages and the EmDash editor (campaign-site) run only with the
  // CMS enabled (specs/multi-domain stage 0); the release always ships them.
  matrix = {
    name = ["core", "web", "pwa", "public", "proxy", "survey-validator", "campaign-site"]
  }
  name = name
  context = name == "proxy" ? "infra/proxy/image" : "."
  dockerfile = name == "proxy" ? "Dockerfile" : "infra/compose/Dockerfile.${name}"
  platforms = ["linux/amd64"]
  tags = ["${REGISTRY}/${name}:${TAG}"]
  labels = {
    "org.opencontainers.image.source" = SOURCE
    "org.opencontainers.image.revision" = REVISION
    "org.opencontainers.image.vendor" = "LeonAid"
  }
  attest = ["type=provenance,mode=max", "type=sbom"]
  cache-from = ["type=registry,ref=${REGISTRY}/${name}:buildcache"]
  cache-to = CACHE_WRITE == "true" ? ["type=registry,ref=${REGISTRY}/${name}:buildcache,mode=max"] : []
}
