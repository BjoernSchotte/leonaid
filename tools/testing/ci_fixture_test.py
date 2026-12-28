"""Exercise the fixture boundary with real files and archives; no Docker required."""

import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest

from ci_fixture import environment, key, validate

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "dx"))
from generate_secrets import TOKENS, p256_private_key  # noqa: E402
from tools.backup.manifest import key_fingerprint  # noqa: E402

# The shape of every value generate_secrets.py writes for a placeholder.
TOKEN_SHAPES = {
    "__GENERATE_HEX_32__": r"[0-9a-f]{64}",
    "__GENERATE_URLSAFE_32__": r"[A-Za-z0-9_-]{43}",
    "__GENERATE_PASSWORD_24__": r"[A-Za-z0-9]{24}",
    "__GENERATE_PASSWORD_32__": r"[A-Za-z0-9]{32}",
    "__GENERATE_IDENTIFIER_20__": r"[A-Z0-9]{20}",
    "__GENERATE_EMAIL__": r"[a-z0-9._%+-]+@leonaid\.invalid",
    "__GENERATE_P256_PRIVATE_KEY__": r"[A-Za-z0-9_-]{43}",
}


class FixtureBoundaryTests(unittest.TestCase):
    def payload(self, directory, *, link=False):
        state = directory / "state"
        state.write_text("synthetic database fixture")
        if link:
            state.unlink()
            state.symlink_to("/etc/passwd")
        archive = directory / "volume-0.tar"
        with tarfile.open(archive, "w") as output:
            output.add(state, arcname="state")
        metadata = {
            "version": 1,
            "key": key(ROOT),
            "syntheticOnly": True,
            "integrationKey": "",
            "volumes": ["core-postgres-data"],
            "files": {"volume-0.tar": hashlib.sha256(archive.read_bytes()).hexdigest()},
        }
        (directory / "manifest.json").write_text(json.dumps(metadata))
        return archive, metadata

    def test_regular_archive_passes_and_corruption_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            archive, _ = self.payload(directory)
            validate(ROOT, directory)
            with archive.open("ab") as output:
                output.write(b"changed")
            with self.assertRaisesRegex(ValueError, "checksum"):
                validate(ROOT, directory)

    def test_archive_cannot_link_to_host_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.payload(directory, link=True)
            with self.assertRaisesRegex(ValueError, "links or devices"):
                validate(ROOT, directory)

    def test_changed_inputs_and_non_synthetic_payload_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            _, metadata = self.payload(directory)
            metadata["syntheticOnly"] = False
            (directory / "manifest.json").write_text(json.dumps(metadata))
            with self.assertRaisesRegex(ValueError, "provenance"):
                validate(ROOT, directory)
            metadata["key"] = "another-schema"
            (directory / "manifest.json").write_text(json.dumps(metadata))
            with self.assertRaisesRegex(ValueError, "inputs changed"):
                validate(ROOT, directory)

    def test_schema_changes_invalidate_but_request_handlers_do_not(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            migration = root / "migrations/example.py"
            handler = root / "src/leonaid/interfaces/api/example.py"
            for path in (migration, handler):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("initial")
            original = key(root)
            handler.write_text("changed request handler")
            self.assertEqual(key(root), original)
            migration.write_text("changed schema")
            self.assertNotEqual(key(root), original)

    def test_only_modules_the_construction_imports_invalidate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            files = {
                "tools/typst/render_fixtures.py": "from leonaid.domain import invoices\n",
                "src/leonaid/__init__.py": "",
                "src/leonaid/domain/__init__.py": "",
                "src/leonaid/domain/invoices.py": "from .errors import Error\n",
                "src/leonaid/domain/errors.py": "Error = ValueError\n",
                "src/leonaid/domain/push.py": "import json\n",
                "tools/testing/ci_fixture.py": "import shared_stack\n",
                "tools/testing/shared_stack.py": "from . import parallel_stacks\n",
                "tools/testing/parallel_stacks.py": "",
                "tools/testing/module_browser.sh": "true\n",
            }
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text)
            original = key(root)
            for unrelated in (
                "src/leonaid/domain/push.py",
                "tools/testing/module_browser.sh",
            ):
                (root / unrelated).write_text("# changed\n")
                self.assertEqual(key(root), original, unrelated)
            for imported in (
                "src/leonaid/domain/errors.py",
                "tools/testing/parallel_stacks.py",
            ):
                before = key(root)
                (root / imported).write_text("# changed\n")
                self.assertNotEqual(key(root), before, imported)

    def test_environment_is_deterministic_and_local(self):
        content = environment(ROOT)
        self.assertEqual(content, environment(ROOT))
        self.assertIn("LEONAID_ENV=local\n", content)
        self.assertIn("ci-fixture@leonaid.invalid", content)
        self.assertNotIn("__GENERATE_", content)

    def test_synthetic_values_have_the_generated_shapes(self):
        # A synthetic value must pass every check a generated one passes
        # (EmDash, backup manifest, VAPID), or test stacks fail where
        # development stacks work.
        self.assertEqual(set(TOKEN_SHAPES), set(TOKENS))
        synthetic = dict(
            line.split("=", 1) for line in environment(ROOT).splitlines() if "=" in line
        )
        checked = set()
        for line in (ROOT / ".env.example").read_text().splitlines():
            name, _, template = line.partition("=")
            for token, shape in TOKEN_SHAPES.items():
                if token not in template:
                    continue
                checked.add(token)
                pattern = re.escape(template).replace(re.escape(token), shape)
                self.assertRegex(TOKENS[token](), f"^{shape}$", token)
                self.assertRegex(synthetic[name], f"^{pattern}$", name)
        self.assertEqual(checked, set(TOKENS))
        key_fingerprint(synthetic["CMS_ENCRYPTION_KEY"])
        self.assertRegex(
            synthetic["CMS_ENCRYPTION_KEY"], r"^emdash_enc_v1_[A-Za-z0-9_-]{43}$"
        )
        vapid = synthetic["LEONAID_VAPID_PRIVATE_KEY"]
        scalar = base64.urlsafe_b64decode(vapid + "=")
        self.assertEqual(p256_private_key(scalar), vapid)


if __name__ == "__main__":
    unittest.main()
