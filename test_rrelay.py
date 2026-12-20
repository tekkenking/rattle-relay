"""Exercise doctor without installing a compiler or invoking host binaries."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import rrelay


class DoctorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("rattle/build", "antt", "x86-model"):
            (self.root / name).mkdir(parents=True)
        for name in ("rattle/bootstrap.sh", "antt/Cargo.toml"):
            (self.root / name).touch()
        for target, value in [("platform.machine", "x86_64"), ("platform.system", "Linux"),
                              ("shutil.which", "/bin/tool"), ("memory_gib", 32),
                              ("read", "flags : avx2")]:
            self.mock(target, value)
        self.disk = self.mock("shutil.disk_usage", None)
        self.disk.return_value = unittest.mock.Mock(free=20 * rrelay.GIB)

    def mock(self, target, value):
        p = patch("rrelay." + target, return_value=value)
        self.addCleanup(p.stop)
        return p.start()

    def run_json(self, *args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = rrelay.main(["doctor", "--root", str(self.root), "--json", *args])
        report = json.loads(stream.getvalue())
        self.assertEqual(report["verification"], "not_run")
        return code, {c["name"]: c["status"] for c in report["checks"]}

    def test_source_without_compiler(self):
        self.assertEqual(self.run_json()[0], 0)

    def test_suite_requires_disk_and_compiler(self):
        code, checks = self.run_json("--suite")
        self.assertEqual((code, checks["disk"], checks["compiler"]), (1, "fail", "fail"))

    def test_suite_with_compiler(self):
        binary = self.root / "rattle/build/rattle"
        binary.touch()
        binary.chmod(0o755)
        self.disk.return_value.free = 100 * rrelay.GIB
        self.assertEqual(self.run_json("--suite")[0], 0)

    def test_missing_tools(self):
        self.mock("shutil.which", None)
        code, checks = self.run_json()
        self.assertEqual((code, checks["bazel"]), (1, "fail"))

    def test_unknown_cpu(self):
        self.mock("read", "")
        code, checks = self.run_json()
        self.assertEqual((code, checks["avx2"]), (1, "unknown"))

    def test_mixed_cpu_flags(self):
        self.assertFalse(rrelay.avx2("flags : avx2\nflags : avx"))

    def test_wrong_directory(self):
        (self.root / "antt/Cargo.toml").unlink()
        self.assertEqual(self.run_json()[1]["checkout"], "fail")

    def test_disk_unavailable(self):
        self.disk.side_effect = OSError()
        self.assertEqual(self.run_json()[1]["disk"], "unknown")

    def test_memory_limit(self):
        self.mock("memory_gib", 8)
        self.assertEqual(self.run_json()[1]["memory"], "fail")

    def test_unsupported_platform(self):
        self.mock("platform.machine", "aarch64")
        self.assertEqual(self.run_json()[1]["host"], "fail")
