"""Run the actual Linux test-list reader against small executable harnesses."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


RUNNER = Path(__file__).resolve().parent / "rattle/bazel/run_tests.sh"


@unittest.skipUnless(sys.platform == "linux", "Requires Linux Bash and GNU coreutils")
class RunnerTests(unittest.TestCase):
    def run_list(self, data, expected_ids):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "list").write_bytes(data)
            (root / "ids").touch()
            for name, body in [
                ("primary", 'if [ "$1" = 3 ]; then exit 52; fi'),
                ("io", 'test "$1" = 3 || exit 52'),
            ]:
                harness = root / name
                harness.write_text('#!/bin/bash\nset -eu\n' + body + '\n'
                                   'echo "$1" >> ids\n'
                                   'if [ "$1" = 2 ]; then exit 51; fi\nexit 50\n')
                harness.chmod(0o700)
            result = subprocess.run(["bash", RUNNER, "./primary", "./io", "list"],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual((root / "ids").read_text().splitlines(), expected_ids,
                             (result.stdout, result.stderr))
            return result

    def test_final_failure_is_counted(self):
        for ending in (b"\n", b""):
            with self.subTest(ending=ending):
                result = self.run_list(b"1 first\n2 last" + ending, ["1", "2"])
                self.assertEqual(result.returncode, 1)
                self.assertIn("FAILED  last: returned an error", result.stdout)
                self.assertIn("1 passed, 1 failed", result.stdout)

    def test_single_unterminated_test(self):
        result = self.run_list(b"1 only", ["1"])
        self.assertEqual(result.returncode, 0)
        self.assertIn("1 passed, 0 failed", result.stdout)

    def test_io_fallback_and_ignored_entry(self):
        for ending in (b"\n", b""):
            with self.subTest(ending=ending):
                result = self.run_list(b"1 first\n3 io\n4 skipped ignored" + ending, ["1", "3"])
                self.assertEqual(result.returncode, 0)
                self.assertIn("ignored skipped", result.stdout)
                self.assertIn("2 passed, 0 failed", result.stdout)

    def test_empty_list_fails(self):
        result = self.run_list(b"", [])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("there are no tests", result.stdout)
