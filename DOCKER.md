# Try Rattle Relay on Linux or a Linux Docker engine

The current compiler targets x86-64 Linux with AVX2. On an Intel Mac, the guest can meet those requirements independently of macOS. On Apple Silicon, amd64 emulation alone cannot establish AVX2 support. On Windows, use a Linux engine or check inside WSL2. Start with a local engine and a trusted checkout. Do not use remote contexts.

## Check the environment

Install the [CLI](CONTRIBUTING.md#try-your-first-check) first or substitute `python3 rrelay.py` for `rrelay`. Run these from the repository root.

```sh
rrelay doctor --host
docker context show
rrelay setup --source
rrelay doctor --docker --json
```

Setup builds the local `rrelay-dev:0.1.0-dev1` image. Plain `rrelay setup` does the same. It downloads pinned base images, the Rust toolchain selected by the project and a checksum-checked Bazelisk. It needs network access and disk space. It does not install Docker, change the VM or bootstrap Rattle. Check the active Docker context before setup. Colima and Docker Desktop must be running with the checkout shared. The provider name is inferred from the context and daemon metadata.

Plain `doctor` tries Docker when a required host check fails or is uncertain in a valid checkout. Use `--host` to avoid Docker entirely. The guest probe uses the existing local image without pulling it, disables networking and mounts the checkout read-only. Trust the image before probing. The host compiler path is inspected in the mounted tree. A file’s presence cannot establish binary compatibility. The guest disk check uses the image working volume. The reported Linux physical memory is what the guest kernel sees. CPU affinity, cgroup limits and swap may differ from the VM configuration. Some nested limits and Windows page-file details may be unavailable.

The network-disabled guest also checks Bash 4.4+, GNU coreutils 8.31+, the active Rust toolchain against the nightly in `antt/rust-toolchain.toml`, and the installed `x86_64-unknown-linux-musl` target. It reads GCC, rustc and Cargo versions and reports them in `docker.report.toolchain`. A confirmed mismatch blocks the guest. An unreadable pin or failed version probe leaves the check unknown. No repository scripts run during these checks. Bazelisk is checked for presence only, since invoking it could trigger a download. These observations do not establish successful compilation or proof readiness.

| Exit | Meaning |
|---|---|
| 0 | Required environment checks passed |
| 1 | Required component missing, platform unsupported or resource floor missed |
| 2 | Invalid command arguments |
| 3 | Required result unknown or below recommended source-build memory |

The selected environment appears at the JSON top level. If Docker was attempted, inspect `host`, `docker.status` and `docker.report` separately. A responsive daemon alone cannot pass. The source profile treats 16 to under 32 GiB as experimental. The 16 GiB floor is a diagnostic policy, not a measured minimum. A missing compiler or AnTT is expected before bootstrap. The suite profile requires both, 32 GiB RAM and 100 GiB free. Zero swap is an advisory warning. No environment verdict proves a program.

## Check host paging before a long build

Run `rrelay doctor --docker --sample-seconds 30` to measure host swap activity alongside the guest report. Use `--host` to avoid contacting Docker. The sample is optional and takes 1 to 300 seconds on macOS or Linux. Without this flag the command does not wait for a second reading.

With `--json`, look under `host.hardware` when Docker was probed, or `hardware` for a host-only check. The fields `swap_in_bytes` and `swap_out_bytes` are host-wide changes during `swap_sample_seconds`. They include other applications. Missing or reset counters yield `null`. On macOS, `swap_used_gib` and `swap_free_gib` refer to the current swap allocation, which can change. The `memory_pressure_level` field reports the raw macOS reading when available.

The `swap` check reports capacity. The separate `swap_activity` check warns if the sample recorded any writes. Both are advisory. A quiet sample cannot predict pressure under compiler load. Recheck while the machine is doing representative work, and monitor throughout the run.

## Check storage and source integrity first

Run this from a clean checkout after building the image.

```sh
rrelay build --docker --check-only
```

This command starts a temporary, network-disabled container and stops before running repository scripts. Use it to test the entire export even when the host checkout still has Windows line endings.

The build checks the Docker writable filesystem independently of the host checkout. It stops if the probe fails, fewer than 15 GiB are free before unpacking, the filesystem cannot hold the tracked files, or fewer than 10 GiB remain after unpacking. Below 30 GiB free it warns about limited headroom. These are provisional safety budgets. They do not predict peak usage. The separate full-suite budget is 100 GiB. A VM sparse disk may also depend on free space on the host. Before a long build, check both.

```sh
df -h .
docker system df -v
docker ps -a --size
# For Colima with its standard data mount
colima ssh -- df -h /mnt/lima-colima
```

Stopped build containers can retain large writable layers. Review their contents before removing any specific container. The CLI does not prune images, delete existing containers or resize disks.

Git's autocrlf option can change a tar export even when the index has LF. Repository attributes specify LF for shell scripts. The exporter overrides autocrlf and the default EOL only for its Git process. Before bootstrap, the container compares the extracted paths, blob IDs, symlink targets and executable bits with the same Git revision. CRLF shell scripts, missing files and unexpected conversions stop the build. No working files are rewritten.

If doctor reports existing CRLF checkouts, inspect `git ls-files --eol -- '*.sh'`. Preserve local work. For a separate native checkout, use `git worktree add --detach ../rrelay-lf HEAD` from the updated repository. Do not change global Git settings or run bulk line-ending conversions. A clean existing CRLF worktree can still use the independently checked Docker export.

## Run a limited bootstrap experiment

Use a clean, trusted Git checkout. Expect a long running, networked build with substantial disk usage. The following example limits a single build to one CPU and 18 GiB of RAM. Choose a cap below the available VM budget. Docker swap policy still applies.

```sh
rrelay build --docker --jobs 1 --memory-gib 18
```

Only committed HEAD files are streamed to a new unprivileged container. Untracked files are excluded. The build sets CPU quota, process affinity, Cargo jobs and upstream JOBS. Some compiler stages launch additional processes. Keep the memory cap and monitor the container. No VM settings change. Use `docker stats` in another terminal to watch the running build. If interrupted, check `docker ps -a` and stop the printed container ID if needed.

During compilation the container checks its working filesystem about every five seconds and again at exit. It stops the bootstrap if the check fails, less than 5 GiB remains, the filesystem reports no available inodes, or the cgroup reports an OOM kill. The 5 GiB reserve is provisional. Writes between samples can consume it. Continue watching host storage, VM capacity and competing workloads.

Look for `bootstrap_resources` JSON lines on standard error at startup, about once a minute, and at completion or a detected threshold violation. These include elapsed seconds, filesystem capacity and available cgroup v2 measurements. CPU usage is cumulative in microseconds. Memory, peak memory and swap are in bytes. Unavailable counters are `null`. Free space reflects all users of the filesystem. Use `docker inspect --size ID` for the container’s writable layer. A hard kill may prevent a final sample. The monitor runs inside the container, so disconnecting the client does not disable it. Use `docker stop ID` to stop your own experiment.

Keep the revision, image ID, CPU count, memory cap, swap configuration, stage, wall time, peak bytes when available, OOM status and final compiler hash. Inspect the retained container using `docker logs ID`. To retrieve the compiler, copy it to a new path with `docker cp ID:/home/relaydev/work/rattle/build/rattle ./rattle-linux-amd64`. It is a Linux executable. Remove the stopped container using `docker rm ID` when finished. Subsequent doctor runs inspect the checkout and a fresh image, not the retained container.

The experiment runs the original bootstrap script including its stage comparison. A successful bootstrap is separate from compiler proofs and independent backend rechecking. No reduced-memory bootstrap threshold has been established. See [upstream instructions](rattle/README.md) for the proof commands.
