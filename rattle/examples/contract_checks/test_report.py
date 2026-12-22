# SPDX-License-Identifier: Apache-2.0
"""Exercise the report boundary with a simulated compiler. No proof runs here."""

import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import report


REJECTION = """error: `main` has goals that its tactic doesn't prove
    goal returns, line 7 : ⟦result ≡ 7⟧ where result = 8
found 1 error
""".encode()


class ReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.commands = []
        self.fault = None

    def simulate(self, argv, **kwargs):
        self.commands.append(argv)
        if len(argv) == 1:
            code = 7 if Path(argv[0]).parent.name == "seven" else 70
            if self.fault == "exit":
                code = 0
            return subprocess.CompletedProcess(argv, code, b"", b"")
        stage = argv[1]
        path = Path(argv[argv.index("--output") + 1])
        self.assertEqual(argv[argv.index("--threads") + 1], "1")
        self.assertNotIn("--unproved", argv)
        self.assertNotIn("--axiom", argv)
        if stage == "logic":
            self.assertFalse(path.exists())
            path.mkdir()
            path = path / "libraries"
        if stage == "theorem" and path.parent.name == "eight":
            if self.fault == "timeout":
                raise subprocess.TimeoutExpired(argv, 1, stderr=REJECTION)
            if self.fault == "stray":
                path.touch()
            if self.fault != "accepted":
                code = -9 if self.fault == "killed" else 1
                msg = b"error: parse error" if self.fault == "parse" else REJECTION
                if self.fault == "wrong-goal":
                    msg = msg.replace(b"goal returns", b"goal different")
                if self.fault == "extra":
                    msg = b"error: unrelated\n" + msg
                return subprocess.CompletedProcess(argv, code, b"", msg)
        if self.fault != "missing-" + stage:
            path.write_bytes(b"test output")
        if stage == "verdict":
            self.assertIn("--no-fallback", argv)
            if self.fault == "axioms":
                Path(str(path) + ".axioms").touch()
            if self.fault != "unexecutable" and path.exists():
                path.chmod(0o700)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    def run_report(self, fault=None, system="Linux"):
        self.fault = fault
        self.commands.clear()
        compiler = self.root / "compiler"
        compiler.write_bytes(b"test compiler")
        manifest = self.root / "manifest"
        manifest.write_bytes(b"test logic")
        env = {"RATTLE": str(compiler), "LOGIC_HASHES": str(manifest),
               "TEST_UNDECLARED_OUTPUTS_DIR": str(self.root)}
        with (patch.dict(os.environ, env),
              patch.object(report.platform, "system", return_value=system),
              patch.object(report.platform, "machine", return_value="x86_64"),
              patch.object(subprocess, "run", side_effect=self.simulate),
              patch.object(report.sys, "stdout", io.TextIOWrapper(io.BytesIO())) as out):
            exit_code = report.main([str(self.root / "scratch"), "test", "lib"])
            raw = out.buffer.getvalue()
        self.assertEqual(raw, (self.root / "verification.json").read_bytes())
        data = json.loads(raw)
        self.assertEqual(exit_code, 0 if data["regression_passed"] else 1)
        return data

    def test_regression_and_proof_results_are_distinct(self):
        data = self.run_report()
        self.assertTrue(data["regression_passed"])
        self.assertEqual(data["inputs_sha256"], report.INPUTS)
        self.assertEqual(data["counts"], dict(passed=2, failed=1, unverified=0,
                                               unsupported=0, tool_error=0))
        seven, eight, debit = data["cases"]
        self.assertEqual([c["name"] for c in data["cases"]], ["seven", "eight", "debit"])
        self.assertEqual([s["stage"] for s in eight["steps"]], ["contracts", "theorem"])
        self.assertEqual(eight["steps"][-1]["stderr"], REJECTION.decode())
        self.assertEqual(len(debit["contracts"]), 2)
        for case, code in [(seven, 7), (debit, 70)]:
            self.assertEqual(case["steps"][-1]["exit"], code)
            self.assertEqual(case["verdict"], "passed")
            self.assertFalse(case["axioms_file_present"])
            self.assertEqual(len(case["steps"][-2]["output_sha256"]), 64)

    def test_only_the_expected_goal_is_a_valid_rejection(self):
        for fault in ("killed", "parse", "wrong-goal", "extra", "stray", "timeout", "accepted"):
            with self.subTest(fault=fault):
                data = self.run_report(fault)
                self.assertFalse(data["regression_passed"])
                self.assertFalse(data["cases"][1]["matched"])
                self.assertEqual(data["counts"]["failed"], 0)

    def test_missing_evidence_and_unexpected_axioms_prevent_execution(self):
        for fault in ("missing-contracts", "missing-theorem", "missing-typing",
                      "missing-verdict", "unexecutable", "axioms"):
            with self.subTest(fault=fault):
                data = self.run_report(fault)
                self.assertFalse(data["regression_passed"])
                self.assertFalse(any(len(cmd) == 1 for cmd in self.commands))
                self.assertEqual(data["counts"]["passed"], 0)

    def test_wrong_runtime_exit_fails_even_after_a_verdict(self):
        data = self.run_report("exit")
        self.assertFalse(data["regression_passed"])
        self.assertEqual(data["cases"][0]["steps"][-1]["exit"], 0)

    def test_missing_compiler_is_a_setup_error(self):
        with patch.object(self, "simulate", side_effect=FileNotFoundError("no compiler")):
            data = self.run_report()
        self.assertEqual(data["setup_status"], "tool_error")
        self.assertEqual(data["counts"]["unverified"], 3)
        self.assertFalse(data["regression_passed"])

    def test_missing_checked_logic_prevents_all_cases(self):
        data = self.run_report("missing-logic")
        self.assertFalse(data["regression_passed"])
        self.assertEqual(data["counts"]["unverified"], 3)
        self.assertEqual(len(self.commands), 1)

    def test_changed_input_stops_before_logic(self):
        with patch.dict(report.INPUTS, {"eight.rt": "wrong"}):
            data = self.run_report()
        self.assertFalse(data["regression_passed"])
        self.assertIn("eight.rt", data["error"])
        self.assertEqual(self.commands, [])

    def test_unsupported_host_never_runs_a_compiler(self):
        data = self.run_report(system="Darwin")
        self.assertFalse(data["regression_passed"])
        self.assertEqual(data["counts"]["unsupported"], 3)
        self.assertEqual(self.commands, [])


if __name__ == "__main__":
    unittest.main()
