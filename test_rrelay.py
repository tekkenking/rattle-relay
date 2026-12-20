"""Exercise doctor without installing a compiler or invoking host binaries."""
import os
import subprocess
import sys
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
        self.mock("checkout_eol", None)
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

    def test_mac_swap_usage_and_pressure(self):
        self.mock("platform.system", "Darwin")
        self.mock("output", None).side_effect = lambda *args: {
            "vm.swapusage": "total = 25.00G  used = 24370.50M  free = 1229.50M  (encrypted)",
            "kern.memorystatus_vm_pressure_level": "2",
        }.get(args[-1])
        report = rrelay.diagnose(self.root)
        h = report["hardware"]
        self.assertEqual(h["swap_gib"], 25)
        self.assertEqual(h["swap_used_gib"], 24370.5 / 1024)
        self.assertEqual(h["swap_free_gib"], 1229.5 / 1024)
        self.assertEqual(h["memory_pressure_level"], 2)
        check = next(c for c in report["checks"] if c["name"] == "memory_pressure")
        self.assertEqual((check["status"], check["required"]), ("warning", False))

    def test_mac_missing_swap_data_is_unknown(self):
        self.mock("output", None)
        h = rrelay.mac()
        for field in ("swap_gib", "swap_used_gib", "swap_free_gib", "memory_pressure_level"):
            self.assertIsNone(h[field])

    def test_mac_paging_sample_uses_reported_page_size(self):
        self.mock("platform.system", "Darwin")
        samples = iter(["Swapins: 25.\nSwapouts: 100.", "Swapins: 27.\nSwapouts: 105."])
        def output(*args):
            if args[0] == "vm_stat":
                return "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n" + next(samples)
            return None
        self.mock("output", None).side_effect = output
        with patch("rrelay.time") as clock:
            clock.monotonic.side_effect = [10.0, 13.125]
            code, report = self.auto("--host", "--sample-seconds", "3")
        clock.sleep.assert_called_once_with(3)
        self.assertEqual(report["hardware"]["swap_sample_seconds"], 3.125)
        self.assertEqual(code, 1)
        self.assertEqual(report["hardware"]["swap_in_bytes"], 32768)
        self.assertEqual(report["hardware"]["swap_out_bytes"], 81920)
        self.assertEqual(report["verification"], "not_run")

    def mock_paging_clock(self):
        # Leave the shared time module intact for subprocess timeout handling.
        self.mock("time", None).monotonic.return_value = 0.0

    def test_linux_paging_report_is_host_only(self):
        guest = rrelay.diagnose(self.root)
        self.mock("container", dict(provider="Colima", status="pass", report=guest))
        samples = iter(["pswpin 5\npswpout 10", "pswpin 5\npswpout 12"])
        self.mock("read", "").side_effect = lambda path: (next(samples) if path == "/proc/vmstat"
            else "flags : avx2\nMemTotal: 33554432 kB")
        self.mock_paging_clock()
        with patch("rrelay.os.sysconf", return_value=4096, create=True):
            code, report = self.auto("--docker", "--sample-seconds", "1")
        self.assertEqual(code, 0)
        self.assertNotIn("swap_out_bytes", report["hardware"])
        self.assertEqual(report["host"]["hardware"]["swap_in_bytes"], 0)
        self.assertEqual(report["host"]["hardware"]["swap_out_bytes"], 8192)

    def test_unavailable_or_reset_paging_counters(self):
        self.mock_paging_clock()
        for end in (None, (1, 1), (5, 2)):
            with self.subTest(end=end), patch(
                    "rrelay.paging_counters", side_effect=[(2, 3), end]):
                code, report = self.auto("--host", "--sample-seconds", "1")
                self.assertEqual(code, 0)
                self.assertIsNone(report["hardware"]["swap_out_bytes"])
                self.assertIsNone(report["hardware"]["swap_in_bytes"])

    def test_paging_status_does_not_change_environment_verdict(self):
        self.mock_paging_clock()
        for after, status in [((1, 0), "pass"), ((1, 1), "warning"), (None, "unknown")]:
            with self.subTest(after=after), patch(
                    "rrelay.paging_counters", side_effect=[(0, 0), after]):
                code, checks = self.run_json("--sample-seconds", "1")
                self.assertEqual((code, checks["swap_activity"]), (0, status))

    def test_bounded_sample_duration(self):
        for value in ("0", "-1", "301", "1.2"):
            with self.subTest(value=value), patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as ex:
                rrelay.main(["doctor", "--host", "--sample-seconds", value])
            self.assertEqual(ex.exception.code, 2)

    def test_default_doctor_skips_paging_sample(self):
        with patch("rrelay.sample_paging") as sample:
            _, report = self.auto("--host")
        sample.assert_not_called()
        self.assertNotIn("swap_out_bytes", report["hardware"])

    def guest_tools(self, **overrides):
        tools = {"bash": "GNU bash, version 5.2.15(1)-release (x86_64-pc-linux-gnu)",
                 "realpath": "realpath (GNU coreutils) 9.1",
                 "rustup show": "nightly-2026-08-15-x86_64-unknown-linux-gnu (default)",
                 "rustup target": "x86_64-unknown-linux-gnu\nx86_64-unknown-linux-musl",
                 "rustc": "rustc 1.99.0-nightly (abcdef 2026-08-14)",
                 "cargo": "cargo 1.99.0-nightly (abcdef 2026-08-11)", "gcc": "12.2.0"}
        tools.update(overrides)
        def probe(*args, timeout):
            self.assertEqual(timeout, 3)
            return tools[" ".join(args[:2]) if args[0] == "rustup" else args[0]]
        with patch.dict(os.environ, RRELAY_GUEST_CHECK="1"), patch(
                "rrelay.output", side_effect=probe), patch(
                "rrelay.rust_channel", return_value="nightly-2026-08-15"):
            report = rrelay.diagnose(Path("/src"))
        return report["toolchain"], {c["name"]: c["status"] for c in report["checks"]}

    def test_guest_toolchain_versions(self):
        versions, checks = self.guest_tools()
        self.assertEqual(versions["rust_channel"], "nightly-2026-08-15")
        self.assertEqual(versions["gcc"], "12.2.0")
        for key in ("bash_version", "coreutils_version", "rust_channel", "musl_target",
                    "rustc_version", "cargo_version", "gcc_version"):
            self.assertEqual(checks[key], "pass", key)

    def test_guest_incompatible_versions(self):
        _, checks = self.guest_tools(bash="GNU bash, version 4.3.0",
            realpath="realpath (GNU coreutils) 8.30",
            **{"rustup show": "nightly-2026-08-14-x86_64-unknown-linux-gnu (default)",
               "rustup target": "x86_64-unknown-linux-gnu"})
        for key in ("bash_version", "coreutils_version", "rust_channel", "musl_target"):
            self.assertEqual(checks[key], "unsupported", key)

    def test_guest_unknown_versions(self):
        _, checks = self.guest_tools(bash=None, realpath="unrecognized version 9.9",
            gcc="", rustc="error", cargo=None, **{"rustup show": None, "rustup target": None})
        for key in ("bash_version", "coreutils_version", "rust_channel", "musl_target",
                    "rustc_version", "cargo_version", "gcc_version"):
            self.assertEqual(checks[key], "unknown", key)

    def test_guest_pin_is_read_from_checkout(self):
        pin = self.root / "antt/rust-toolchain.toml"
        with patch("rrelay.read", side_effect=lambda path: Path(path).read_text()):
            for content in ("", "bad toml", "[toolchain]\nchannel = 1",
                            '[toolchain]\nchannel = "nightly"'):
                pin.write_text(content)
                self.assertIsNone(rrelay.rust_channel(self.root))
            pin.write_text('[toolchain]\nchannel = "nightly-2026-08-15"')
            expected = "nightly-2026-08-15" if sys.version_info >= (3, 11) else None
            self.assertEqual(rrelay.rust_channel(self.root), expected)

    def test_host_does_not_execute_guest_tools(self):
        with patch("rrelay.guest_toolchain") as probe:
            self.run_json()
        probe.assert_not_called()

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
        self.mock("storage_preflight", 0)
        self.mock("subprocess.check_output", b"manifest")
        with patch("rrelay.stream_source", return_value=137):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(rrelay.build(self.root, 2, 18), 1)
        cmd = out.call_args_list[3].args
        self.assertIn(f"RESERVE_BYTES={5*rrelay.GIB}", cmd)
        self.assertIn(f"BOOTSTRAP_MONITOR={rrelay.BOOTSTRAP_RUNNER}", cmd)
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

    def test_storage_blocks_before_build_container(self):
        for disk, code in [(None, 3), ("not JSON", 3), ("[null, 42]", 3),
                           ("[5, 400]", 1), (f"[{40*rrelay.GIB}, 0]", 1)]:
            with self.subTest(disk=disk), patch("rrelay.output") as out:
                out.side_effect = ["rev", "", "image", disk]
                with patch("sys.stderr", io.StringIO()), redirect_stdout(io.StringIO()):
                    self.assertEqual(rrelay.build(self.root, 1, None), code)
                self.assertEqual(out.call_args.args[:3], ("docker", "run", "--rm"))
                self.assertNotIn("--mount", out.call_args.args)

    def test_colima_26_gib_warning(self):
        out = self.mock("output", f"[{26*rrelay.GIB}, 500000]")
        with patch("sys.stderr", io.StringIO()) as err, redirect_stdout(io.StringIO()):
            self.assertEqual(rrelay.storage_preflight("image"), 0)
        self.assertIn("headroom", err.getvalue())
        self.assertIn("colima ssh", err.getvalue())
        self.assertNotIn("prune", str(out.call_args))

    def test_preflight_only(self):
        out = self.mock("output", None)
        out.side_effect = ["rev", "", "image", f"[{35*rrelay.GIB}, 900000]", "c"*64]
        self.mock("subprocess.check_output", b"manifest")
        self.mock("stream_source", 0)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(rrelay.build(self.root, 1, None, True), 0)
        self.assertIn("CHECK_ONLY=1", out.call_args.args)
        self.assertFalse(any(arg.startswith("BOOTSTRAP_MONITOR=") for arg in out.call_args.args))
        self.assertIn("--rm", out.call_args.args)
        self.assertIn("--network=none", out.call_args.args)


@unittest.skipIf(os.name == "nt", "The build monitor runs in a Linux container")
class MonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)

    def run_monitor(self, script, setup=""):
        command = [sys.executable, "-I", "-c", rrelay.BOOTSTRAP_MONITOR + "\n" + setup +
                   "\nraise SystemExit(monitor(command, reserve, interval=0.05))"]
        command.extend(["1", sys.executable, "-c", script])
        return subprocess.run(command, cwd=self.cwd, capture_output=True, text=True, timeout=10)

    def test_exit_code_and_missing_metrics(self):
        result = self.run_monitor("print('Stage 0'); raise SystemExit(17)",
                                  "cgroup = Path('missing')")
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assertIn("Stage 0", result.stdout)
        samples = [json.loads(line) for line in result.stderr.splitlines()]
        self.assertGreaterEqual(len(samples), 2)
        self.assertIsNone(samples[-1]["memory_peak_bytes"])
        self.assertIsNone(samples[-1]["cpu_usage_usec"])
        self.assertIsNone(samples[-1]["oom_kill"])
        self.assertGreater(samples[-1]["free_bytes"], 0)

    def test_no_start_when_storage_unavailable(self):
        for probe in ["raise OSError('probe failed')", "return reserve - 1, 100", "return reserve, 0"]:
            with self.subTest(probe=probe):
                result = self.run_monitor("open('started', 'w').close()", "def storage(): " + probe)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("storage", result.stderr)
                self.assertFalse((self.cwd / "started").exists())

    def test_storage_drops_during_build(self):
        result = self.run_monitor(
            "import time; open('started', 'w').close(); time.sleep(5); open('finished', 'w').close()",
            "def storage(): return (reserve - int(Path('started').exists()), 100)")
        self.assertTrue((self.cwd / "started").exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("storage", result.stderr)
        self.assertFalse((self.cwd / "finished").exists())

    def test_final_sample_and_cgroup_counters(self):
        for name, value in [("memory.current", "0"), ("memory.peak", "123"),
                            ("memory.swap.current", "4"), ("cpu.stat", "usage_usec 999\n"),
                            ("memory.events", "oom 0\noom_kill 0\n")]:
            (self.cwd / name).write_text(value)
        result = self.run_monitor("pass", "cgroup = Path('.')")
        self.assertEqual(result.returncode, 0, result.stderr)
        last = json.loads(result.stderr.splitlines()[-1])
        self.assertEqual([last[key] for key in ("memory_bytes", "memory_peak_bytes",
                          "swap_bytes", "cpu_usage_usec", "oom_kill")], [0, 123, 4, 999, 0])

    def test_success_requires_executable_compiler(self):
        cmd = [sys.executable, "-I", "-c", rrelay.BOOTSTRAP_RUNNER, "1",
               sys.executable, "-c", "pass"]
        binary = self.cwd / "build/rattle"
        binary.parent.mkdir()
        binary.touch(mode=0o600)
        result = subprocess.run(cmd, cwd=self.cwd, capture_output=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"no executable compiler", result.stderr)
        binary.chmod(0o700)
        result = subprocess.run(cmd, cwd=self.cwd, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_oom_kill_cannot_report_success(self):
        result = self.run_monitor("open('memory.events','w').write('oom_kill 1')",
                                  "cgroup = Path('.')")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("OOM", result.stderr)


@unittest.skipIf(os.name == "nt", "Linux container integration requires POSIX tar and Bash")
class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="test checkout ")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        self.shell = self.repo / "rattle/bootstrap.sh"
        self.shell.parent.mkdir()
        self.source = b"#!/bin/bash\nexit 99\n"
        self.shell.write_bytes(self.source)
        self.shell.chmod(0o755)
        (self.repo / "fixture.bin").write_bytes(b"\x00\xff\r\n")
        (self.repo / "link").symlink_to("rattle/bootstrap.sh")
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.git("add", ".")
        self.original = self.git("write-tree").strip().decode()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args])

    def export(self, tree):
        return subprocess.check_output(rrelay.archive_command(self.repo, tree))

    def verify(self, tree, archive, before=0, after=0):
        manifest = self.git("ls-tree", "-rz", tree)
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, MANIFEST_SIZE=str(len(manifest)), VERIFY_TREE=rrelay.VERIFY_TREE,
                       BEFORE_GIB=str(before), AFTER_GIB=str(after), CHECK_ONLY="1")
            result = subprocess.run(["bash", "-c", rrelay.BUILD_SCRIPT], cwd=folder,
                                    env=env, input=manifest + archive, capture_output=True)
            if not result.returncode:
                work = Path(folder) / "work"
                self.assertEqual((work / "rattle/bootstrap.sh").read_bytes(), self.source)
                self.assertEqual((work / "fixture.bin").read_bytes(), b"\x00\xff\r\n")
                self.assertTrue((work / "link").is_symlink())
            return result

    def test_real_git_modes_and_checkout(self):
        (self.repo / ".gitattributes").write_bytes(Path(__file__).with_name(".gitattributes").read_bytes())
        self.git("add", ".gitattributes")
        tree = self.git("write-tree").strip().decode()
        for mode in ("true", "false", "input"):
            with self.subTest(mode=mode):
                self.git("config", "core.autocrlf", mode)
                self.shell.unlink()
                self.git("checkout-index", "rattle/bootstrap.sh")
                self.assertEqual(self.shell.read_bytes(), self.source)
                self.shell.write_bytes(self.source.replace(b"\n", b"\r\n"))
                self.assertEqual(rrelay.checkout_eol(self.repo)["working_crlf"], 1)
                for rev in (self.original, tree):
                    r = self.verify(rev, self.export(rev))
                    self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(b"\r\n", self.shell.read_bytes())
                self.assertEqual(self.git("config", "core.autocrlf").strip().decode(), mode)

    def test_original_archive_crlf_rejected(self):
        archive = self.git("-c", "core.autocrlf=true", "archive", "--format=tar", self.original)
        result = self.verify(self.original, archive)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"CRLF", result.stderr)

    def test_committed_crlf_rejected(self):
        self.shell.write_bytes(self.source.replace(b"\n", b"\r\n"))
        self.git("add", ".")
        bad = self.git("write-tree").strip().decode()
        self.assertIn(b"CRLF", self.verify(bad, self.export(bad)).stderr)

    def test_byte_change_rejected(self):
        archive = self.export(self.original).replace(b"exit 99", b"exit 98")
        result = self.verify(self.original, archive)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"differs from Git blob", result.stderr)

    def test_storage_before_and_after_unpack(self):
        for before, after in [(10**8, 0), (0, 10**8)]:
            result = self.verify(self.original, self.export(self.original), before, after)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Insufficient Docker storage", result.stderr)
