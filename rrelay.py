"""Rattle Relay environment diagnostics and opt-in Docker source builds."""
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

GIB = 1024 ** 3
IMAGE = "rrelay-dev:0.1.0-dev1"


def read(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def output(*args, timeout=6, stdin=None):
    try:
        result = subprocess.run(args, input=stdin, text=True, capture_output=True,
                                timeout=timeout, errors="replace", check=False)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def number(text):
    return int(text) if text and text.isdecimal() else None


def gib(value):
    return value / GIB if value is not None else None


def minimum(*values):
    return min((v for v in values if v is not None), default=None)


def avx2(cpuinfo):
    flags = [line.partition(":")[2].split() for line in cpuinfo.splitlines()
             if line.partition(":")[0].strip() == "flags"]
    return all("avx2" in row for row in flags) if flags else None


def linux():
    mem = {k: int(v) * 1024 for k, v in
           re.findall(r"^(\w+):\s+(\d+) kB", read("/proc/meminfo"), re.M)}
    def cg(name):
        return read("/sys/fs/cgroup/" + name).strip()
    limit = minimum(number(cg("memory.max")), number(cg("memory/memory.limit_in_bytes")))
    if limit and limit >= 2 ** 60:
        limit = None
    used = number(cg("memory.current")) or number(cg("memory/memory.usage_in_bytes"))
    free = max(0, limit - used) if limit is not None and used is not None else None
    quota = cg("cpu.max").split()
    if len(quota) != 2:
        quota = [cg("cpu/cpu.cfs_quota_us"), cg("cpu/cpu.cfs_period_us")]
    q, period = map(number, quota)
    try:
        affinity = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        affinity = os.cpu_count()
    return dict(physical_gib=gib(mem.get("MemTotal")), limit_gib=gib(limit),
                available_gib=gib(minimum(mem.get("MemAvailable"), free)),
                swap_gib=gib(minimum(mem.get("SwapTotal"), number(cg("memory.swap.max")))),
                cpus=minimum(affinity, q / period if q and period else None),
                avx2=avx2(read("/proc/cpuinfo")),
                wsl="microsoft" in platform.release().lower() or bool(os.getenv("WSL_DISTRO_NAME")))


def mac():
    def sysctl(key):
        return output("sysctl", "-n", key)
    arm = sysctl("hw.optional.arm64") == "1" or platform.machine() == "arm64"
    flag = sysctl("hw.optional.avx2_0")
    features = sysctl("machdep.cpu.leaf7_features") or ""
    usage = sysctl("vm.swapusage") or ""
    swap = {key: float(value) * 1024 ** ("KMGT".index(unit) - 2)
            for key, value, unit in re.findall(
                r"\b(total|used|free)\s*=\s*(\d+(?:\.\d+)?)([KMGT])\b", usage)}
    return dict(arch="arm64" if arm else platform.machine(), apple_silicon=arm,
                cpus=number(sysctl("hw.logicalcpu")) or os.cpu_count(),
                physical_gib=gib(number(sysctl("hw.memsize"))),
                swap_gib=swap.get("total"), swap_used_gib=swap.get("used"),
                swap_free_gib=swap.get("free"),
                memory_pressure_level=number(sysctl("kern.memorystatus_vm_pressure_level")),
                avx2=False if arm else (flag == "1" if flag in ("0", "1") else
                                         ("AVX2" in features.upper() if features else None)))


def paging_counters():
    """Cumulative swap bytes in and out on the local machine, never the Docker guest."""
    system = platform.system()
    if system == "Darwin":
        raw = output("vm_stat") or ""
        size = re.search(r"page size of (\d+) bytes", raw)
        if not size:
            return None
        page = int(size[1])
        values = re.findall(r"^Swap(ins|outs):\s+(\d+)\.?$", raw, re.M)
        keys = ("ins", "outs")
    elif system == "Linux":
        try:
            page = os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, AttributeError):
            return None
        values = re.findall(r"^(pswpin|pswpout) +(\d+)$", read("/proc/vmstat"), re.M)
        keys = ("pswpin", "pswpout")
    else:
        return None
    counters = dict(values)
    if page <= 0 or not all(key in counters for key in keys):
        return None
    return tuple(int(counters[key]) * page for key in keys)


def sample_paging(seconds):
    sample = dict(swap_sample_seconds=None, swap_in_bytes=None, swap_out_bytes=None)
    before = paging_counters()
    if before is None:
        return sample
    started = time.monotonic()
    time.sleep(seconds)
    after = paging_counters()
    if after is not None and all(b >= a for a, b in zip(before, after)):
        sample.update(swap_sample_seconds=round(time.monotonic() - started, 3),
                      swap_in_bytes=after[0] - before[0], swap_out_bytes=after[1] - before[1])
    return sample


def windows():
    import ctypes
    from ctypes import wintypes

    class Memory(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
            (key, ctypes.c_ulonglong) for key in
            ("total", "free", "commit", "commit_free", "virtual", "virtual_free", "extended")]
    info = Memory()
    info.length = ctypes.sizeof(info)
    result = dict(cpus=os.cpu_count(), wsl_cli=bool(shutil.which("wsl.exe")))
    try:
        kernel = ctypes.windll.kernel32
        if kernel.GlobalMemoryStatusEx(ctypes.byref(info)):
            result.update(physical_gib=gib(info.total), available_gib=gib(info.free),
                          commit_limit_gib=gib(info.commit))
        result["avx2"] = bool(kernel.IsProcessorFeaturePresent(40))
    except (AttributeError, OSError):
        pass
    pages = output("powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                   "(Get-CimInstance Win32_PageFileUsage -ErrorAction Stop | "
                   "Measure-Object AllocatedBaseSize -Sum).Sum")
    size = number(pages)
    result["swap_gib"] = size / 1024 if size is not None else None
    return result


def hardware(root):
    system = platform.system()
    data = dict(os=system, arch=platform.machine(), cpus=os.cpu_count())
    data.update({"Linux": linux, "Darwin": mac, "Windows": windows}.get(system, dict)())
    data["memory_gib"] = minimum(data.get("physical_gib"), data.get("limit_gib"))
    try:
        data["disk_gib"] = gib(shutil.disk_usage(root).free)
    except OSError:
        data["disk_gib"] = None
    return data


def executable(path):
    return path.is_file() and os.access(path, os.X_OK)


# Advisory checkout diagnostics. The build consumes a separately checked Git tree.
def checkout_eol(root):
    try:
        rows = subprocess.check_output(
            ["git", "-C", str(root), "ls-files", "--eol", "-z", "--", "*.sh", "*.bash"],
            timeout=20, stderr=subprocess.DEVNULL).split(b"\0")
    except (OSError, subprocess.SubprocessError):
        return None
    rows = [r.split(b"\t", 1)[0].split() for r in rows if r]
    return dict(tracked=len(rows),
                index_crlf=sum(r[0] in (b"i/crlf", b"i/mixed") for r in rows),
                working_crlf=sum(r[1] in (b"w/crlf", b"w/mixed") for r in rows))


# These are operational budgets, not measured peak usage.
SOURCE_GIB = 10
RESERVE_GIB = 5
BUILD_GIB = SOURCE_GIB + RESERVE_GIB
STORAGE_HINT = ("Inspect docker system df -v and docker ps -a --size. On Colima check "
                "colima ssh -- df -h /mnt/lima-colima. Review retained builds before removing anything.")


def storage_preflight(image):
    # Probe the same image, user and writable layer as the build. No bind mount.
    script = ("import os,shutil,json; s=os.statvfs('.'); "
              "print(json.dumps([shutil.disk_usage('.').free, s.f_favail if s.f_files else None]))")
    raw = output("docker", "run", "--rm", "--pull=never", "--platform=linux/amd64",
                 "--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                 "--entrypoint", "python3", image, "-I", "-c", script, timeout=30)
    try:
        free, inodes = json.loads(raw or "null")
        if type(free) is not int or free < 0 or (inodes is not None and type(inodes) is not int):
            raise ValueError
    except (TypeError, ValueError):
        print("Docker writable storage unknown. " + STORAGE_HINT, file=sys.stderr)
        return 3
    print(f"Docker writable layer: {free / GIB:.2f} GiB free, {inodes} free inodes.")
    if free < BUILD_GIB * GIB or (inodes is not None and inodes < 1):
        print(f"Insufficient Docker storage. Allow {BUILD_GIB} GiB before extraction. "
              + STORAGE_HINT, file=sys.stderr)
        return 1
    if free < 2 * BUILD_GIB * GIB:
        print("Warning: limited Docker headroom. " + STORAGE_HINT, file=sys.stderr)
    return 0


def archive_command(root, rev):
    # git archive otherwise honours the caller's autocrlf setting, even for HEAD.
    return ["git", "-C", str(root), "-c", "core.autocrlf=false", "-c", "core.eol=lf",
            "archive", "--format=tar", rev]


# Runs with isolated Python in a fresh image, before any repository script.
# stdin is the NUL-separated ls-tree manifest followed by the binary Git tar.
VERIFY_TREE = r"""
import hashlib, os, shutil, stat, subprocess, sys

def require(ok, message):
    if not ok:
        sys.exit(message)

def storage(gib, count):
    disk = shutil.disk_usage(".").free
    fs = os.statvfs(".")
    print(f"Docker storage: {disk / 2**30:.2f} GiB free, {gib} GiB required", flush=True)
    require(disk >= gib * 2**30, "Insufficient Docker storage. Check docker system df -v.")
    require(not fs.f_files or fs.f_favail >= count, "Insufficient Docker inodes.")

remaining = int(os.environ["MANIFEST_SIZE"])
manifest = bytearray()
while remaining:
    chunk = os.read(0, min(remaining, 1024*1024))
    require(chunk, "Incomplete Git manifest")
    manifest.extend(chunk)
    remaining -= len(chunk)
entries = bytes(manifest).split(b"\0")
require(entries.pop() == b"" and entries, "Invalid Git manifest")
storage(int(os.environ["BEFORE_GIB"]), len(entries))
subprocess.run(["tar", "-xf", "-"], check=True)
scripts = 0
expected = set()
for entry in entries:
    header, path = entry.split(b"\t", 1)
    mode, kind, oid = header.split()
    require(kind == b"blob" and mode in (b"100644", b"100755", b"120000"),
            f"Unsupported Git mode for {path!r}")
    expected.add(path)
    meta = os.lstat(path)
    if mode == b"120000":
        require(stat.S_ISLNK(meta.st_mode), f"Expected symlink {path!r}")
        content = os.readlink(path)
    else:
        require(stat.S_ISREG(meta.st_mode), f"Expected regular file {path!r}")
        require(bool(meta.st_mode & 0o100) == (mode == b"100755"), f"Mode mismatch {path!r}")
        with open(path, "rb") as stream:
            content = stream.read()
        if path.endswith((b".sh", b".bash")):
            require(b"\r\n" not in content and not content.endswith(b"\r"),
                    f"CRLF or trailing CR in {path!r}. Inspect committed bytes and Git attributes.")
            scripts += 1
    digest = hashlib.new("sha1" if len(oid) == 40 else "sha256")
    digest.update(b"blob %d\0" % len(content))
    digest.update(content)
    require(digest.hexdigest().encode() == oid, f"Export differs from Git blob {path!r}")
for folder, dirs, names in os.walk(b"."):
    for name in names + [d for d in dirs if os.path.islink(os.path.join(folder, d))]:
        path = os.path.relpath(os.path.join(folder, name), b".")
        require(path in expected, f"Unexpected path {path!r}")
require(b"rattle/bootstrap.sh" in expected and not os.path.islink("rattle/bootstrap.sh"),
        "Missing regular rattle/bootstrap.sh")
storage(int(os.environ["AFTER_GIB"]), 1)
print(f"Source preflight passed for {len(entries)} Git entries and {scripts} shell scripts.")
"""


def stream_source(root, rev, manifest, cid):
    with subprocess.Popen(["docker", "start", "-ai", cid], stdin=subprocess.PIPE) as client:
        try:
            client.stdin.write(manifest)
            client.stdin.flush()
            rc = subprocess.call(archive_command(root, rev), stdout=client.stdin)
            client.stdin.close()
        except BrokenPipeError:
            return 1
        return rc or client.wait()


def rust_channel(root):
    # The pinned Docker image includes Python 3.12. Host-only doctor still supports 3.10.
    try:
        import tomllib
        config = tomllib.loads(read(root / "antt/rust-toolchain.toml"))
        channel = config["toolchain"]["channel"]
    except (ImportError, ValueError, TypeError, KeyError):
        return None
    return channel if isinstance(channel, str) and re.fullmatch(r"nightly-\d{4}-\d{2}-\d{2}", channel) else None


def guest_toolchain(root, check):
    """Probe the local image offline, from its own working directory."""
    info = {}
    hint = "Check the checkout pin and rebuild the development image with rrelay setup --source."

    def version(name, command, pattern, minimum=None):
        raw = output(*command, timeout=3)
        match = re.match(pattern, raw or "")
        info[name] = match[1] if match else None
        ok = None
        if match:
            ok = minimum is None or tuple(map(int, match[1].split(".")[:2])) >= minimum
        check(name + "_version", ok, hint, "unsupported")

    version("bash", ["bash", "--version"], r"GNU bash, version (\d+\.\d+(?:\.\d+)?)", (4, 4))
    version("coreutils", ["realpath", "--version"], r"realpath \(GNU coreutils\) (\d+\.\d+)", (8, 31))
    version("gcc", ["gcc", "-dumpfullversion"], r"(\d+\.\d+(?:\.\d+)?)$")
    for tool in ("rustc", "cargo"):
        version(tool, [tool, "--version"], tool + r" (\d+\.\d+\.\d+[^\s]*)")

    pin = rust_channel(root)
    active = output("rustup", "show", "active-toolchain", timeout=3)
    selected = active.split()[0] if active else None
    info.update(rust_channel=pin, active_toolchain=selected)
    expected = f"{pin}-x86_64-unknown-linux-gnu"
    check("rust_channel", selected == expected if pin and selected else None, hint, "unsupported")
    targets = output("rustup", "target", "list", "--installed", timeout=3)
    info["rust_targets"] = targets.splitlines() if targets else None
    check("musl_target", "x86_64-unknown-linux-musl" in targets.splitlines() if targets else None,
          hint, "unsupported")
    return info


def diagnose(root, suite=False, sample_seconds=None):
    sample = sample_paging(sample_seconds) if sample_seconds else None
    guest = os.environ.get("RRELAY_GUEST_CHECK") == "1" and root == Path("/src")
    data = hardware(Path.cwd() if guest else root)
    checks = []

    def check(name, ok, hint, failure="missing", required=True):
        status = "unknown" if ok is None else ("pass" if ok else failure)
        checks.append(dict(name=name, status=status, required=required,
                           hint="" if ok else hint))

    check("checkout", all((root / p).is_file() for p in
          ("rattle/bootstrap.sh", "antt/Cargo.toml")) and (root / "x86-model").is_dir(),
          "Run at the repository root or pass --root PATH.")
    check("host", data["os"] == "Linux" and data["arch"].lower() in ("x86_64", "amd64"),
          "Use x86-64 Linux, WSL2 or a Linux container with AVX2.", "unsupported")
    check("avx2", data.get("avx2"), "Check AVX2 exposure inside the Linux guest.", "unsupported")
    for tool, hint in [("gcc", "Install GCC."), ("bazel", "Install Bazelisk as bazel."),
                       ("bash", "Install Bash 4.4 or later."), ("rustup", "Install rustup."),
                       ("cargo", "Install Cargo with rustup."), ("rustc", "Install the pinned Rust toolchain.")]:
        check(tool, bool(shutil.which(tool)), hint)
    toolchain = guest_toolchain(root, check) if guest else None
    ram = data.get("memory_gib")
    check("memory", None if ram is None else ram >= 32,
          "Below or unable to confirm the 32 GiB recommendation. Measure a limited build first.",
          "warning" if ram is not None and ram >= 16 and not suite else "insufficient")
    disk = data["disk_gib"]
    data["disk_scope"] = "docker" if guest else "checkout"
    minimum_disk = 100 if suite else BUILD_GIB if guest else SOURCE_GIB
    check("disk", None if disk is None else disk >= minimum_disk,
          f"Check free space on the build volume ({minimum_disk} GiB budget).", "insufficient")
    if guest and disk is not None and not suite and minimum_disk <= disk < 2 * BUILD_GIB:
        check("headroom", False, STORAGE_HINT, "warning", False)
    if not guest and checks[0]["status"] == "pass":
        eol = checkout_eol(root)
        if eol:
            data["shell_eol"] = eol
            check("shell_index", not eol["index_crlf"], "Inspect git ls-files --eol before building.",
                  "unsupported")
            check("shell_checkout", not eol["working_crlf"],
                  "CRLF checkout. Use a separate clean checkout for native scripts. Docker validates HEAD.",
                  "warning", False)
    if data["os"] == "Darwin":
        pressure = data.get("memory_pressure_level")
        check("memory_pressure", None if pressure is None else pressure == 1,
              "Check macOS memory pressure in Activity Monitor before a long build.", "warning", False)
    if sample is not None:
        data.update(sample)
        written = data["swap_out_bytes"]
        check("swap_activity", None if written is None else written == 0,
              "Host swap writes observed. Check sustained paging before starting a build."
              if written else "Host paging counters unavailable or reset.", "warning", False)
    swap = data.get("swap_gib")
    check("swap", None if swap is None else swap > 0,
          "Check swap and monitor memory pressure during bootstrap.", "warning", False)
    compiler = executable(root / "rattle/build/rattle")
    checker = executable(root / "rattle/build/cargo/release/antt") or bool(shutil.which("antt"))
    check("compiler", compiler, "Build rattle/build/rattle from source.", required=suite)
    check("antt", checker, "Build AnTT or run the bootstrap. Presence does not validate proofs.",
          required=suite)
    ready = all(not c["required"] or c["status"] == "pass" for c in checks)
    return dict(profile="suite" if suite else "source", checks=checks, hardware=data, toolchain=toolchain,
                compiler_present=compiler, checker_present=checker, verification="not_run",
                checks_passed=ready)


def engine():
    if not shutil.which("docker"):
        return dict(status="missing", hint="Install a Docker CLI and start a Linux engine.")
    context = output("docker", "context", "show") or ""
    raw = output("docker", "info", "--format",
                 "{{.OSType}}|{{.OperatingSystem}}|{{.Name}}|{{.NCPU}}|{{.MemTotal}}|{{.ServerVersion}}")
    if not raw or len(raw.split("|")) != 6:
        return dict(status="unknown", hint="Check docker info, daemon access and the active context.")
    system, osname, name, cores, ram, version = raw.split("|")
    identity = (context + " " + name + " " + osname).lower()
    provider = ("Colima" if "colima" in identity else
                "Docker Desktop" if "desktop" in identity else "Docker Engine")
    result = dict(provider=provider, version=version, cpus=number(cores),
                  memory_gib=gib(number(ram)), status="pass", hint="")
    if system.lower() != "linux":
        result.update(status="unsupported", hint="Switch Docker to Linux containers.")
    return result


def container(root, suite):
    info = engine()
    if info["status"] != "pass":
        return info
    image_id = output("docker", "image", "inspect", "--format", "{{.Id}}", IMAGE)
    if not image_id:
        info.update(status="missing", hint="Build the local development image with rrelay setup --source.")
        return info
    if not all((root / p).is_file() for p in ("rattle/bootstrap.sh", "antt/Cargo.toml")) or not root.is_dir() or "," in str(root.resolve()):
        info.update(status="unknown", hint="Choose an existing checkout without commas in its path.")
        return info
    cmd = ["docker", "run", "--rm", "--pull=never", "--network=none",
           "--platform=linux/amd64", "-e", "RRELAY_GUEST_CHECK=1", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
           "--mount", f"type=bind,src={root.resolve()},dst=/src,readonly",
           "-i", "--entrypoint", "python3", image_id, "-I", "-",
           "doctor", "--host", "--root", "/src", "--json"]
    if suite:
        cmd.append("--suite")
    try:
        result = subprocess.run(cmd, input=read(__file__), capture_output=True,
                                text=True, timeout=30, errors="replace")
        guest = json.loads(result.stdout)
        if (result.returncode not in (0, 1, 3) or not isinstance(guest, dict)
                or not isinstance(guest.get("checks"), list) or len(guest["checks"]) < 3
                or not all(isinstance(c, dict) and {"name", "status", "hint", "required"} <= c.keys()
                           for c in guest["checks"])
                or not {"hardware", "compiler_present", "checker_present", "profile"} <= guest.keys()
                or verdict(guest) != result.returncode
                or guest.get("selected") != "host" or guest.get("verification") != "not_run"
                or guest.get("checks_passed") is not (result.returncode == 0)):
            raise ValueError
        info["report"] = guest
    except (OSError, ValueError, subprocess.TimeoutExpired):
        info.update(status="unknown", hint="Inspect the image, file sharing and Docker bind mount. Retry --docker.")
    return info


def verdict(report):
    required = {c["status"] for c in report["checks"] if c["required"]}
    if required - {"pass", "warning", "unknown"}:
        return 1
    return 0 if required == {"pass"} else 3


def inspect(args):
    host = diagnose(args.root, args.suite, args.sample_seconds)
    docker = None
    chosen, selected, code = host, "host", verdict(host)
    if args.docker or (not args.host and code and host["checks"][0]["status"] == "pass"):
        docker = container(args.root, args.suite)
        guest = docker.get("report")
        other = verdict(guest) if guest else (3 if docker["status"] == "unknown" else 1)
        if args.docker or (guest and (other == 0 or (other == 3 and code == 1)
                                     or (code == 1 and host["checks"][1]["status"] == "unsupported"
                                         and guest["checks"][1]["status"] == "pass"))):
            chosen, selected, code = guest, "docker", other
    if chosen is None:
        chosen = dict(checks=[dict(name="docker", status=docker["status"], hint=docker["hint"],
                                   required=True)], checks_passed=False, compiler_present=None,
                      checker_present=None, hardware={}, profile=host["profile"], verification="not_run")
    report = dict(chosen, selected=selected, exit_code=code)
    if docker is not None:
        report.update(host=host, docker=docker)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        if not args.docker:
            show("Host", host)
        elif args.sample_seconds:
            h = host["hardware"]
            print("Host paging:", " ".join(f"{k}={h[k]}" for k in
                  ("swap_sample_seconds", "swap_in_bytes", "swap_out_bytes", "memory_pressure_level")
                  if k in h))
            for check in host["checks"]:
                if check["name"] in ("swap_activity", "memory_pressure") and check["hint"]:
                    print(check["status"], check["hint"])
        if docker:
            print("Docker:", docker.get("provider", ""), docker.get("version", ""),
                  docker["status"], docker["hint"], "CPUs:", docker.get("cpus"),
                  "engine GiB:", docker.get("memory_gib"))
            if docker.get("report"):
                show("Container", docker["report"])
        print("Selected:", selected, "| Exit:", code, "| Environment only. No proofs ran.")
    return code


def show(label, report):
    print(label, " ".join(f"{k}={round(v, 2) if isinstance(v, float) else v}"
                          for k, v in report["hardware"].items()))
    if report.get("toolchain"):
        print("Toolchain", " ".join(f"{k}={v}" for k, v in report["toolchain"].items()))
    for c in report["checks"]:
        print(f'{c["status"]:12} {c["name"]} {c["hint"]}'.rstrip(),
              "" if c["required"] else "(informational)")


# Run inside the isolated container so monitoring survives a detached Docker client.
# The command and its children have their own process group. No Docker socket is mounted.
BOOTSTRAP_MONITOR = r"""
import json, os, signal, subprocess, sys, time
from pathlib import Path

cgroup = Path("/sys/fs/cgroup")
reserve = int(sys.argv[1])
command = sys.argv[2:]

def counter(name, key=None):
    try:
        text = (cgroup / name).read_text()
        if key:
            text = dict(line.split() for line in text.splitlines())[key]
        return int(text)
    except (OSError, KeyError, ValueError):
        return None

def storage():
    fs = os.statvfs(".")
    return fs.f_bavail * fs.f_frsize, fs.f_favail if fs.f_files else None

def monitor(command, reserve, interval=5):
    start = time.monotonic()
    next_report = start
    child = None
    try:
        while True:
            now = time.monotonic()
            try:
                free, inodes = storage()
            except OSError as error:
                sys.exit(f"Bootstrap storage unknown: {error}")
            killed = counter("memory.events", "oom_kill")
            low = free < reserve or (inodes is not None and inodes < 1)
            done = child is not None and child.poll() is not None
            if now >= next_report or low or killed or done:
                print(json.dumps(dict(
                    event="bootstrap_resources", elapsed_s=round(now - start, 2),
                    free_bytes=free, free_inodes=inodes,
                    memory_bytes=counter("memory.current"),
                    memory_peak_bytes=counter("memory.peak"),
                    swap_bytes=counter("memory.swap.current"),
                    cpu_usage_usec=counter("cpu.stat", "usage_usec"), oom_kill=killed,
                )), file=sys.stderr, flush=True)
                next_report = now + 60
            if low:
                sys.exit(f"Insufficient bootstrap storage: reserve {reserve} bytes and one free inode.")
            if killed:
                sys.exit("Bootstrap cgroup recorded an OOM kill.")
            if done:
                return child.returncode if child.returncode >= 0 else 128 - child.returncode
            if child is None:
                child = subprocess.Popen(command, start_new_session=True)
            try:
                child.wait(timeout=interval)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
            except ProcessLookupError:
                pass

def stop(signum, frame):
    sys.exit(128 + signum)

signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
"""


BOOTSTRAP_RUNNER = BOOTSTRAP_MONITOR + """
result = monitor(command, reserve)
if result:
    sys.exit(result)
if not Path("build/rattle").is_file() or not os.access("build/rattle", os.X_OK):
    sys.exit("Bootstrap produced no executable compiler.")
"""


BUILD_SCRIPT = """
set -euo pipefail
mkdir work
cd work
python3 -I -c "$VERIFY_TREE"
if [ "$CHECK_ONLY" = 1 ]; then exit 0; fi
grep -qw avx2 /proc/cpuinfo || { echo 'AVX2 unavailable in guest' >&2; exit 1; }
export CARGO_BUILD_JOBS=$JOBS
cores=$(python3 -c 'import os
print(",".join(map(str, sorted(os.sched_getaffinity(0))[:int(os.environ["JOBS"])])))')
cd rattle
exec python3 -I -c "$BOOTSTRAP_MONITOR" "$RESERVE_BYTES" taskset -c "$cores" bash bootstrap.sh
"""


def setup(root):
    recipe = root / "Dockerfile"
    if not recipe.is_file():
        print("Run setup from the Rattle Relay checkout.", file=sys.stderr)
        return 1
    with recipe.open("rb") as source:
        return subprocess.call(["docker", "build", "--platform=linux/amd64", "-t", IMAGE, "-"],
                               stdin=source)


def build(root, jobs, memory, check_only=False):
    rev = output("git", "-C", str(root), "rev-parse", "--verify", "HEAD")
    if not rev or output("git", "-C", str(root), "status", "--porcelain", "-uno") != "":
        print("Use a clean Git checkout. Only committed files are built.", file=sys.stderr)
        return 1
    image = output("docker", "image", "inspect", "--format", "{{.Id}}", IMAGE)
    if not image:
        print("Run rrelay setup --source first.", file=sys.stderr)
        return 1
    code = storage_preflight(image)
    if code:
        return code
    try:
        manifest = subprocess.check_output(["git", "-C", str(root), "ls-tree", "-rz", rev])
    except subprocess.CalledProcessError:
        return 1
    if not manifest:
        print("No tracked source files.", file=sys.stderr)
        return 1
    eol = checkout_eol(root)
    if eol and eol["working_crlf"]:
        print(f"Warning: {eol['working_crlf']} CRLF shell checkouts. Verifying committed bytes instead.")
    cmd = ["docker", "create", "--pull=never", "--platform=linux/amd64",
           "--cap-drop=ALL", "--security-opt=no-new-privileges", "-i",
           "--cpus", str(jobs), "-e", f"JOBS={jobs}"]
    if memory:
        cmd.extend(["--memory", f"{memory}g"])
    cmd.extend(["-e", f"MANIFEST_SIZE={len(manifest)}", "-e", f"VERIFY_TREE={VERIFY_TREE}",
                "-e", f"BEFORE_GIB={BUILD_GIB}", "-e", f"AFTER_GIB={SOURCE_GIB}",
                "-e", f"CHECK_ONLY={int(check_only)}"])
    if check_only:
        cmd.extend(["--rm", "--network=none"])
    else:
        cmd.extend(["-e", f"BOOTSTRAP_MONITOR={BOOTSTRAP_RUNNER}", "-e", f"RESERVE_BYTES={RESERVE_GIB * GIB}"])
    cid = output(*cmd, image, "bash", "-c", BUILD_SCRIPT, timeout=30)
    if not cid or not re.fullmatch("[0-9a-f]{64}", cid):
        print("Docker could not create the build. Check engine resources.", file=sys.stderr)
        return 1
    print(f"Building {rev} in {cid} with {jobs} jobs. Image: {image}. No host files are written.", flush=True)
    started = time.monotonic()
    rc = stream_source(root, rev, manifest, cid)
    if check_only:
        return rc
    state = output("docker", "inspect", "--format",
                   "{{.State.Status}}|{{.State.ExitCode}}|{{.State.OOMKilled}}", cid)
    print(f"Elapsed seconds: {time.monotonic()-started:.1f}. State, exit, OOM: {state}")
    print(f"Inspect with docker logs {cid}. Remove when finished with docker rm {cid}.")
    if rc or state != "exited|0|false":
        return 1
    print(f"Compiler in {cid}:/home/relaydev/work/rattle/build/rattle. No proof verdict.")
    return 0


def positive(value):
    if not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError("Use a positive integer.")
    return int(value)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rrelay")
    parser.add_argument("--version", action="version", version="rrelay 0.1.0.dev2")
    commands = parser.add_subparsers(required=True, dest="command")
    doctor = commands.add_parser("doctor", help="Check the host or a local development image")
    scope = doctor.add_mutually_exclusive_group()
    scope.add_argument("--host", action="store_true", help="Do not contact Docker")
    scope.add_argument("--docker", action="store_true", help="Require the Docker environment")
    doctor.add_argument("--root", type=Path, default=Path.cwd(), help="Repository root")
    doctor.add_argument("--suite", action="store_true", help="Require full suite prerequisites")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--sample-seconds", type=positive, metavar="N",
                        help="Sample local macOS or Linux swap activity for N seconds (1–300)")
    prepare = commands.add_parser("setup", help="Build the local development image")
    prepare.add_argument("--source", action="store_true", help="Build the source development image")
    compile_cmd = commands.add_parser("build", help="Bootstrap a clean Git revision in Docker")
    compile_cmd.add_argument("--docker", action="store_true", required=True)
    compile_cmd.add_argument("--check-only", action="store_true",
                             help="Check storage and verify the extracted Git tree without bootstrap")
    compile_cmd.add_argument("--jobs", type=positive, default=1)
    compile_cmd.add_argument("--memory-gib", type=positive, help="Optional per-container RAM cap")
    args = parser.parse_args(argv)
    if args.command == "doctor" and args.sample_seconds and args.sample_seconds > 300:
        doctor.error("--sample-seconds must be between 1 and 300")
    try:
        if args.command == "doctor":
            return inspect(args)
        if args.command == "setup":
            return setup(Path.cwd())
        return build(Path.cwd(), args.jobs, args.memory_gib, args.check_only)
    except OSError as error:
        print(f"Check Docker, Git and file access: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
