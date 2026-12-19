"""Render the pilot Compose stack as Kubernetes manifests (specs/edge-argocd).

The edge environment runs on a Kubernetes cluster under Argo CD; staging and
production keep running on Compose. Both must describe the same services, so
the manifests are not written by hand: this script translates the resolved
Compose configuration (``docker compose config --format json``) into one
manifest file, and ``tools/deploy/render.sh --check`` fails CI whenever the
committed file is stale.

The configuration is resolved with ``deploy/k8s/edge.env``. Its values are
either structural literals (ports, image names, profile switches) or sentinels
``__ENV_<KEY>__``. A sentinel becomes a reference to the key ``KEY`` of the
Secret ``leonaid-env`` (or of the source ``REFERENCES`` names), so no secret
and no instance value ends up in the repository.

Translation rules, each the closest Kubernetes form of the Compose setting:

- a long-running service becomes a Deployment plus a Service of the same name,
  so Compose's service DNS names keep working inside the namespace;
- a one-shot service (``restart: "no"``) becomes an Argo CD Sync hook Job;
- ``depends_on`` becomes Argo CD sync waves: a service starts one wave after
  everything it depends on is healthy (Argo CD waits per wave);
- named volumes become PersistentVolumeClaims. Every pod is scheduled next to
  the others (pod affinity on the node), so ReadWriteOnce volumes can be shared
  the way Compose shares named volumes;
- ``tmpfs`` becomes a memory ``emptyDir``, bind-mounted files a ConfigMap;
- Compose networks become NetworkPolicies: a namespace-wide default deny,
  then per network "pods on this network reach each other", and internet
  egress only for networks that are not ``internal`` (DNS always). A pod
  carries one label per network it joins;
- the healthcheck becomes the readiness probe. Compose does not restart an
  unhealthy container, so there is no liveness probe either;
- ``read_only``, ``cap_drop``/``cap_add``, ``no-new-privileges``, ``user``,
  ``mem_limit``, ``cpus``, ``init`` and ``stop_grace_period`` map onto the
  security context, resources, the shared process namespace (the pause
  process reaps zombies) and the termination grace period.

Usage::

    python3 tools/deploy/k8s_render.py CONFIG_JSON ROOT OUTPUT [--check]
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

JsonObject = dict[str, Any]

PART_OF = "leonaid"
ENV_SECRET = "leonaid-env"
SENTINEL = re.compile(r"__ENV_([A-Z0-9_]+)__")
DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(h|ms|m|s|us|ns)")
OWN_IMAGE_PREFIX = "ghcr.io/bjoernschotte/leonaid/"

# Keys that do not come from the instance Secret. The release values change
# with every deployment (the overlay's release component writes them); the
# integration key is minted by the twenty-provision Job on the first sync;
# the CMS keys live in their own Secret leonaid-cms (homelab repository).
CMS_SECRET = "leonaid-cms"
REFERENCES: dict[str, tuple[str, str, bool]] = {
    "LEONAID_SERVICE_VERSION": ("configMapKeyRef", "leonaid-release", False),
    "LEONAID_RELEASE_COMMIT": ("configMapKeyRef", "leonaid-release", False),
    "TWENTY_INTEGRATION_API_KEY": ("secretKeyRef", "leonaid-twenty-key", True),
    "CMS_POSTGRES_PASSWORD": ("secretKeyRef", CMS_SECRET, False),
    "CMS_S3_SECRET_ACCESS_KEY": ("secretKeyRef", CMS_SECRET, False),
    "CMS_ENCRYPTION_KEY": ("secretKeyRef", CMS_SECRET, False),
}

# Container ports. Compose needs none inside one network; a Kubernetes
# Service does. A service missing here fails the render instead of silently
# getting no Service.
PORTS: dict[str, tuple[int, ...]] = {
    "api": (8000,),
    "campaign-site": (3000,),
    "core-postgres": (5432,),
    "mailpit": (465, 8025),
    "proxy": (80, 443),
    "public": (3000,),
    "pwa": (3000,),
    "rustfs": (9000,),
    "survey-validator": (8080,),
    "twenty-postgres": (5432,),
    "twenty-redis": (6379,),
    "twenty-server": (3000,),
    "twenty-worker": (),
    "web": (3000,),
    "worker": (8010,),
}

# Group that owns a pod's volumes. Docker copies the image's directory owner
# into a fresh named volume; Kubernetes mounts it root-owned, so services that
# never run as root need the image user's group (docker inspect / id).
FS_GROUPS: dict[str, int] = {
    "api": 10001,
    # The image's node user (Dockerfile.campaign-site).
    "campaign-site": 1000,
    "rustfs": 10001,
    "twenty-server": 1000,
    "twenty-worker": 1000,
    "worker": 10001,
}

# Requested storage per volume; everything else gets DEFAULT_VOLUME_SIZE.
VOLUME_SIZES: dict[str, str] = {
    "core-postgres-data": "5Gi",
    "rustfs-data": "5Gi",
    "twenty-postgres-data": "5Gi",
    "twenty-server-data": "2Gi",
}
DEFAULT_VOLUME_SIZE = "1Gi"

# A fresh ext4 volume holds lost+found, and initdb refuses a non-empty data
# directory; Postgres therefore gets a subdirectory of its volume.
SUBPATH_TARGETS = {"/var/lib/postgresql/data": "pgdata"}

PROBE_PERIOD_CAP = 5

REPO_URL = "https://github.com/BjoernSchotte/leonaid.git"
GIT_IMAGE = (
    "docker.io/alpine/git:v2.56.1"
    "@sha256:af4922c521d27bb75cb34e3c88c763134fec1d454a8e1f857a17558f5ea52fb1"
)


@dataclass(frozen=True)
class JobStep:
    """One container of an ExtraJob, run with the environment of a service.

    ``env`` adds variables (a value may be a sentinel); ``keep_volumes``
    mounts the service's named volumes, the way ``docker compose run`` does.
    """

    name: str
    base: str
    command: tuple[str, ...]
    env: tuple[tuple[str, str], ...] = ()
    keep_volumes: bool = False


@dataclass(frozen=True)
class ExtraJob:
    """A Job that runs repository tools with the environment of services.

    The steps run in order as init containers after the checkout of the
    release commit; ``main`` is the last container. Every container gets the
    checkout at /repo, a shared scratch directory at /work and the
    ``secret_keys``.
    """

    name: str
    hook: str
    main: JobStep
    after: tuple[str, ...]
    before: tuple[str, ...] = ()
    steps: tuple[JobStep, ...] = ()
    secret_keys: tuple[tuple[str, str, bool], ...] = ()
    service_account: str | None = None
    # (ConfigMap, mount path): mounted read-only and optional, so the Job runs
    # without it.
    config_maps: tuple[tuple[str, str], ...] = ()
    # Compose networks the pod joins besides those of its steps' services.
    networks: tuple[str, ...] = ()
    # (volume, mount path, ConfigMaps): one read-only directory projected
    # from several optional ConfigMaps (data larger than one ConfigMap).
    projected: tuple[tuple[str, str, tuple[str, ...]], ...] = ()

    @property
    def containers(self) -> tuple[JobStep, ...]:
        return (*self.steps, self.main)


CORE_OPERATOR_ENV = (
    ("CORE_POSTGRES_DB", "leonaid"),
    ("CORE_POSTGRES_USER", "leonaid"),
    ("CORE_POSTGRES_PASSWORD", "__ENV_CORE_POSTGRES_PASSWORD__"),
)

EXTRA_JOBS: tuple[ExtraJob, ...] = (
    # First sync: create the Twenty workspace schema, roles and integration
    # key and store the key; later syncs apply the schema of the release
    # (the twenty-schema phase of ./leonaid upgrade). api and worker read the
    # key at start, so they wait for this Job.
    ExtraJob(
        name="twenty-provision",
        hook="Sync",
        main=JobStep(
            "twenty-provision", "api", ("python", "/repo/tools/deploy/edge_twenty.py")
        ),
        after=("twenty-server",),
        before=("api", "worker"),
        secret_keys=(
            ("TWENTY_BOOTSTRAP_EMAIL", "leonaid-twenty-bootstrap", False),
            ("TWENTY_BOOTSTRAP_PASSWORD", "leonaid-twenty-bootstrap", False),
        ),
        service_account="leonaid-bootstrap",
    ),
    # Every sync, before the CMS starts: the CMS database and media bucket
    # (steps 1 and 2 of ./leonaid pilot-cms-provision) and a release's EmDash
    # migrations under closed CMS traffic (the cms-migrate phase of
    # ./leonaid upgrade). tools/deploy/edge_cms.sh.
    ExtraJob(
        name="cms-provision",
        hook="Sync",
        steps=(
            JobStep(
                "cms-storage",
                "api",
                ("python", "-m", "leonaid.entrypoints.cms_storage"),
                env=(
                    ("CMS_S3_ACCESS_KEY_ID", "leonaid-emdash"),
                    ("CMS_S3_SECRET_ACCESS_KEY", "__ENV_CMS_S3_SECRET_ACCESS_KEY__"),
                ),
            ),
        ),
        main=JobStep(
            "cms-provision",
            "campaign-site",
            ("sh", "/repo/tools/deploy/edge_cms.sh", "sync"),
            env=CORE_OPERATOR_ENV,
            keep_volumes=True,
        ),
        after=("core-postgres", "rustfs"),
        before=("campaign-site",),
    ),
    # After every healthy sync: CRM match keys, the edge System Admin and the
    # optional action seed (tools/deploy/edge_post_sync.py prepare); the CMS
    # editor setup by that admin and the campaign schema (steps 3 and 4 of
    # ./leonaid pilot-cms-provision, tools/deploy/edge_cms.sh and
    # edge_cms_setup.py); then the smoke test through the proxy.
    ExtraJob(
        name="post-sync",
        hook="PostSync",
        steps=(
            JobStep(
                "prepare",
                "api",
                ("python", "/repo/tools/deploy/edge_post_sync.py", "prepare"),
            ),
            JobStep(
                "cms-arm",
                "campaign-site",
                ("sh", "/repo/tools/deploy/edge_cms.sh", "arm"),
                keep_volumes=True,
            ),
            JobStep(
                "cms-setup",
                "api",
                ("python", "/repo/tools/deploy/edge_cms_setup.py"),
                env=(
                    (
                        "LEONAID_STAGING_MAILPIT_UI_AUTH",
                        "__ENV_LEONAID_STAGING_MAILPIT_UI_AUTH__",
                    ),
                ),
            ),
            JobStep(
                "cms-install",
                "campaign-site",
                ("sh", "/repo/tools/deploy/edge_cms.sh", "install"),
                keep_volumes=True,
            ),
            # The optional campaign page seed (tools/deploy/edge_campaign_seed.py).
            JobStep(
                "cms-content",
                "api",
                (
                    "python",
                    "/repo/tools/deploy/edge_campaign_seed.py",
                    "import",
                    "/campaign",
                ),
                env=(
                    ("CMS_POSTGRES_PASSWORD", "__ENV_CMS_POSTGRES_PASSWORD__"),
                    ("CMS_S3_SECRET_ACCESS_KEY", "__ENV_CMS_S3_SECRET_ACCESS_KEY__"),
                ),
            ),
        ),
        main=JobStep(
            "post-sync",
            "api",
            ("python", "/repo/tools/deploy/edge_post_sync.py", "smoke"),
        ),
        after=(),
        secret_keys=(
            ("LEONAID_EDGE_ADMIN_EMAIL", ENV_SECRET, False),
            ("LEONAID_EDGE_ADMIN_NAME", ENV_SECRET, False),
            ("LEONAID_EDGE_NTFY_URL", ENV_SECRET, True),
        ),
        config_maps=(("leonaid-edge-seed", "/seed"),),
        projected=(
            (
                "campaign-seed",
                "/campaign",
                (
                    "leonaid-edge-campaign",
                    *(f"leonaid-edge-campaign-{index}" for index in range(1, 17)),
                ),
            ),
        ),
        # The setup reads the admin's sign-in code from Mailpit.
        networks=("mail-egress",),
    ),
)


class RenderError(Exception):
    """The Compose configuration uses something this renderer cannot map."""


@dataclass
class EnvBuilder:
    """Collects a container's environment and the references it needs."""

    entries: list[JsonObject] = field(default_factory=list)
    helpers: dict[str, JsonObject] = field(default_factory=dict)

    def reference(self, key: str) -> JsonObject:
        kind, name, optional = REFERENCES.get(key, ("secretKeyRef", ENV_SECRET, False))
        selector: JsonObject = {"name": name, "key": key}
        if optional:
            selector["optional"] = True
        return {kind: selector}

    def helper(self, key: str) -> str:
        """Name of a helper variable that carries ``key`` for $(...) expansion."""
        name = f"EDGE_REF_{key}"
        if name not in self.helpers:
            self.helpers[name] = {"name": name, "valueFrom": self.reference(key)}
        return name

    def text(self, value: str) -> str:
        """A Compose string as Kubernetes text: sentinels become $(helpers)."""
        plain = value.replace("$$", "$").replace("$(", "$$(")
        return SENTINEL.sub(lambda match: f"$({self.helper(match.group(1))})", plain)

    def add(self, name: str, value: str | None) -> None:
        if value is None:
            value = ""
        whole = SENTINEL.fullmatch(value)
        if whole:
            self.entries.append(
                {"name": name, "valueFrom": self.reference(whole.group(1))}
            )
        else:
            self.entries.append({"name": name, "value": self.text(value)})

    def render(self) -> list[JsonObject]:
        # Kubernetes expands $(NAME) only from variables defined earlier.
        return [*self.helpers.values(), *self.entries]


def duration_seconds(value: str | int | float | None, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value) / 1e9
    total = 0.0
    position = 0
    scale = {"h": 3600, "m": 60, "s": 1, "ms": 1e-3, "us": 1e-6, "ns": 1e-9}
    for match in DURATION_PART.finditer(value):
        if match.start() != position:
            raise RenderError(f"unknown duration {value!r}")
        total += float(match.group(1)) * scale[match.group(2)]
        position = match.end()
    if position != len(value) or not value:
        raise RenderError(f"unknown duration {value!r}")
    return total


def memory_quantity(value: str | int) -> str:
    size = int(value)
    for unit, factor in (("Gi", 1 << 30), ("Mi", 1 << 20), ("Ki", 1 << 10)):
        if size % factor == 0:
            return f"{size // factor}{unit}"
    return str(size)


def tmpfs_volume(spec: str, index: int) -> tuple[JsonObject, JsonObject]:
    path, _, options = spec.partition(":")
    empty_dir: JsonObject = {"medium": "Memory"}
    for option in options.split(","):
        if option.startswith("size="):
            empty_dir["sizeLimit"] = (
                option[len("size=") :].replace("m", "Mi").replace("g", "Gi")
            )
    name = f"tmpfs-{index}"
    return {"name": name, "emptyDir": empty_dir}, {"name": name, "mountPath": path}


def user_context(user: str | None) -> JsonObject:
    if not user:
        return {}
    uid, _, gid = user.partition(":")
    if not uid.isdigit() or (gid and not gid.isdigit()):
        raise RenderError(f"user {user!r} is not numeric")
    context: JsonObject = {"runAsUser": int(uid)}
    if gid:
        context["runAsGroup"] = int(gid)
    if int(uid) != 0:
        context["runAsNonRoot"] = True
    return context


# Pod Security Standard "baseline" (the edge namespace enforces it) allows only
# these added capabilities.
BASELINE_CAPABILITIES = frozenset(
    {
        "AUDIT_WRITE",
        "CHOWN",
        "DAC_OVERRIDE",
        "FOWNER",
        "FSETID",
        "KILL",
        "MKNOD",
        "NET_BIND_SERVICE",
        "SETFCAP",
        "SETGID",
        "SETPCAP",
        "SETUID",
        "SYS_CHROOT",
    }
)
# Compose asks for the narrowest capability; on the cluster the nearest one
# baseline allows takes its place. DAC_OVERRIDE includes reading and searching
# every directory (core-volume-init's chown -R through 0700 directories).
CAPABILITY_SUBSTITUTES = {"DAC_READ_SEARCH": "DAC_OVERRIDE"}


def baseline_capabilities(name: str, added: list[str]) -> list[str]:
    result: list[str] = []
    for capability in added:
        capability = CAPABILITY_SUBSTITUTES.get(capability, capability)
        if capability not in BASELINE_CAPABILITIES:
            raise RenderError(
                f"{name}: capability {capability} is not allowed by the Pod "
                "Security Standard baseline; add a substitute or drop it"
            )
        if capability not in result:
            result.append(capability)
    return result


def security_context(name: str, service: JsonObject) -> JsonObject:
    context: JsonObject = user_context(service.get("user"))
    if service.get("read_only"):
        context["readOnlyRootFilesystem"] = True
    if "no-new-privileges:true" in (service.get("security_opt") or []):
        context["allowPrivilegeEscalation"] = False
    capabilities: JsonObject = {}
    if service.get("cap_drop"):
        capabilities["drop"] = list(service["cap_drop"])
    if service.get("cap_add"):
        capabilities["add"] = baseline_capabilities(name, list(service["cap_add"]))
    if capabilities:
        context["capabilities"] = capabilities
    return context


def probe_text(value: str) -> str:
    """A healthcheck word as exec probe text: Kubernetes expands no $(VAR)
    there, so a secret sentinel cannot work and Compose's $$ is a plain $."""
    if SENTINEL.search(value):
        raise RenderError(
            f"healthcheck {value!r} uses a secret: exec probes expand no variables"
        )
    return value.replace("$$", "$")


def probe(service: JsonObject) -> JsonObject | None:
    check = service.get("healthcheck")
    if not check or check.get("disable") or not check.get("test"):
        return None
    test = list(check["test"])
    if test[0] == "CMD":
        command = [probe_text(part) for part in test[1:]]
    elif test[0] == "CMD-SHELL":
        command = ["/bin/sh", "-c", probe_text(" ".join(test[1:]))]
    elif test[0] == "NONE":
        return None
    else:
        raise RenderError(f"unknown healthcheck form {test[0]!r}")
    period = duration_seconds(check.get("interval"), 30)
    timeout = duration_seconds(check.get("timeout"), 30)
    return {
        "exec": {"command": command},
        "periodSeconds": max(1, min(PROBE_PERIOD_CAP, round(period))),
        "timeoutSeconds": max(1, round(timeout)),
        "failureThreshold": 3,
    }


def resources(service: JsonObject) -> JsonObject:
    limits: JsonObject = {}
    requests: JsonObject = {"cpu": "20m"}
    if service.get("mem_limit"):
        limit = int(service["mem_limit"])
        limits["memory"] = memory_quantity(limit)
        requests["memory"] = memory_quantity(limit // 2)
    if service.get("cpus"):
        limits["cpu"] = str(service["cpus"])
    return {"limits": limits, "requests": requests}


def image_of(service_name: str, service: JsonObject) -> str:
    image = service.get("image")
    if not isinstance(image, str) or not image:
        raise RenderError(f"{service_name} has no image")
    if image.startswith(OWN_IMAGE_PREFIX) and (
        "@" in image or ":" in image[len(OWN_IMAGE_PREFIX) :]
    ):
        raise RenderError(
            f"{service_name}: own images stay untagged; the overlay pins them"
        )
    return image


def labels(name: str) -> JsonObject:
    return {"app.kubernetes.io/name": name, "app.kubernetes.io/part-of": PART_OF}


def network_label(network: str) -> str:
    return f"leonaid.org/net-{network}"


def pod_labels(name: str, service: JsonObject) -> JsonObject:
    result = labels(name)
    for network in sorted((service.get("networks") or {}).keys()):
        result[network_label(network)] = "true"
    return result


def metadata(
    name: str, wave: int | None = None, extra: JsonObject | None = None
) -> JsonObject:
    result: JsonObject = {"name": name, "labels": labels(name)}
    annotations: JsonObject = dict(extra or {})
    if wave is not None:
        annotations["argocd.argoproj.io/sync-wave"] = str(wave)
    if annotations:
        result["annotations"] = annotations
    return result


def affinity() -> JsonObject:
    # One node for the whole stack, like the VM: ReadWriteOnce volumes are
    # per node, so Compose's shared named volumes keep working. The first
    # pod may land anywhere (it matches its own selector).
    return {
        "podAffinity": {
            "requiredDuringSchedulingIgnoredDuringExecution": [
                {
                    "labelSelector": {
                        "matchLabels": {"app.kubernetes.io/part-of": PART_OF}
                    },
                    "topologyKey": "kubernetes.io/hostname",
                }
            ]
        }
    }


@dataclass
class Rendered:
    objects: list[JsonObject] = field(default_factory=list)
    volumes: set[str] = field(default_factory=set)
    config_maps: dict[str, JsonObject] = field(default_factory=dict)


class Renderer:
    def __init__(self, config: JsonObject, root: Path) -> None:
        self.config = config
        self.root = root
        self.services: dict[str, JsonObject] = config.get("services") or {}
        self.out = Rendered()
        self.extra_dependencies: dict[str, set[str]] = {}
        for job in EXTRA_JOBS:
            for dependent in job.before:
                self.extra_dependencies.setdefault(dependent, set()).add(job.name)

    # -- ordering ---------------------------------------------------------

    def dependencies(self, name: str) -> set[str]:
        if name in self.services:
            declared = set((self.services[name].get("depends_on") or {}).keys())
            declared &= set(self.services)
        else:
            job = next(job for job in EXTRA_JOBS if job.name == name)
            declared = set(job.after)
        return declared | self.extra_dependencies.get(name, set())

    def waves(self) -> dict[str, int]:
        names = [
            *self.services,
            *(job.name for job in EXTRA_JOBS if job.hook == "Sync"),
        ]
        result: dict[str, int] = {}
        visiting: set[str] = set()

        def wave(name: str) -> int:
            if name in result:
                return result[name]
            if name in visiting:
                raise RenderError(f"dependency cycle at {name}")
            visiting.add(name)
            dependencies = self.dependencies(name)
            value = 1 + max(
                (wave(dependency) for dependency in dependencies), default=-1
            )
            visiting.discard(name)
            result[name] = value
            return value

        for name in names:
            wave(name)
        return result

    # -- pieces -----------------------------------------------------------

    def one_shot(self, service: JsonObject) -> bool:
        return service.get("restart") == "no"

    def mounts(
        self, name: str, service: JsonObject
    ) -> tuple[list[JsonObject], list[JsonObject]]:
        volumes: list[JsonObject] = []
        mounts: list[JsonObject] = []
        seen: set[str] = set()
        for index, volume in enumerate(service.get("volumes") or []):
            kind = volume.get("type")
            target = volume["target"]
            read_only = bool(volume.get("read_only"))
            if kind == "volume":
                claim = volume["source"]
                self.out.volumes.add(claim)
                if claim not in seen:
                    volumes.append(
                        {"name": claim, "persistentVolumeClaim": {"claimName": claim}}
                    )
                    seen.add(claim)
                mount: JsonObject = {"name": claim, "mountPath": target}
                if target in SUBPATH_TARGETS:
                    mount["subPath"] = SUBPATH_TARGETS[target]
            elif kind == "bind":
                source = Path(volume["source"])
                try:
                    relative = source.relative_to(self.root)
                except ValueError as error:
                    raise RenderError(
                        f"{name}: bind mount outside the repository: {source}"
                    ) from error
                if not source.is_file():
                    raise RenderError(
                        f"{name}: only file bind mounts are supported: {relative}"
                    )
                config_name = f"{name}-file-{index}"
                self.out.config_maps[config_name] = {
                    "apiVersion": "v1",
                    "kind": "ConfigMap",
                    "metadata": metadata(
                        config_name, -1, {"leonaid.org/source": str(relative)}
                    ),
                    "data": {source.name: source.read_text(encoding="utf-8")},
                }
                volumes.append(
                    {"name": config_name, "configMap": {"name": config_name}}
                )
                mount = {
                    "name": config_name,
                    "mountPath": target,
                    "subPath": source.name,
                }
                read_only = True
            else:
                raise RenderError(f"{name}: unsupported volume type {kind!r}")
            if read_only:
                mount["readOnly"] = True
            mounts.append(mount)
        for index, spec in enumerate(service.get("tmpfs") or []):
            volume, mount = tmpfs_volume(spec, index)
            volumes.append(volume)
            mounts.append(mount)
        return volumes, mounts

    def container(self, name: str, service: JsonObject, env: EnvBuilder) -> JsonObject:
        for key, value in (service.get("environment") or {}).items():
            env.add(key, value)
        container: JsonObject = {"name": name, "image": image_of(name, service)}
        if service.get("entrypoint"):
            container["command"] = [env.text(part) for part in service["entrypoint"]]
        if service.get("command"):
            container["args"] = [env.text(part) for part in service["command"]]
        if service.get("working_dir"):
            container["workingDir"] = service["working_dir"]
        check = probe(service)
        if check:
            container["readinessProbe"] = check
        context = security_context(name, service)
        if context:
            container["securityContext"] = context
        container["resources"] = resources(service)
        return container

    def pod_spec(self, name: str, service: JsonObject, restart: str) -> JsonObject:
        env = EnvBuilder()
        container = self.container(name, service, env)
        volumes, mounts = self.mounts(name, service)
        container["env"] = env.render()
        if mounts:
            container["volumeMounts"] = mounts
        ports = PORTS.get(name)
        if ports:
            container["ports"] = [{"containerPort": port} for port in ports]
        spec: JsonObject = {
            "affinity": affinity(),
            "automountServiceAccountToken": False,
            # Compose has no service links; Kubernetes would inject
            # <SERVICE>_PORT variables that collide with real settings.
            "enableServiceLinks": False,
            "restartPolicy": restart,
            "containers": [container],
        }
        if volumes:
            spec["volumes"] = volumes
        if service.get("init"):
            spec["shareProcessNamespace"] = True
        grace = service.get("stop_grace_period")
        if grace:
            spec["terminationGracePeriodSeconds"] = int(duration_seconds(grace, 10))
        if name in FS_GROUPS:
            spec["securityContext"] = {
                "fsGroup": FS_GROUPS[name],
                "fsGroupChangePolicy": "OnRootMismatch",
            }
        return spec

    def deployment(self, name: str, service: JsonObject, wave: int) -> None:
        spec = self.pod_spec(name, service, "Always")
        template_metadata: JsonObject = {"labels": pod_labels(name, service)}
        configs = [
            self.out.config_maps[volume["configMap"]["name"]]["data"]
            for volume in spec.get("volumes", [])
            if "configMap" in volume
        ]
        if configs:
            # A subPath mount never sees ConfigMap updates; a changed file
            # changes this annotation and with it the pod.
            digest = hashlib.sha256(
                json.dumps(configs, sort_keys=True).encode()
            ).hexdigest()
            template_metadata["annotations"] = {"leonaid.org/config-sha256": digest}
        stateful = any(
            volume.get("persistentVolumeClaim") for volume in spec.get("volumes", [])
        )
        self.out.objects.append(
            {
                "apiVersion": "apps/v1",
                "kind": "Deployment",
                "metadata": metadata(name, wave),
                "spec": {
                    "replicas": 1,
                    # Two pods on one data directory corrupt it; Compose
                    # also stops the old container first.
                    "strategy": {"type": "Recreate" if stateful else "RollingUpdate"},
                    "selector": {"matchLabels": {"app.kubernetes.io/name": name}},
                    "template": {"metadata": template_metadata, "spec": spec},
                },
            }
        )
        ports = PORTS.get(name)
        if ports is None:
            raise RenderError(f"{name} has no entry in PORTS")
        if ports:
            self.out.objects.append(
                {
                    "apiVersion": "v1",
                    "kind": "Service",
                    "metadata": metadata(name, -1),
                    "spec": {
                        "selector": {"app.kubernetes.io/name": name},
                        "ports": [
                            {"name": f"p{port}", "port": port, "targetPort": port}
                            for port in ports
                        ],
                    },
                }
            )

    def job(
        self, name: str, service: JsonObject, spec: JsonObject, wave: int, hook: str
    ) -> JsonObject:
        return {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": metadata(
                name,
                wave,
                {
                    "argocd.argoproj.io/hook": hook,
                    "argocd.argoproj.io/hook-delete-policy": "BeforeHookCreation",
                },
            ),
            "spec": {
                "backoffLimit": 2,
                "activeDeadlineSeconds": 900,
                "template": {
                    "metadata": {"labels": pod_labels(name, service)},
                    "spec": spec,
                },
            },
        }

    def one_shot_job(self, name: str, service: JsonObject, wave: int) -> None:
        spec = self.pod_spec(name, service, "Never")
        self.out.objects.append(self.job(name, service, spec, wave, "Sync"))

    def job_container(
        self, job: ExtraJob, step: JobStep
    ) -> tuple[JsonObject, list[JsonObject]]:
        """One container of an ExtraJob and the volumes it needs."""
        base = self.services[step.base]
        dropped = {"volumes", "healthcheck", "command", "entrypoint", "depends_on"}
        service = {key: value for key, value in base.items() if key not in dropped}
        if step.keep_volumes:
            service["volumes"] = [
                volume
                for volume in base.get("volumes") or []
                if volume.get("type") == "volume"
            ]
        service["command"] = list(step.command)
        env = EnvBuilder()
        container = self.container(step.name, service, env)
        for key, value in step.env:
            env.add(key, value)
        env.add("HOME", "/tmp")
        env.add("PYTHONPATH", "/repo:/workspace/src")
        container["env"] = env.render()
        for key, secret, optional in job.secret_keys:
            selector: JsonObject = {"name": secret, "key": key}
            if optional:
                selector["optional"] = True
            container["env"].append(
                {"name": key, "valueFrom": {"secretKeyRef": selector}}
            )
        volumes, mounts = self.mounts(step.name, service)
        # Scratch volumes are per container; claims are shared by name.
        for volume in volumes:
            if "emptyDir" in volume:
                old = volume["name"]
                volume["name"] = f"{step.name}-{old}"
                for mount in mounts:
                    if mount["name"] == old:
                        mount["name"] = volume["name"]
        mounts += [
            {"name": "repo", "mountPath": "/repo", "readOnly": True},
            {"name": "work", "mountPath": "/work"},
        ]
        for config_map, mount_path in job.config_maps:
            mounts.append(
                {"name": config_map, "mountPath": mount_path, "readOnly": True}
            )
        for volume_name, mount_path, _ in job.projected:
            mounts.append(
                {"name": volume_name, "mountPath": mount_path, "readOnly": True}
            )
        container["volumeMounts"] = mounts
        container["workingDir"] = "/repo"
        return container, volumes

    def extra_job(self, job: ExtraJob, wave: int) -> None:
        containers: list[JsonObject] = []
        volumes: list[JsonObject] = [
            {"name": "repo", "emptyDir": {}},
            {"name": "work", "emptyDir": {}},
            {"name": "checkout-tmp", "emptyDir": {"medium": "Memory"}},
        ]
        for step in job.containers:
            container, needed = self.job_container(job, step)
            containers.append(container)
            for volume in needed:
                if volume["name"] not in {known["name"] for known in volumes}:
                    volumes.append(volume)
        for config_map, _ in job.config_maps:
            volumes.append(
                {
                    "name": config_map,
                    "configMap": {"name": config_map, "optional": True},
                }
            )
        for volume_name, _, config_maps in job.projected:
            volumes.append(
                {
                    "name": volume_name,
                    "projected": {
                        "sources": [
                            {"configMap": {"name": name, "optional": True}}
                            for name in config_maps
                        ]
                    },
                }
            )
        # The tools are not part of the images; the Job checks out exactly
        # the release commit of the images it runs with.
        checkout: JsonObject = {
            "name": "checkout",
            "image": GIT_IMAGE,
            "command": [
                "/bin/sh",
                "-ec",
                'git init -q /repo && cd /repo && git remote add origin "$REPO" && '
                'git fetch -q --depth 1 origin "$COMMIT" && git checkout -q FETCH_HEAD',
            ],
            "env": [
                {"name": "REPO", "value": REPO_URL},
                {
                    "name": "COMMIT",
                    "valueFrom": {
                        "configMapKeyRef": {
                            "name": "leonaid-release",
                            "key": "LEONAID_RELEASE_COMMIT",
                        }
                    },
                },
                {"name": "HOME", "value": "/tmp"},
                # The emptyDir belongs to root; git refuses a repository
                # another user owns unless it is marked safe.
                {"name": "GIT_CONFIG_COUNT", "value": "1"},
                {"name": "GIT_CONFIG_KEY_0", "value": "safe.directory"},
                {"name": "GIT_CONFIG_VALUE_0", "value": "/repo"},
            ],
            "securityContext": {
                "runAsUser": 10001,
                "runAsGroup": 10001,
                "runAsNonRoot": True,
                "allowPrivilegeEscalation": False,
                "readOnlyRootFilesystem": True,
                "capabilities": {"drop": ["ALL"]},
            },
            "resources": {
                "limits": {"memory": "128Mi", "cpu": "1"},
                "requests": {"memory": "32Mi", "cpu": "20m"},
            },
            "volumeMounts": [
                {"name": "repo", "mountPath": "/repo"},
                {"name": "checkout-tmp", "mountPath": "/tmp"},
            ],
        }
        claim_owner = next(
            (step.base for step in job.containers if step.keep_volumes),
            job.main.base,
        )
        spec: JsonObject = {
            "affinity": affinity(),
            "automountServiceAccountToken": False,
            "enableServiceLinks": False,
            "restartPolicy": "Never",
            "initContainers": [checkout, *containers[:-1]],
            "containers": containers[-1:],
            "volumes": volumes,
            # Claims keep the group of the service that owns them (FS_GROUPS),
            # or kubelet would flip it on every mount; scratch emptyDirs are
            # world-writable anyway.
            "securityContext": {
                "fsGroup": FS_GROUPS.get(claim_owner, 10001),
                "fsGroupChangePolicy": "OnRootMismatch",
            },
        }
        if job.service_account:
            spec["serviceAccountName"] = job.service_account
            spec["automountServiceAccountToken"] = True
        networks: set[str] = set(job.networks)
        for step in job.containers:
            networks |= set((self.services[step.base].get("networks") or {}).keys())
        pod = {"networks": {network: None for network in sorted(networks)}}
        self.out.objects.append(self.job(job.name, pod, spec, wave, job.hook))

    def claims(self, waves: dict[str, int]) -> list[JsonObject]:
        # A claim joins the wave of its first consumer: with a
        # WaitForFirstConsumer storage class it stays Pending (Argo CD:
        # Progressing) until a pod uses it, so an earlier wave would never
        # become healthy.
        first_use: dict[str, int] = {}
        for name, service in self.services.items():
            for volume in service.get("volumes") or []:
                if volume.get("type") == "volume":
                    claim = volume["source"]
                    first_use[claim] = min(
                        first_use.get(claim, waves[name]), waves[name]
                    )
        for job in EXTRA_JOBS:
            if job.name not in waves:
                continue
            for step in job.containers:
                if not step.keep_volumes:
                    continue
                for volume in self.services[step.base].get("volumes") or []:
                    if volume.get("type") == "volume":
                        claim = volume["source"]
                        first_use[claim] = min(
                            first_use.get(claim, waves[job.name]), waves[job.name]
                        )
        declared = set((self.config.get("volumes") or {}).keys())
        unknown = self.out.volumes - declared
        if unknown:
            raise RenderError(f"undeclared volumes: {sorted(unknown)}")
        return [
            {
                "apiVersion": "v1",
                "kind": "PersistentVolumeClaim",
                "metadata": metadata(claim, first_use[claim]),
                "spec": {
                    "accessModes": ["ReadWriteOnce"],
                    "resources": {
                        "requests": {
                            "storage": VOLUME_SIZES.get(claim, DEFAULT_VOLUME_SIZE)
                        }
                    },
                },
            }
            for claim in sorted(self.out.volumes)
        ]

    def network_policies(self) -> list[JsonObject]:
        networks: JsonObject = self.config.get("networks") or {}
        used = {
            network
            for service in self.services.values()
            for network in (service.get("networks") or {})
        }
        unknown = used - set(networks)
        if unknown:
            raise RenderError(f"undeclared networks: {sorted(unknown)}")
        dns = {
            "to": [
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
                    },
                    "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                }
            ],
            "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
        }
        result: list[JsonObject] = [
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": metadata("default-deny", -1),
                "spec": {
                    "podSelector": {},
                    "policyTypes": ["Ingress", "Egress"],
                    "egress": [dns],
                },
            }
        ]
        for network in sorted(used):
            peers = [{"podSelector": {"matchLabels": {network_label(network): "true"}}}]
            egress: list[JsonObject] = [{"to": peers}]
            if not networks[network].get("internal"):
                egress.append({"to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]})
            result.append(
                {
                    "apiVersion": "networking.k8s.io/v1",
                    "kind": "NetworkPolicy",
                    "metadata": metadata(f"net-{network}", -1),
                    "spec": {
                        "podSelector": {
                            "matchLabels": {network_label(network): "true"}
                        },
                        "policyTypes": ["Ingress", "Egress"],
                        "ingress": [{"from": peers}],
                        "egress": egress,
                    },
                }
            )
        return result

    def render(self) -> list[JsonObject]:
        waves = self.waves()
        for name in sorted(self.services):
            service = self.services[name]
            if self.one_shot(service):
                self.one_shot_job(name, service, waves[name])
            else:
                self.deployment(name, service, waves[name])
        last = max(waves.values(), default=0)
        for job in EXTRA_JOBS:
            self.extra_job(job, waves.get(job.name, last + 1))
        return [
            *self.network_policies(),
            *self.claims(waves),
            *self.out.config_maps.values(),
            *self.out.objects,
        ]


def document(objects: list[JsonObject]) -> str:
    header = (
        "# GENERATED by tools/deploy/k8s_render.py from infra/compose/compose.yml,\n"
        "# infra/pilot/compose.yml and deploy/k8s/edge.env. Do not edit; run\n"
        "# `sh tools/deploy/render.sh` (CI runs it with --check).\n"
    )
    body = "---\n".join(
        json.dumps(item, indent=2, sort_keys=True) + "\n" for item in objects
    )
    return header + body


def referenced_keys(objects: list[JsonObject]) -> list[str]:
    keys: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            selector = node.get("secretKeyRef")
            if isinstance(selector, dict) and selector.get("name") == ENV_SECRET:
                keys.add(selector["key"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(objects)
    return sorted(keys)


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4) or (len(argv) == 4 and argv[3] != "--check"):
        print(__doc__.strip().splitlines()[-1].strip(), file=sys.stderr)
        return 64
    config = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    root = Path(argv[1]).resolve()
    output = Path(argv[2])
    objects = Renderer(config, root).render()
    rendered = document(objects)
    keys = "".join(f"{key}\n" for key in referenced_keys(objects))
    keys_path = output.with_name("env-keys.txt")
    if len(argv) == 4:
        stale = [
            str(path)
            for path, text in ((output, rendered), (keys_path, keys))
            if not path.is_file() or path.read_text(encoding="utf-8") != text
        ]
        if stale:
            print(
                "k8s-render: STALE: "
                + ", ".join(stale)
                + "; run `sh tools/deploy/render.sh`",
                file=sys.stderr,
            )
            return 1
        print(f"k8s-render: OK: {output} matches the Compose stack")
        return 0
    output.write_text(rendered, encoding="utf-8")
    keys_path.write_text(keys, encoding="utf-8")
    print(f"k8s-render: wrote {output} ({len(objects)} objects) and {keys_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
