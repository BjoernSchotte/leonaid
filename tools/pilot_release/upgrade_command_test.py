"""`./leonaid upgrade VERSION`: download, verification, checkout, re-exec, pins.

Real git and the real leonaid script against a fake release over file://.
The checkout under test carries this working tree's leonaid and upgrade.py;
the release tag is an empty commit on top. There is no stack, so the upgrade
stops at its pre-checks after the release's own leonaid wrote the pins.
Needs the git and Docker CLIs (the verification runs in $PYTHON_IMAGE).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TAG = "v2099.1.1"
VERSION = TAG[1:]
OLD_VERSION = "2099.1.0"
IMAGE_KEYS = (
    "LEONAID_CORE_IMAGE",
    "LEONAID_WEB_IMAGE",
    "LEONAID_PWA_IMAGE",
    "LEONAID_PUBLIC_IMAGE",
    "LEONAID_PROXY_IMAGE",
    "LEONAID_SURVEY_VALIDATOR_IMAGE",
    "LEONAID_CAMPAIGN_SITE_IMAGE",
)
GIT = (
    "git",
    "-c",
    "user.name=upgrade-test",
    "-c",
    "user.email=upgrade-test@leonaid.invalid",
)


def git(*arguments: str, cwd: Path) -> str:
    return subprocess.run(
        [*GIT, *arguments], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def pins(version: str, commit: str) -> dict[str, str]:
    values = {"LEONAID_SERVICE_VERSION": version, "LEONAID_RELEASE_COMMIT": commit}
    for key in IMAGE_KEYS:
        name = (
            key.removeprefix("LEONAID_")
            .removesuffix("_IMAGE")
            .lower()
            .replace("_", "-")
        )
        digest = hashlib.sha256(f"{name}{version}".encode()).hexdigest()
        values[key] = f"ghcr.io/example/leonaid/{name}:{version}@sha256:{digest}"
    return values


class UpgradeCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="leonaid-upgrade-command-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # A bare origin that borrows this repository's objects (no copy).
        origin = self.tmp / "origin.git"
        git("init", "--quiet", "--bare", str(origin), cwd=self.tmp)
        common = Path(
            git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=ROOT)
        )
        (origin / "objects/info/alternates").write_text(f"{common / 'objects'}\n")
        if (common / "shallow").is_file():
            # CI checks out one commit; its parents are not there.
            shutil.copy2(common / "shallow", origin / "shallow")
        git(
            "update-ref",
            "refs/heads/base",
            git("rev-parse", "HEAD", cwd=ROOT),
            cwd=origin,
        )
        self.checkout = self.tmp / "checkout"
        git(
            "clone",
            "--quiet",
            "--shared",
            "--branch",
            "base",
            str(origin),
            str(self.checkout),
            cwd=self.tmp,
        )
        for path in ("leonaid", "tools/pilot_release/upgrade.py"):
            shutil.copy2(ROOT / path, self.checkout / path)
        git(
            "commit",
            "--quiet",
            "--all",
            "--allow-empty",
            "-m",
            "installed release",
            cwd=self.checkout,
        )
        self.installed = git("rev-parse", "HEAD", cwd=self.checkout)
        git(
            "commit",
            "--quiet",
            "--allow-empty",
            "-m",
            "next release",
            cwd=self.checkout,
        )
        self.release_commit = git("rev-parse", "HEAD", cwd=self.checkout)
        git("tag", "--annotate", "-m", TAG, TAG, cwd=self.checkout)
        git(
            "push",
            "--quiet",
            "origin",
            "HEAD:refs/heads/base",
            "HEAD:refs/heads/main",
            f"refs/tags/{TAG}",
            cwd=self.checkout,
        )
        git("tag", "--delete", TAG, cwd=self.checkout)
        git("reset", "--quiet", "--hard", self.installed, cwd=self.checkout)

        self.published = self.tmp / "published"
        self.publish(pins(VERSION, self.release_commit))
        self.releases = self.tmp / "releases"
        self.env_file = self.tmp / "operator.env"
        old = pins(OLD_VERSION, self.installed)
        self.env_file.write_text(
            "LEONAID_COMPOSE_PROJECT=leonaid-staging-upgradecommandtest\n"
            "LEONAID_CMS_ENABLED=false\n"
            "LEONAID_SECRET_KEY=keep-this-secret\n"
            + "".join(f"{key}={value}\n" for key, value in old.items())
        )
        self.env_file.chmod(0o600)
        self.original_env = self.env_file.read_text()
        (self.tmp / "backup.json").write_text("{}\n")
        (self.tmp / "restic-password").write_text("x" * 32)
        self.config = self.tmp / "upgrade.env"
        self.config.write_text(
            f"LEONAID_CHECKOUT={self.checkout}\n"
            f"LEONAID_ENV_FILE={self.env_file}\n"
            f"LEONAID_BACKUP_MANIFEST={self.tmp / 'backup.json'}\n"
            f"LEONAID_RESTIC_PASSWORD_FILE={self.tmp / 'restic-password'}\n"
            f"LEONAID_RELEASES_DIRECTORY={self.releases}\n"
        )
        self.lock = self.tmp / "stack.lock"

    def opt_in_to_edge(self) -> None:
        with self.config.open("a") as handle:
            handle.write("LEONAID_UPGRADE_CHANNEL=edge\n")

    def publish(
        self, values: dict[str, str], *, tamper: bool = False, tag: str = TAG
    ) -> None:
        directory = self.published / tag
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "release-images.env").write_text(
            "".join(f"{key}={value}\n" for key, value in values.items())
        )
        manifest = {
            "version": values["LEONAID_SERVICE_VERSION"],
            "gitCommit": values["LEONAID_RELEASE_COMMIT"],
        }
        for name in ("release-manifest.json", "release-manifest-cms.json"):
            (directory / name).write_text(json.dumps(manifest))
        names = (
            "release-images.env",
            "release-manifest.json",
            "release-manifest-cms.json",
        )
        (directory / "SHA256SUMS").write_text(
            "".join(
                f"{hashlib.sha256((directory / name).read_bytes()).hexdigest()}  {name}\n"
                for name in names
            )
        )
        if tamper:
            with (directory / "release-manifest.json").open("a") as handle:
                handle.write(" ")

    def upgrade(
        self, *arguments: str, extra: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            key: value
            for key, value in os.environ.items()
            if key in {"PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG", "TMPDIR"}
        }
        environment["LEONAID_RELEASE_DOWNLOAD_URL"] = f"file://{self.published}"
        environment["LEONAID_RELEASE_API_URL"] = f"file://{self.tmp / 'latest.json'}"
        environment["LEONAID_UPGRADE_RETRY_SECONDS"] = "0"
        environment["LEONAID_STACK_LOCK"] = str(self.lock)
        environment.update(extra or {})
        return subprocess.run(
            [
                str(self.checkout / "leonaid"),
                "upgrade",
                *arguments,
                "--config",
                str(self.config),
            ],
            cwd=self.checkout,
            env=environment,
            capture_output=True,
            text=True,
            timeout=600,
        )

    def head(self) -> str:
        return git("rev-parse", "HEAD", cwd=self.checkout)

    def test_downloads_checks_out_reexecutes_and_writes_pins(self) -> None:
        result = self.upgrade(TAG)
        output = result.stdout + result.stderr
        # No stack exists: the release's upgrade stops at its pre-checks.
        self.assertNotEqual(result.returncode, 0, output)
        for expected in (
            f"downloaded and verified {TAG}",
            f"upgrade: checked out {TAG}",
            "upgrade: phase: verify",
            "upgrade: wrote the release pins",
            "upgrade: phase: pre-checks",
            "upgrade: durations (seconds):",
        ):
            self.assertIn(expected, output)
        self.assertEqual(self.head(), self.release_commit)
        env = self.env_file.read_text()
        self.assertIn("LEONAID_SECRET_KEY=keep-this-secret\n", env)
        for key, value in pins(VERSION, self.release_commit).items():
            self.assertEqual(env.count(f"{key}="), 1, key)
            if key in IMAGE_KEYS:
                # Pinned by digest alone: the release tag does not reach
                # Compose, so an unchanged image keeps its container.
                repository, digest = value.split("@")
                value = f"{repository.rsplit(':', 1)[0]}@{digest}"
            self.assertIn(f"{key}={value}\n", env)
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)
        before = self.releases / TAG / "operator.env.before"
        self.assertEqual(before.read_text(), self.original_env)
        self.assertEqual(before.stat().st_mode & 0o777, 0o600)
        self.assertFalse((self.releases / "installed-release").exists())

        # The same command again keeps the previous release's env backup.
        self.upgrade(TAG)
        self.assertEqual(before.read_text(), self.original_env)

    def test_prepare_changes_nothing_and_the_upgrade_reuses_its_download(
        self,
    ) -> None:
        result = self.upgrade("--prepare", TAG)
        output = result.stdout + result.stderr
        # No stack exists: the release's pre-checks fail, as in the upgrade.
        self.assertNotEqual(result.returncode, 0, output)
        for expected in (
            f"downloaded and verified {TAG}",
            "upgrade: phase: prepare",
            f"upgrade: prepare: the pre-checks of {TAG} run from a temporary checkout",
            "upgrade: phase: pre-checks",
            "upgrade: durations (seconds):",
            f"upgrade: FAILED: the preparation of {TAG} failed; nothing was changed",
        ):
            self.assertIn(expected, output)
        self.assertNotIn("checked out", output)
        # Checkout, env file and pins are untouched; the temporary checkout
        # and env copy are gone.
        self.assertEqual(self.head(), self.installed)
        self.assertEqual(self.env_file.read_text(), self.original_env)
        release = self.releases / TAG
        self.assertFalse((release / "operator.env.before").exists())
        self.assertFalse((release / "prepare-checkout").exists())
        self.assertEqual(list(release.glob(".prepare.env.*")), [])
        self.assertEqual(
            git("worktree", "list", "--porcelain", cwd=self.checkout).count(
                "worktree "
            ),
            1,
        )
        self.assertTrue((release / "SHA256SUMS").is_file())

        # The upgrade itself takes the verified download instead of a new one.
        upgraded = self.upgrade(TAG)
        output = upgraded.stdout + upgraded.stderr
        for expected in (
            f"upgrade: {TAG} was downloaded and verified before",
            f"upgrade: checked out {TAG}",
            "upgrade: wrote the release pins",
            "upgrade: phase: pre-checks",
        ):
            self.assertIn(expected, output)
        self.assertNotIn(f"downloaded and verified {TAG} into", output)
        self.assertEqual(self.head(), self.release_commit)

    def test_prepare_refuses_clear_failed(self) -> None:
        result = self.upgrade("--prepare", "--clear-failed")
        self.assertEqual(result.returncode, 64, result.stdout + result.stderr)

    def test_refuses_a_changed_download_before_any_change(self) -> None:
        self.publish(pins(VERSION, self.release_commit), tamper=True)
        result = self.upgrade(TAG)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("SHA-256 mismatch", output)
        self.assertIn("downloading them again", output)
        self.assertEqual(self.head(), self.installed)
        self.assertEqual(self.env_file.read_text(), self.original_env)
        self.assertFalse((self.releases / TAG).exists())

    def test_refuses_a_tag_that_is_not_the_release_commit(self) -> None:
        self.publish(pins(VERSION, "f" * 40))
        result = self.upgrade(TAG)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("but the release names", output)
        self.assertEqual(self.head(), self.installed)
        self.assertEqual(self.env_file.read_text(), self.original_env)

    def test_refuses_local_changes_in_the_checkout(self) -> None:
        with (self.checkout / "README.md").open("a") as handle:
            handle.write("local change\n")
        result = self.upgrade(TAG)
        self.assertIn("has local changes", result.stdout + result.stderr)
        self.assertEqual(self.head(), self.installed)

    def publish_edge(self, commit: str) -> str:
        version = f"edge-{commit[:7]}"
        self.publish(pins(version, commit), tag="edge")
        return version

    def test_edge_channel_needs_the_opt_in(self) -> None:
        self.publish_edge(self.release_commit)
        result = self.upgrade("--channel", "edge")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("needs LEONAID_UPGRADE_CHANNEL=edge", result.stderr)
        self.assertEqual(self.head(), self.installed)
        self.assertFalse(self.releases.joinpath("edge").exists())

    def test_edge_channel_refuses_a_downgrade(self) -> None:
        self.opt_in_to_edge()
        self.publish_edge(self.installed)
        self.releases.mkdir()
        (self.releases / "installed-release").write_text(
            f"edge-{self.release_commit[:7]} {self.release_commit}\n"
        )
        result = self.upgrade("--channel", "edge")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("a downgrade", result.stderr)
        self.assertEqual(self.head(), self.installed)
        self.assertEqual(self.env_file.read_text(), self.original_env)

    def hold_lock(self) -> subprocess.Popen[bytes]:
        self.lock.touch()
        holder = subprocess.Popen(
            ["flock", str(self.lock), "sleep", "60"],
        )
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        for _ in range(50):
            probe = subprocess.run(["flock", "-n", str(self.lock), "true"])
            if probe.returncode != 0:
                return holder
            subprocess.run(["sleep", "0.1"], check=True)
        self.fail("the test could not take the stack lock")

    def test_a_held_lock_fails_a_manual_run_and_skips_a_timer_run(self) -> None:
        self.hold_lock()
        result = self.upgrade(TAG)
        self.assertEqual(result.returncode, 75, result.stdout + result.stderr)
        self.assertIn("another backup, upgrade or restore holds", result.stderr)
        skipped = self.upgrade(TAG, extra={"LEONAID_STACK_LOCK_BUSY": "skip"})
        self.assertEqual(skipped.returncode, 0, skipped.stdout + skipped.stderr)
        self.assertIn("skipping this run", skipped.stdout)
        self.assertEqual(self.head(), self.installed)
        self.assertFalse((self.releases / TAG).exists())

    def test_the_lock_is_held_across_the_reexec(self) -> None:
        # The release's leonaid (after the checkout) must not wait for or
        # lose the lock of the leonaid that re-executed it.
        result = self.upgrade(TAG)
        output = result.stdout + result.stderr
        self.assertIn("upgrade: phase: pre-checks", output)
        self.assertNotIn("holds", output)

    def test_a_failed_upgrade_blocks_until_it_is_cleared(self) -> None:
        marker = self.tmp / "upgrade-failed"
        marker.write_text("recovery manifest: /x/pre-upgrade.json\n")
        result = self.upgrade(TAG)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("an earlier upgrade failed", result.stderr)
        self.assertIn("recovery manifest: /x/pre-upgrade.json", result.stderr)
        self.assertIn("--clear-failed", result.stderr)
        self.assertEqual(self.head(), self.installed)
        self.assertFalse((self.releases / TAG).exists())
        cleared = self.upgrade("--clear-failed")
        self.assertEqual(cleared.returncode, 0, cleared.stdout + cleared.stderr)
        self.assertIn("the failure marker is cleared", cleared.stdout)
        self.assertFalse(marker.exists())
        # The recorded recovery point is gone: no resume note.
        self.assertFalse((self.tmp / "upgrade-resume").exists())

    def test_clearing_a_failure_records_the_resume_note(self) -> None:
        recovery = self.tmp / "backup.pre-upgrade-20261218T000000Z.json"
        recovery.write_text("{}\n")
        (self.tmp / "upgrade-failed").write_text(f"recovery manifest: {recovery}\n")
        cleared = self.upgrade("--clear-failed")
        self.assertEqual(cleared.returncode, 0, cleared.stdout + cleared.stderr)
        self.assertIn(f"recovery point {recovery}", cleared.stdout)
        self.assertEqual((self.tmp / "upgrade-resume").read_text(), f"{recovery}\n")

    def test_edge_channel_checks_out_the_main_commit(self) -> None:
        self.opt_in_to_edge()
        version = self.publish_edge(self.release_commit)
        result = self.upgrade("--channel", "edge")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        for expected in (
            f"downloaded and verified {version}",
            f"upgrade: checked out {version}",
            "upgrade: phase: verify",
            "upgrade: wrote the release pins",
            "upgrade: phase: pre-checks",
        ):
            self.assertIn(expected, output)
        self.assertEqual(self.head(), self.release_commit)
        self.assertIn(f"LEONAID_SERVICE_VERSION={version}\n", self.env_file.read_text())
        before = self.releases / version / "operator.env.before"
        self.assertEqual(before.read_text(), self.original_env)

    def test_edge_channel_does_nothing_when_installed(self) -> None:
        self.opt_in_to_edge()
        version = self.publish_edge(self.release_commit)
        self.releases.mkdir()
        (self.releases / "installed-release").write_text(
            f"{version} {self.release_commit}\n"
        )
        # The staging timer asks every minute: an unchanged build needs only
        # release-images.env (no REST API, no other file) and logs one line.
        for name in (
            "release-manifest.json",
            "release-manifest-cms.json",
            "SHA256SUMS",
        ):
            (self.published / "edge" / name).unlink()
        result = self.upgrade("--channel", "edge")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            result.stdout,
            f"upgrade: OK: edge build {self.release_commit} is installed already; "
            "nothing to do\n",
        )
        self.assertEqual(result.stderr, "")
        self.assertEqual(self.head(), self.installed)
        self.assertEqual(self.env_file.read_text(), self.original_env)
        self.assertEqual(
            sorted(path.name for path in self.releases.iterdir()), ["installed-release"]
        )

    def test_edge_channel_blocks_when_edge_cannot_be_read(self) -> None:
        self.opt_in_to_edge()
        result = self.upgrade("--channel", "edge")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cannot download release-images.env of edge", result.stderr)
        self.assertEqual(self.head(), self.installed)

    def test_edge_channel_refuses_an_unknown_commit(self) -> None:
        self.opt_in_to_edge()
        self.publish_edge("f" * 40)
        result = self.upgrade("--channel", "edge")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not in the repository", result.stdout + result.stderr)
        self.assertEqual(self.head(), self.installed)
        self.assertEqual(self.env_file.read_text(), self.original_env)

    def test_an_edge_build_is_not_a_version_argument(self) -> None:
        result = self.upgrade("edge-abcdef1")
        self.assertEqual(result.returncode, 64)
        self.assertIn("--channel edge", result.stderr)

    def test_latest_does_nothing_when_installed(self) -> None:
        (self.tmp / "latest.json").write_text(
            json.dumps({"tag_name": TAG, "name": "x"})
        )
        self.releases.mkdir()
        (self.releases / "installed-release").write_text(f"{TAG} {'a' * 40}\n")
        result = self.upgrade("--latest")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("installed already; nothing to do", result.stdout)
        self.assertEqual(self.head(), self.installed)

    def follow(self, channel: str) -> None:
        with self.config.open("a") as handle:
            handle.write(f"LEONAID_UPGRADE_CHANNEL={channel}\n")

    def test_follow_needs_a_channel(self) -> None:
        result = self.upgrade("--follow")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(
            "--follow needs LEONAID_UPGRADE_CHANNEL=edge or stable", result.stderr
        )
        self.assertEqual(self.head(), self.installed)

    def test_follow_edge_is_the_edge_channel(self) -> None:
        self.follow("edge")
        version = self.publish_edge(self.release_commit)
        self.releases.mkdir()
        (self.releases / "installed-release").write_text(
            f"{version} {self.release_commit}\n"
        )
        result = self.upgrade("--follow")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(
            f"edge build {self.release_commit} is installed already", result.stdout
        )

    def test_follow_stable_waits_while_the_edge_build_contains_the_release(
        self,
    ) -> None:
        # The release rehearsal host followed edge before: it runs a main
        # commit newer than the newest release and waits for the next one.
        self.follow("stable")
        (self.tmp / "latest.json").write_text(json.dumps({"tag_name": TAG}))
        newer = git(
            "commit-tree",
            f"{self.release_commit}^{{tree}}",
            "-p",
            self.release_commit,
            "-m",
            "main after the release",
            cwd=self.checkout,
        )
        self.releases.mkdir()
        (self.releases / "installed-release").write_text(f"edge-{newer[:7]} {newer}\n")
        for name in (
            "release-manifest.json",
            "release-manifest-cms.json",
            "SHA256SUMS",
        ):
            (self.published / TAG / name).unlink()
        result = self.upgrade("--follow")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Every minute on the rehearsal host: one journal line, nothing else.
        self.assertEqual(
            result.stdout,
            f"upgrade: OK: the installed build edge-{newer[:7]} already contains "
            f"the newest release {TAG}; nothing to do\n",
        )
        self.assertEqual(self.head(), self.installed)
        self.assertEqual(self.env_file.read_text(), self.original_env)

    def test_latest_refuses_an_invalid_tag(self) -> None:
        (self.tmp / "latest.json").write_text(json.dumps({"tag_name": "v1; rm -rf /"}))
        result = self.upgrade("--latest")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no valid tag", result.stderr)


if __name__ == "__main__":
    unittest.main()
