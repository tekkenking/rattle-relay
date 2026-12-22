# SPDX-License-Identifier: Apache-2.0
"""Run the three reviewed contract examples with the inputs from logic_test."""

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile


# Changing a fixture or tactic requires reviewing its expected result again.
INPUTS = {
    "Lib.antt": "31adee7fe11ce58798586b5508951403d192663e6e832139ec6025833bd39700",
    "seven.rt": "7536fa08f4ee556cc334059bf4bd2fc53b5ca4017d80a394aca1b23e61d7cb40",
    "eight.rt": "b77752f2ff4d76087d865c333685526b367d3a99864b028aec669aed4236b18e",
    "debit.rt": "03b164bb60ad0dcf973bf248982e44eb9b85e5240fd50f9ea365433be5ee3763",
}
CASES = {"seven": 7, "eight": None, "debit": 70}
VERDICTS = ("passed", "failed", "unverified", "unsupported", "tool_error")


class EvidenceError(Exception):
    """A command or its outputs did not establish the requested result."""


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def execute(steps, name, command, timeout=900):
    step = {"stage": name, "argv": list(map(str, command)), "exit": None}
    steps.append(step)
    try:
        result = subprocess.run(step["argv"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        step["timed_out"] = True
        step["stdout"] = (exc.stdout or b"").decode("utf-8", "replace")
        step["stderr"] = (exc.stderr or b"").decode("utf-8", "replace")
        raise EvidenceError(f"{name} timed out after {timeout}s") from exc
    step.update(exit=result.returncode, stdout=result.stdout.decode("utf-8", "replace"),
                stderr=result.stderr.decode("utf-8", "replace"))
    return step


def require_output(step, path):
    if step["exit"] != 0:
        raise EvidenceError(f"{step['stage']} exited with {step['exit']}")
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise EvidenceError(f"Missing or empty {path.name}")
    step["output_sha256"] = digest(path)


def expected_rejection(step, theorem, verdict):
    message = step["stderr"]
    return (
        step["exit"] == 1
        and not os.path.lexists(theorem) and not os.path.lexists(verdict)
        and re.findall(r"^error: .*", message, re.M)
        == ["error: `main` has goals that its tactic doesn't prove"]
        and re.findall(r"^ +goal (.*)$", message, re.M)
        == ["returns, line 7 : ⟦result ≡ 7⟧ where result = 8"]
        and message.rstrip().endswith("\nfound 1 error")
    )


def check_case(case, work, common):
    name = case["name"]
    steps = case["steps"]
    folder = work / name
    folder.mkdir()
    source = work / (name + ".rt")
    contracts = folder / "app.contracts"
    theorem = folder / "app.theorem"
    typing = folder / "app.typing"
    verdict = folder / "app.verdict"

    def compile_step(stage, output, *args):
        return execute(steps, stage, [common[0], stage, *common[1:], "--output", output, *args])

    require_output(compile_step("contracts", contracts, source), contracts)
    proof = compile_step("theorem", theorem, "--contracts", contracts,
                         "--antt", f"Lib.antt={work / 'Lib.antt'}", source)
    if case["expected_exit"] is None:
        if expected_rejection(proof, theorem, verdict):
            case.update(verdict="failed", matched=True, reason="main returned 8 instead of 7")
        elif proof["exit"] == 0:
            case["reason"] = "Unexpected theorem acceptance"
        else:
            raise EvidenceError("Missing or unexpected return-goal rejection")
        return
    require_output(proof, theorem)
    require_output(compile_step("typing", typing, theorem), typing)
    require_output(compile_step("verdict", verdict, "--no-fallback", typing), verdict)
    case["axioms_file_present"] = os.path.lexists(str(verdict) + ".axioms")
    if case["axioms_file_present"]:
        case["reason"] = "Unexpected axiom file"
        return
    if not os.access(verdict, os.X_OK):
        raise EvidenceError("Verdict did not produce an executable")
    case["verdict"] = "passed"
    native = execute(steps, "native", [verdict], timeout=10)
    case["matched"] = native["exit"] == case["expected_exit"]
    if not case["matched"]:
        case["reason"] = "Native exit differs from the expected value"


def run_suite(report, work, libraries):
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        for case in report["cases"]:
            case["verdict"] = "unsupported"
        report.update(setup_status="unsupported", error="Requires x86-64 Linux")
        return
    compiler = Path(os.environ["RATTLE"]).absolute()
    manifest = Path(os.environ["LOGIC_HASHES"])
    report["compiler_sha256"] = digest(compiler)
    report["logic_manifest_sha256"] = digest(manifest)
    if not libraries or len(libraries) % 2 or not manifest.stat().st_size:
        raise EvidenceError("Missing logic inputs")
    for filename, expected in INPUTS.items():
        source = Path(__file__).with_name(filename).read_bytes()
        actual = hashlib.sha256(source).hexdigest()
        report["inputs_sha256"][filename] = actual
        if expected != actual:
            raise EvidenceError(f"Review changed input {filename} before running")
        (work / filename).write_bytes(source)
    for case in report["cases"]:
        text = (work / (case["name"] + ".rt")).read_text(encoding="utf-8")
        case["contracts"] = [line.strip() for line in text.splitlines()
                             if line.lstrip().startswith("ensures ")]
    common = [compiler, "--crate-name", "app", "--threads", "1", "--logic-hashes", manifest]
    for name, folder in zip(libraries[::2], libraries[1::2]):
        common.extend(["--logic", f"{name}={folder}"])
    checked = work / "checked"
    step = execute(report["setup"], "logic",
                   [compiler, "logic", *common[1:], "--output", checked], timeout=5400)
    require_output(step, checked / "libraries")
    report["setup_status"] = "passed"
    common.extend(["--checked-logic", checked])
    for case in report["cases"]:
        try:
            check_case(case, work, common)
        except (OSError, EvidenceError) as exc:
            case.update(verdict="tool_error", reason=str(exc))


def main(args):
    report = {
        "schema_version": 1, "target": "x86_64-linux",
        "source_commit_declared": os.getenv("RRELAY_SOURCE_COMMIT"),
        "inputs_sha256": {}, "setup": [],
        "scope": "Whole-program verdicts for seven and debit. Theorem rejection for eight.",
        "checker": "AnTT embedded in the identified Rattle binary",
        "independent_recheck": False,
        "reporter_sha256": digest(Path(__file__)),
        "assumptions": ["Rattle front end and driver", "AnTT and its cache", "bootstrap",
                        "build inputs and manifest", "Linux x86-64 machine model", "runtime resources"],
        "extra_axioms_requested": False,
        "cache": "Fresh logic shared within this run. Fresh program outputs per case.",
        "cases": [
            {"name": name, "expected_exit": code, "expected": "reject" if code is None else "accept",
             "verdict": "unverified", "matched": False, "steps": []}
            for name, code in CASES.items()
        ],
    }
    try:
        if not args:
            raise EvidenceError("Missing test scratch directory")
        root = Path(args[0])
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            run_suite(report, Path(tmp).absolute(), args[1:])
    except (KeyError, OSError, EvidenceError) as exc:
        report.update(error=str(exc), setup_status="tool_error")
    report["counts"] = {
        verdict: sum(case["verdict"] == verdict for case in report["cases"])
        for verdict in VERDICTS
    }
    report["regression_passed"] = "error" not in report and all(
        case["matched"] for case in report["cases"])
    result = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if os.getenv("TEST_UNDECLARED_OUTPUTS_DIR"):
        path = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / "verification.json"
        path.write_text(result, encoding="utf-8")
    sys.stdout.buffer.write(result.encode("utf-8"))
    return 0 if report["regression_passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
