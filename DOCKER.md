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

| Exit | Meaning |
|---|---|
| 0 | Required environment checks passed |
| 1 | Required component missing, platform unsupported or resource floor missed |
| 2 | Invalid command arguments |
| 3 | Required result unknown or below recommended source-build memory |

The selected environment appears at the JSON top level. If Docker was attempted, inspect `host`, `docker.status` and `docker.report` separately. A responsive daemon alone cannot pass. The source profile treats 16 to under 32 GiB as experimental. The 16 GiB floor is a diagnostic policy, not a measured minimum. A missing compiler or AnTT is expected before bootstrap. The suite profile requires both, 32 GiB RAM and 100 GiB free. Zero swap is an advisory warning. No environment verdict proves a program.

## Run a limited bootstrap experiment

Use a clean, trusted Git checkout. Expect a long running, networked build with substantial disk usage. The following example limits a single build to one CPU and 18 GiB of RAM. Choose a cap below the available VM budget. Docker swap policy still applies.

```sh
rrelay build --docker --jobs 1 --memory-gib 18
```

Only committed HEAD files are streamed to a new unprivileged container. Untracked files are excluded. The build sets CPU quota, process affinity, Cargo jobs and upstream JOBS. Some compiler stages launch additional processes. Keep the memory cap and monitor the container. No VM settings change. Use `docker stats` in another terminal to watch the running build. If interrupted, check `docker ps -a` and stop the printed container ID if needed.

Keep the revision, image ID, CPU count, memory cap, swap configuration, stage, wall time, peak bytes when available, OOM status and final compiler hash. Inspect the retained container using `docker logs ID`. To retrieve the compiler, copy it to a new path with `docker cp ID:/home/relaydev/work/rattle/build/rattle ./rattle-linux-amd64`. It is a Linux executable. Remove the stopped container using `docker rm ID` when finished. Subsequent doctor runs inspect the checkout and a fresh image, not the retained container.

The experiment runs the original bootstrap script including its stage comparison. A successful bootstrap is separate from compiler proofs and independent backend rechecking. No reduced-memory bootstrap threshold has been established. See [upstream instructions](rattle/README.md) for the proof commands.
