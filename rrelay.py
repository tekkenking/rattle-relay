"""Read-only host checks for the Rattle Relay source checkout."""
import argparse
import json
import os
import platform
import shutil
from pathlib import Path

GIB = 1024 ** 3


def read(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def avx2(cpuinfo):
    flags = [line.partition(":")[2].split() for line in cpuinfo.splitlines()
             if line.partition(":")[0].strip() == "flags"]
    return all("avx2" in row for row in flags) if flags else None


def memory_gib():
    limits = []
    for path in ("/sys/fs/cgroup/memory.max",
                 "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        value = read(path).strip()
        if value.isdecimal():
            limits.append(int(value))
    for line in read("/proc/meminfo").splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[0] == "MemTotal:" and fields[1].isdecimal():
            return min([int(fields[1]) * 1024] + limits) / GIB
    return None


def diagnose(root, suite=False):
    checks = []

    def check(name, passed, hint):
        status = "unknown" if passed is None else ("pass" if passed else "fail")
        checks.append(dict(name=name, status=status, hint="" if passed else hint))

    check("checkout", all((root / p).is_file() for p in
          ("rattle/bootstrap.sh", "antt/Cargo.toml")) and (root / "x86-model").is_dir(),
          "Run from the repository root or supply --root PATH.")
    check("host", platform.system() == "Linux" and
          platform.machine().lower() in ("x86_64", "amd64"), "Use x86-64 Linux.")
    check("avx2", avx2(read("/proc/cpuinfo")), "Check AVX2 availability on the host or VM.")
    for tool, hint in [("gcc", "Install GCC."), ("bazel", "Install Bazelisk as bazel."),
                       ("bash", "Install Bash 4.4 or later."),
                       ("rustup", "Install rustup for the source build.")]:
        check(tool, bool(shutil.which(tool)), hint)
    ram = memory_gib()
    check("memory", None if ram is None else ram >= 32,
          f'Allow 32 GiB for bootstrap and tests. Detected GiB: {round(ram, 2) if ram is not None else "unknown"}.')
    try:
        disk = int(shutil.disk_usage(root).free / GIB)
    except OSError:
        disk = None
    minimum = 100 if suite else 10
    check("disk", None if disk is None else disk >= minimum,
          f"Allow at least {minimum} GiB free. Detected GiB: {disk}.")
    compiler = root / "rattle/build/rattle"
    present = compiler.is_file() and os.access(compiler, os.X_OK)
    if suite:
        check("compiler", present, "Build the compiler first. See rattle/README.md.")
    return dict(profile="suite" if suite else "source", checks=checks,
                compiler_present=present, verification="not_run",
                checks_passed=all(c["status"] == "pass" for c in checks))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rrelay")
    parser.add_argument("--version", action="version", version="rrelay 0.1.0.dev0")
    doctor = parser.add_subparsers(required=True).add_parser(
        "doctor", help="Inspect source checkout and host prerequisites")
    doctor.add_argument("--root", type=Path, default=Path.cwd(), help="Repository root")
    doctor.add_argument("--suite", action="store_true", help="Check full test prerequisites")
    doctor.add_argument("--json", action="store_true", help="Print a JSON report")
    args = parser.parse_args(argv)
    report = diagnose(args.root, args.suite)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for c in report["checks"]:
            print(f'{c["status"]:7} {c["name"]} {c["hint"]}'.rstrip())
        print("Compiler executable present:", report["compiler_present"])
        print("Environment checks only. No proofs ran. See rattle/README.md.")
    return 0 if report["checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
