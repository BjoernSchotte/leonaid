"""The contract runner: one import, separate processes, no lost failure."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

RUNNER = Path(__file__).resolve().with_name("run_python_contracts.py")


class RunnerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.write("application.py", "print('imported')\nvalue = []\n")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        return str(path)

    def run_contracts(self, *contracts, preload="application"):
        program = (
            "import sys; sys.path.insert(0, sys.argv[1]); sys.path.insert(1, sys.argv[2]);"
            "import run_python_contracts as r;"
            "sys.exit(r.main(sys.argv[4:], sys.argv[3]))"
        )
        return subprocess.run(
            [
                sys.executable,
                "-c",
                program,
                str(RUNNER.parent),
                str(self.root),
                preload,
                *contracts,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_one_import_and_nothing_passes_from_script_to_script(self):
        contract = (
            "import application, os, sys\n"
            "assert application.value == [] and 'SEEN' not in os.environ\n"
            "application.value.append(1); os.environ['SEEN'] = '1'\n"
            "assert __name__ == '__main__' and sys.argv == [__file__]\n"
            "import neighbour\n"
            "print('ran', neighbour.name)\n"
        )
        paths = []
        for name in ("a", "b"):
            paths.append(self.write(f"{name}/contract.py", contract))
            self.write(f"{name}/neighbour.py", f"name = '{name}'\n")
        result = self.run_contracts(*paths)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("imported"), 1)
        self.assertIn("ran a\n", result.stdout)
        self.assertIn("ran b\n", result.stdout)

    def test_every_kind_of_failure_stops_the_run(self):
        after = self.write("after.py", "print('must not run')\n")
        for body in (
            "raise AssertionError('broken')",
            "import sys; sys.exit(3)",
            "raise SystemExit('refused')",
            "import os, signal; os.kill(os.getpid(), signal.SIGKILL)",
        ):
            with self.subTest(body):
                result = self.run_contracts(self.write("failing.py", body), after)
                self.assertEqual(result.returncode, 1)
                self.assertIn("failing.py ended with status", result.stderr)
                self.assertNotIn("must not run", result.stdout)

    def test_an_application_with_threads_is_refused(self):
        self.write(
            "threaded.py",
            "import threading, time\n"
            "threading.Thread(target=time.sleep, args=(5,), daemon=True).start()\n",
        )
        script = self.write("script.py", "print('must not run')\n")
        result = self.run_contracts(script, preload="threaded")
        self.assertEqual(result.returncode, 1)
        self.assertIn("starts threads", result.stderr)
        self.assertNotIn("must not run", result.stdout)


if __name__ == "__main__":
    unittest.main()
