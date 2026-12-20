# Contributing to Rattle Relay

This fork welcomes contributions. The maintenance notice in the original Rattle README applies to upstream. Target **tekkenking/rattle-relay** on **main** when opening a pull request. Check the base repository carefully since GitHub may select upstream.

## Try your first check

Use Python 3.10 or newer from the repository root. No compiler is needed to run these commands.

```sh
python3 rrelay.py doctor --host
python3 -m unittest -v test_rrelay
```

On Linux with Bash and GNU coreutils, run `python3 -m unittest -v test_bazel_runner` to check the Bazel test runner without building the compiler. Small harnesses record the IDs they execute. The tests cover lists with and without a final newline, including a failing last test. See [the upstream report](https://github.com/anthropics/rattle/pull/299).

To install the command in an isolated environment on Linux or macOS, run

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
rrelay doctor --json
rrelay doctor --suite
```

Use `--root PATH` to inspect another checkout. On Windows use `py -3 -m venv .venv` and `.venv\Scripts\Activate.ps1` in PowerShell. The CLI supports host and Linux guest diagnostics. Run `rrelay doctor --host` to avoid Docker. Plain doctor can start a short-lived container from the existing local development image if host checks fail. See [Docker setup, status codes and limited builds](DOCKER.md).

Exit 0 means required checks passed, 1 means a blocker, 2 means incorrect arguments and 3 means incomplete evidence or a resource warning. Host checks use executable presence. The isolated Docker probe also checks selected toolchain versions. Neither tests network access or proof correctness. Read [SECURITY.md](SECURITY.md) before builds and the [source guide](rattle/README.md) for toolchain requirements.

## Choose a contribution

- New here? Try the quick start and suggest a clearer explanation for a confusing result.
- Report reproducible errors in [Issues](https://github.com/tekkenking/rattle-relay/issues). Include your platform, revision, command, expected result and observed result. Remove secrets, private paths and personal data.
- Ask questions or propose a change in [Discussions](https://github.com/tekkenking/rattle-relay/discussions). For larger changes, describe the problem and alternatives before coding.
- For proof or compiler work read [AGENTS.md](AGENTS.md) first. For sensitive findings use the [security policy](SECURITY.md).

## Send a change

1. Create a topic branch in your own fork or repository copy. Link the issue or discussion if one exists.
2. Keep the patch focused. Add a regression test for behaviour changes and run the relevant checks above. For language changes, include affected proof results and any checks you could not run.
3. Review generated code yourself. Describe significant AI assistance in the PR and explain how you validated it. Keep contracts and assumptions visible. Never weaken a requirement to make a test pass.
4. Check the diff for unrelated files, credentials and private information. Follow the [code of conduct](CODE_OF_CONDUCT.md). Maintainers review changes following [governance](GOVERNANCE.md).
