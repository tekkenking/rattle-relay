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
                              ("shutil.which", "/bin/tool"),
                              ("read", "flags : avx2\nMemTotal: 33554432 kB")]:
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
            code = rrelay.main(["doctor", "--host", "--root", str(self.root), "--json", *args])
        report = json.loads(stream.getvalue())
        self.assertEqual(report["verification"], "not_run")
        return code, {c["name"]: c["status"] for c in report["checks"]}

    def test_source_without_compiler(self):
        self.assertEqual(self.run_json()[0], 0)

    def test_suite_requires_disk_and_compiler(self):
        code, checks = self.run_json("--suite")
        self.assertEqual((code, checks["disk"], checks["compiler"]), (1, "insufficient", "missing"))

    def test_suite_with_compiler(self):
        binary = self.root / "rattle/build/rattle"
        binary.touch()
        binary.chmod(0o755)
        self.disk.return_value.free = 100 * rrelay.GIB
        self.assertEqual(self.run_json("--suite")[0], 0)

    def test_missing_tools(self):
        self.mock("shutil.which", None)
        code, checks = self.run_json()
        self.assertEqual((code, checks["bazel"]), (1, "missing"))

    def test_unknown_cpu(self):
        self.mock("read", "")
        code, checks = self.run_json()
        self.assertEqual((code, checks["avx2"]), (3, "unknown"))

    def test_mixed_cpu_flags(self):
        self.assertFalse(rrelay.avx2("flags : avx2\nflags : avx"))

    def test_wrong_directory(self):
        (self.root / "antt/Cargo.toml").unlink()
        self.assertEqual(self.run_json()[1]["checkout"], "missing")

    def test_disk_unavailable(self):
        self.disk.side_effect = OSError()
        self.assertEqual(self.run_json()[1]["disk"], "unknown")

    def test_memory_limit(self):
        self.mock("read", "MemTotal: 8388608 kB")
        self.assertEqual(self.run_json()[1]["memory"], "insufficient")

    def test_unsupported_platform(self):
        self.mock("platform.machine", "aarch64")
        self.assertEqual(self.run_json()[1]["host"], "unsupported")

    def test_macos_colima_22gb(self):
        self.mock("platform.system", "Darwin")
        self.mock("output", None).side_effect = lambda *args: {
            "hw.memsize": str(32 * rrelay.GIB), "hw.optional.arm64": "0",
            "hw.optional.avx2_0": "1", "hw.logicalcpu": "16",
            "vm.swapusage": "total = 2048.00M"}.get(args[-1])
        host = rrelay.diagnose(self.root)
        self.assertEqual(host["hardware"]["memory_gib"], 32)
        self.assertEqual(host["hardware"]["swap_gib"], 2)
        self.assertTrue(host["hardware"]["avx2"])
        self.mock("platform.system", "Linux")
        self.mock("read", "flags : avx2\nMemTotal: 22020096 kB\nMemAvailable: 19922944 kB\nSwapTotal: 0 kB")
        guest = rrelay.diagnose(self.root)
        self.assertEqual(guest["hardware"]["available_gib"], 19)
        self.assertEqual(guest["hardware"]["memory_gib"], 21)
        self.mock("diagnose", host)
        self.mock("container", dict(provider="Colima", status="pass", report=guest))
        code, report = self.auto()
        self.assertEqual((code, report["selected"]), (3, "docker"))
        self.assertFalse(report["checks_passed"])
        self.assertEqual(report["verification"], "not_run")

    def auto(self, *args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = rrelay.main(["doctor", "--root", str(self.root), "--json", *args])
        return code, json.loads(stream.getvalue())

    def test_supported_guest_wins(self):
        guest = rrelay.diagnose(self.root)
        self.mock("platform.system", "Darwin")
        self.mock("output", None)
        self.mock("container", dict(status="pass", report=guest))
        code, report = self.auto()
        self.assertEqual((code, report["selected"]), (0, "docker"))
        self.assertFalse(report["host"]["checks_passed"])

    def test_missing_guest_tools(self):
        self.mock("shutil.which", None)
        self.mock("container", dict(status="pass", report=rrelay.diagnose(self.root)))
        self.assertEqual(self.auto("--docker")[0], 1)

    def test_apple_silicon_under_translation(self):
        self.mock("platform.system", "Darwin")
        self.mock("output", None).side_effect = lambda *args: "1" if args[-1] == "hw.optional.arm64" else None
        data = rrelay.hardware(self.root)
        self.assertEqual(data["arch"], "arm64")
        self.assertFalse(data["avx2"])

    def test_windows(self):
        self.mock("platform.system", "Windows")
        self.mock("windows", dict(wsl_cli=True, physical_gib=32))
        self.assertTrue(rrelay.hardware(self.root)["wsl_cli"])
        self.assertEqual(self.run_json()[1]["host"], "unsupported")

    def test_wsl_limits(self):
        self.mock("platform.release", "6.6-microsoft-standard-WSL2")
        self.mock("read", "").side_effect = lambda path: {
            "/proc/meminfo": "MemTotal: 33554432 kB\nSwapTotal: 65536 kB",
            "/sys/fs/cgroup/memory.max": str(20 * rrelay.GIB),
            "/sys/fs/cgroup/memory.current": str(3 * rrelay.GIB),
            "/sys/fs/cgroup/memory.swap.max": "0",
            "/sys/fs/cgroup/cpu.max": "50000 100000"}.get(path, "")
        h = rrelay.hardware(self.root)
        self.assertTrue(h["wsl"])
        self.assertEqual((h["memory_gib"], h["available_gib"], h["cpus"], h["swap_gib"]),
                         (20, 17, 0.5, 0))

    def test_docker_providers(self):
        out = self.mock("output", None)
        for context, name in [("colima", "Colima"), ("desktop-linux", "Docker Desktop"),
                              ("default", "Docker Engine")]:
            out.side_effect = [context, f"linux|Ubuntu|linux|4|{22*rrelay.GIB}|29.1.3"]
            info = rrelay.engine()
            self.assertEqual((info["provider"], info["memory_gib"], info["cpus"]), (name, 22, 4))

    def test_no_daemon(self):
        self.mock("output", None)
        self.assertEqual(self.auto("--docker")[0], 3)

    def test_no_image(self):
        self.mock("engine", {"status": "pass"})
        self.mock("output", None)
        self.assertEqual(self.auto("--docker")[0], 1)

    def test_host_does_not_contact_docker(self):
        docker = self.mock("container", None)
        self.auto("--host")
        docker.assert_not_called()

    def test_bad_probe(self):
        self.mock("engine", {"status": "pass"})
        self.mock("output", "sha256:example")
        self.mock("subprocess.run", unittest.mock.Mock(returncode=0, stdout="{}"))
        self.assertEqual(self.auto("--docker")[0], 3)

    def test_suite_checker_required(self):
        self.mock("shutil.which", None)
        self.assertEqual(self.run_json("--suite")[1]["antt"], "missing")

    def test_build_limits_and_oom(self):
        out = self.mock("output", None)
        out.side_effect = ["123", "", "image", "a"*64, "exited|137|true"]
        with patch("rrelay.subprocess.Popen") as proc, patch("rrelay.subprocess.call", return_value=137):
            proc.return_value.__enter__.return_value.wait.return_value = 0
            with redirect_stdout(io.StringIO()):
                self.assertEqual(rrelay.build(self.root, 2, 18), 1)
        cmd = out.call_args_list[3].args
        self.assertIn("18g", cmd)
        self.assertIn("JOBS=2", cmd)
        self.assertEqual(cmd[cmd.index("--cpus")+1], "2")

    def test_setup_streams_only_recipe(self):
        (self.root / "Dockerfile").write_text("FROM scratch")
        with patch("rrelay.subprocess.call", return_value=0) as call:
            self.assertEqual(rrelay.setup(self.root), 0)
        self.assertEqual(call.call_args.args[0][-1], "-")

    def test_dirty_checkout(self):
        self.mock("output", None).side_effect = ["123", " M rrelay.py"]
        with patch("sys.stderr", io.StringIO()):
            self.assertEqual(rrelay.build(self.root, 1, None), 1)
