# Contributing to Rattle Relay

This fork welcomes contributions. The maintenance notice in the original Rattle README applies to upstream. Target **tekkenking/rattle-relay** on **main** when opening a pull request. Check the base repository carefully since GitHub may select upstream.

## Try your first check

Use Python 3.10 or newer from the repository root. No compiler is needed to run these commands.

```sh
python3 rrelay.py doctor
python3 -m unittest -v test_rrelay
```

To install the command in an isolated environment on Linux, run

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
rrelay doctor --json
rrelay doctor --suite
```

You can also pass `--root PATH` after `doctor` to inspect another checkout. Exit 0 means the listed checks passed. Exit 1 means a failed or unknown check. Exit 2 indicates incorrect arguments. The default profile checks source layout, platform, AVX2, tool presence, a 32 GiB memory budget and 10 GiB free space. The suite profile requires 100 GiB free and a compiler executable too.

Doctor checks tool presence only. It cannot establish versions, network access, all container limits, compiler authenticity or proof correctness. A machine with nominally 32 GiB may report less usable memory. See the [source guide](rattle/README.md) for exact requirements. Use an isolated environment for builds. Read [SECURITY.md](SECURITY.md) first.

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
