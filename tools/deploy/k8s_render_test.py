"""Tests of the Compose-to-Kubernetes renderer and the edge release component.

Standard library only: python3 tools/deploy/k8s_render_test.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.deploy import edge_release, k8s_render  # noqa: E402

DIGEST = "sha256:" + "a" * 64
STACK_FILE = Path(__file__).resolve().parents[2] / "deploy/k8s/base/stack.yaml"


def committed_stack() -> list[dict[str, Any]]:
    """The generated stack.yaml: JSON documents after a comment header."""
    text = STACK_FILE.read_text(encoding="utf-8")
    body = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    return [json.loads(part) for part in body.split("\n---\n") if part.strip()]


STACK = committed_stack()


def service(**fields: Any) -> dict[str, Any]:
    return {
        "image": "docker.io/library/postgres:16@" + DIGEST,
        "restart": "unless-stopped",
        **fields,
    }


def render(
    services: dict[str, Any], root: Path | None = None, **config: Any
) -> list[dict[str, Any]]:
    document = {"services": services, "volumes": {}, "networks": {}, **config}
    return k8s_render.Renderer(document, root or Path("/nonexistent")).render()


def find(objects: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any]:
    for item in objects:
        if item["kind"] == kind and item["metadata"]["name"] == name:
            return item
    raise AssertionError(f"{kind}/{name} missing")


def container(objects: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any]:
    result: dict[str, Any] = find(objects, kind, name)["spec"]["template"]["spec"][
        "containers"
    ][0]
    return result


class RendererTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ports = dict(k8s_render.PORTS)
        self.jobs = k8s_render.EXTRA_JOBS
        k8s_render.EXTRA_JOBS = ()
        k8s_render.PORTS.clear()
        k8s_render.PORTS.update({"db": (5432,), "app": (8000,), "web": (3000,)})

    def tearDown(self) -> None:
        k8s_render.PORTS.clear()
        k8s_render.PORTS.update(self.ports)
        k8s_render.EXTRA_JOBS = self.jobs

    def test_sentinels_become_secret_references(self) -> None:
        objects = render(
            {
                "app": service(
                    environment={
                        "WHOLE": "__ENV_SECRET_ONE__",
                        "PART": "postgresql://u:__ENV_DB_PASSWORD__@db:5432/x",
                        "LITERAL": "a $$(b) c",
                        "VERSION": "__ENV_LEONAID_SERVICE_VERSION__",
                    }
                )
            }
        )
        env = {
            entry["name"]: entry
            for entry in container(objects, "Deployment", "app")["env"]
        }
        self.assertEqual(
            env["WHOLE"]["valueFrom"],
            {"secretKeyRef": {"name": "leonaid-env", "key": "SECRET_ONE"}},
        )
        self.assertEqual(
            env["PART"]["value"], "postgresql://u:$(EDGE_REF_DB_PASSWORD)@db:5432/x"
        )
        self.assertEqual(
            env["EDGE_REF_DB_PASSWORD"]["valueFrom"]["secretKeyRef"]["key"],
            "DB_PASSWORD",
        )
        # A literal $( must not be expanded by Kubernetes.
        self.assertEqual(env["LITERAL"]["value"], "a $$(b) c")
        self.assertEqual(
            env["VERSION"]["valueFrom"],
            {
                "configMapKeyRef": {
                    "name": "leonaid-release",
                    "key": "LEONAID_SERVICE_VERSION",
                }
            },
        )
        names = [
            entry["name"] for entry in container(objects, "Deployment", "app")["env"]
        ]
        self.assertLess(names.index("EDGE_REF_DB_PASSWORD"), names.index("PART"))
        self.assertEqual(
            k8s_render.referenced_keys(objects), ["DB_PASSWORD", "SECRET_ONE"]
        )

    def test_dependencies_become_waves_and_one_shots_become_hook_jobs(self) -> None:
        objects = render(
            {
                "init": service(restart="no"),
                "db": service(),
                "app": service(
                    depends_on={
                        "db": {"condition": "service_healthy"},
                        "init": {"condition": "service_completed_successfully"},
                    }
                ),
                "web": service(depends_on={"app": {"condition": "service_healthy"}}),
            }
        )

        def wave(kind: str, name: str) -> str:
            return str(
                find(objects, kind, name)["metadata"]["annotations"][
                    "argocd.argoproj.io/sync-wave"
                ]
            )

        self.assertEqual((wave("Job", "init"), wave("Deployment", "db")), ("0", "0"))
        self.assertEqual(wave("Deployment", "app"), "1")
        self.assertEqual(wave("Deployment", "web"), "2")
        hook = find(objects, "Job", "init")["metadata"]["annotations"]
        self.assertEqual(hook["argocd.argoproj.io/hook"], "Sync")
        self.assertEqual(
            hook["argocd.argoproj.io/hook-delete-policy"], "BeforeHookCreation"
        )

    def test_runtime_settings_map_to_pod_settings(self) -> None:
        objects = render(
            {
                "db": service(
                    user="10001:10001",
                    read_only=True,
                    cap_drop=["ALL"],
                    security_opt=["no-new-privileges:true"],
                    mem_limit="402653184",
                    cpus=1.5,
                    init=True,
                    stop_grace_period="4m10s",
                    tmpfs=["/tmp:rw,nosuid,nodev,size=128m"],
                    volumes=[
                        {
                            "type": "volume",
                            "source": "pg",
                            "target": "/var/lib/postgresql/data",
                        }
                    ],
                    healthcheck={
                        "test": ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER}"],
                        "interval": "10s",
                        "timeout": "4s",
                    },
                )
            },
            volumes={"pg": {}},
        )
        deployment = find(objects, "Deployment", "db")
        pod = deployment["spec"]["template"]["spec"]
        main = pod["containers"][0]
        self.assertEqual(deployment["spec"]["strategy"], {"type": "Recreate"})
        self.assertTrue(pod["shareProcessNamespace"])
        self.assertEqual(pod["terminationGracePeriodSeconds"], 250)
        self.assertEqual(
            main["securityContext"],
            {
                "runAsUser": 10001,
                "runAsGroup": 10001,
                "runAsNonRoot": True,
                "readOnlyRootFilesystem": True,
                "allowPrivilegeEscalation": False,
                "capabilities": {"drop": ["ALL"]},
            },
        )
        self.assertEqual(main["resources"]["limits"], {"memory": "384Mi", "cpu": "1.5"})
        self.assertEqual(
            main["readinessProbe"]["exec"]["command"],
            ["/bin/sh", "-c", "pg_isready -U ${POSTGRES_USER}"],
        )
        self.assertEqual(main["readinessProbe"]["periodSeconds"], 5)
        mounts = {mount["mountPath"]: mount for mount in main["volumeMounts"]}
        self.assertEqual(mounts["/var/lib/postgresql/data"]["subPath"], "pgdata")
        volumes = {volume["name"]: volume for volume in pod["volumes"]}
        self.assertEqual(
            volumes["tmpfs-0"]["emptyDir"], {"medium": "Memory", "sizeLimit": "128Mi"}
        )
        # Compose never restarts an unhealthy container.
        self.assertNotIn("livenessProbe", main)
        claim = find(objects, "PersistentVolumeClaim", "pg")
        self.assertEqual(
            claim["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"], "0"
        )

    def test_networks_become_policies(self) -> None:
        objects = render(
            {
                "db": service(networks={"data": {}}),
                "app": service(networks={"data": {}, "edge": {}}),
            },
            networks={"data": {"internal": True}, "edge": {}},
        )
        deny = find(objects, "NetworkPolicy", "default-deny")
        self.assertEqual(deny["spec"]["podSelector"], {})
        data = find(objects, "NetworkPolicy", "net-data")["spec"]
        self.assertEqual(len(data["egress"]), 1)
        edge = find(objects, "NetworkPolicy", "net-edge")["spec"]
        self.assertEqual(
            edge["egress"][1], {"to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]}
        )
        labels = find(objects, "Deployment", "app")["spec"]["template"]["metadata"][
            "labels"
        ]
        self.assertEqual(labels["leonaid.org/net-data"], "true")
        self.assertEqual(labels["leonaid.org/net-edge"], "true")

    def test_bind_mounted_file_becomes_config_map_with_pod_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Caddyfile").write_text(":80 {}\n", encoding="utf-8")
            objects = render(
                {
                    "web": service(
                        volumes=[
                            {
                                "type": "bind",
                                "source": str(root / "Caddyfile"),
                                "target": "/etc/caddy/Caddyfile",
                            }
                        ]
                    )
                },
                root=root,
            )
        config = find(objects, "ConfigMap", "web-file-0")
        self.assertEqual(config["data"], {"Caddyfile": ":80 {}\n"})
        template = find(objects, "Deployment", "web")["spec"]["template"]
        self.assertIn("leonaid.org/config-sha256", template["metadata"]["annotations"])

    def test_refuses_what_it_cannot_map(self) -> None:
        with self.assertRaisesRegex(k8s_render.RenderError, "no entry in PORTS"):
            render({"unknown": service()})
        with self.assertRaisesRegex(k8s_render.RenderError, "outside the repository"):
            render(
                {
                    "web": service(
                        volumes=[
                            {"type": "bind", "source": "/etc/passwd", "target": "/x"}
                        ]
                    )
                }
            )
        with self.assertRaisesRegex(k8s_render.RenderError, "own images stay untagged"):
            render({"web": service(image="ghcr.io/bjoernschotte/leonaid/web:main")})
        with self.assertRaisesRegex(k8s_render.RenderError, "dependency cycle"):
            render(
                {
                    "app": service(depends_on={"web": {}}),
                    "web": service(depends_on={"app": {}}),
                }
            )
        with self.assertRaisesRegex(k8s_render.RenderError, "unknown duration"):
            k8s_render.duration_seconds("5 minutes", 0)
        with self.assertRaisesRegex(k8s_render.RenderError, "exec probes expand"):
            k8s_render.probe(
                {"healthcheck": {"test": ["CMD-SHELL", "check __ENV_TOKEN__"]}}
            )

    def test_probes_keep_shell_text_literal(self) -> None:
        check = k8s_render.probe(
            {"healthcheck": {"test": ["CMD-SHELL", "test $$(cat /x) = ok"]}}
        )
        assert check is not None
        self.assertEqual(
            check["exec"]["command"], ["/bin/sh", "-c", "test $(cat /x) = ok"]
        )

    def test_capabilities_stay_within_pod_security_baseline(self) -> None:
        context = k8s_render.security_context(
            "init", {"cap_drop": ["ALL"], "cap_add": ["CHOWN", "DAC_READ_SEARCH"]}
        )
        self.assertEqual(
            context["capabilities"],
            {"drop": ["ALL"], "add": ["CHOWN", "DAC_OVERRIDE"]},
        )
        with self.assertRaisesRegex(
            k8s_render.RenderError, "init: capability SYS_ADMIN"
        ):
            k8s_render.security_context("init", {"cap_add": ["SYS_ADMIN"]})
        # The committed stack holds nothing the edge namespace would refuse.
        for document in STACK:
            pod = document.get("spec", {}).get("template", {}).get("spec", {})
            for container in pod.get("initContainers", []) + pod.get("containers", []):
                added = (
                    container.get("securityContext", {})
                    .get("capabilities", {})
                    .get("add", [])
                )
                self.assertLessEqual(set(added), k8s_render.BASELINE_CAPABILITIES)


class SeedMountTest(unittest.TestCase):
    def test_post_sync_mounts_the_optional_seed(self) -> None:
        jobs = [d for d in committed_stack() if d.get("kind") == "Job"]
        post_sync = next(j for j in jobs if j["metadata"]["name"].endswith("post-sync"))
        spec = post_sync["spec"]["template"]["spec"]
        volume = next(v for v in spec["volumes"] if v["name"] == "leonaid-edge-seed")
        self.assertEqual(
            volume["configMap"], {"name": "leonaid-edge-seed", "optional": True}
        )
        mounts = spec["containers"][0]["volumeMounts"]
        self.assertIn(
            {"name": "leonaid-edge-seed", "mountPath": "/seed", "readOnly": True},
            mounts,
        )


class CmsJobsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = committed_stack()

    def get(self, kind: str, name: str) -> dict[str, Any]:
        return next(
            item
            for item in self.stack
            if item["kind"] == kind and item["metadata"]["name"] == name
        )

    def wave(self, kind: str, name: str) -> int:
        annotations = self.get(kind, name)["metadata"]["annotations"]
        return int(annotations["argocd.argoproj.io/sync-wave"])

    def test_cms_is_provisioned_before_it_starts(self) -> None:
        provision = self.wave("Job", "cms-provision")
        self.assertGreater(provision, self.wave("Deployment", "core-postgres"))
        self.assertGreater(provision, self.wave("Deployment", "rustfs"))
        self.assertGreater(self.wave("Deployment", "campaign-site"), provision)
        # The Job mounts the bootstrap state: its claim must exist by then.
        self.assertEqual(
            self.wave("PersistentVolumeClaim", "cms-bootstrap-state"), provision
        )
        spec = self.get("Job", "cms-provision")["spec"]["template"]["spec"]
        self.assertEqual(
            [c["name"] for c in spec["initContainers"]], ["checkout", "cms-storage"]
        )
        main = spec["containers"][0]
        self.assertEqual(main["args"], ["sh", "/repo/tools/deploy/edge_cms.sh", "sync"])
        self.assertIn(
            {"name": "cms-bootstrap-state", "mountPath": "/app/bootstrap-state"},
            main["volumeMounts"],
        )
        self.assertEqual(spec["securityContext"]["fsGroup"], 1000)

    def test_cms_keys_come_from_their_own_secret(self) -> None:
        site = self.get("Deployment", "campaign-site")
        env = {
            item["name"]: item.get("valueFrom", {}).get("secretKeyRef", {})
            for item in site["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        for name in ("PGPASSWORD", "S3_SECRET_ACCESS_KEY", "EMDASH_ENCRYPTION_KEY"):
            self.assertEqual(env[name]["name"], "leonaid-cms", name)

    def test_post_sync_runs_the_cms_steps_in_order(self) -> None:
        job = self.get("Job", "post-sync")
        spec = job["spec"]["template"]["spec"]
        self.assertEqual(
            [c["name"] for c in spec["initContainers"]],
            [
                "checkout",
                "prepare",
                "cms-arm",
                "cms-setup",
                "cms-install",
                "cms-content",
            ],
        )
        self.assertEqual(spec["containers"][0]["name"], "post-sync")
        labels = job["spec"]["template"]["metadata"]["labels"]
        # Mailpit (sign-in code) and the CMS database are reachable.
        self.assertEqual(labels.get("leonaid.org/net-mail-egress"), "true")
        self.assertEqual(labels.get("leonaid.org/net-cms-data"), "true")
        for container in spec["initContainers"][1:] + spec["containers"]:
            mounts = {m["mountPath"] for m in container["volumeMounts"]}
            self.assertTrue(
                {"/repo", "/work", "/campaign"} <= mounts, container["name"]
            )
        campaign = next(v for v in spec["volumes"] if v["name"] == "campaign-seed")
        sources = campaign["projected"]["sources"]
        self.assertEqual(len(sources), 17)
        self.assertTrue(all(source["configMap"]["optional"] for source in sources))


class EdgeReleaseTest(unittest.TestCase):
    def release(self, extra: str = "") -> str:
        lines = [
            "LEONAID_SERVICE_VERSION=edge-abcdef0",
            "LEONAID_RELEASE_COMMIT=" + "b" * 40,
        ]
        for name in (
            "core",
            "web",
            "pwa",
            "public",
            "proxy",
            "survey-validator",
            "campaign-site",
        ):
            key = name.upper().replace("-", "_")
            lines.append(
                f"LEONAID_{key}_IMAGE=ghcr.io/bjoernschotte/leonaid/{name}:main@{DIGEST}"
            )
        return "\n".join(lines) + "\n" + extra

    def test_writes_digests_and_release_values(self) -> None:
        text = edge_release.component(self.release())
        self.assertIn("kind: Component", text)
        self.assertIn(
            f"  - name: ghcr.io/bjoernschotte/leonaid/core\n    digest: {DIGEST}", text
        )
        self.assertIn("LEONAID_SERVICE_VERSION=edge-abcdef0", text)
        self.assertNotIn(":main", text)

    def test_refuses_incomplete_files(self) -> None:
        text = self.release().replace("LEONAID_WEB_IMAGE", "LEONAID_WEBX_IMAGE")
        with self.assertRaisesRegex(edge_release.ReleaseError, "WEB"):
            edge_release.component(text)
        unpinned = self.release().replace(f"core:main@{DIGEST}", "core:main")
        with self.assertRaisesRegex(edge_release.ReleaseError, "CORE"):
            edge_release.component(unpinned)
        with self.assertRaisesRegex(edge_release.ReleaseError, "full commit"):
            edge_release.component(self.release().replace("b" * 40, "b" * 7))


if __name__ == "__main__":
    unittest.main()
