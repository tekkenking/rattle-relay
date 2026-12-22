# Check a promise and catch a broken one

These standalone Rattle programs use the same proof tactic and no extra axioms. The first two differ only in the value returned by `main`.

| Program | Promise | Expected result |
| --- | --- | --- |
| [seven.rt](seven.rt) | Return 7 | The whole-program verdict succeeds and the executable exits with 7. |
| [eight.rt](eight.rt) | Return 7 | The implementation returns 8. The theorem step must reject the return clause in `main`. |
| [debit.rt](debit.rt) | Subtract only when funds suffice | Starting from 100, a debit of 30 leaves 70. A further request for 80 leaves 70 unchanged. The executable exits with 70. |

The debit function takes two unsigned bytes. Its contract covers every pair of inputs, including zero, equal amounts and insufficient funds. This is an arithmetic example. It has no persistent state, accounts or concurrent updates.

## Run the regression

Use an isolated x86-64 Linux environment with AVX2, Bazelisk and a [built compiler](../../README.md#building-from-source) at `rattle/build/rattle`. From the repository root run

```sh
cd rattle
bazel test --test_output=all //examples/contract_checks:contract_checks_test
```

The first run checks the Linux program logic and can take several minutes. Add `--nocache_test_results` to repeat the test even when Bazel has a cached result.

The [test script](check.sh) checks contracts and theorems in fresh directories. For both valid cases it checks typing, requests a whole-program verdict, checks for unexpected axioms and runs the resulting executable. The program return values are intentional. The test itself exits with zero only when all three cases behave as expected.

The negative case prints an expected error containing `⟦result ≡ 7⟧ where result = 8`. If the compiler accepts it, fails for another reason or leaves a theorem, the test fails. No executable is requested for this case.

These results rely on the [Rattle trust model](../../docs/THREAT_MODEL.md), including its front end, checker, bootstrap and Linux machine model.

## Read the verification report

The [reporter](report.py) requires Python 3.10 or later. To rerun the three cases
and attach the source revision, start from a clean checkout in the `rattle` directory.

```sh
bazel test --jobs=1 --nocache_test_results --test_output=all \
  --test_env=RRELAY_SOURCE_COMMIT="$(git rev-parse HEAD)" \
  //examples/contract_checks:contract_checks_test
```

The test prints a JSON document and writes `verification.json` in Bazel's
undeclared test outputs. Look under
`bazel-testlogs/examples/contract_checks/contract_checks_test/` for the output
directory or archive. Treat a missing report or a nonzero test exit as a failed
regression. A killed test might never write a report.

In schema version 1, `regression_passed` means that all three **expectations**
were met. The expected counts are two `passed` and one `failed`. In particular,
`eight` must have `verdict: "failed"` and `matched: true` because its theorem
was rejected at the specified goal. It has no whole-program verdict. For the
two positive cases, a successful verdict and the expected native exit are
both required. Inspect `cases[].steps` for the arguments, exit codes, diagnostics
and artifact hashes. A compiler diagnostic is separate from a runtime trace.

An unexpected acceptance or axiom file leaves a case `unverified`. A process
error, missing output or unrelated diagnostic yields `tool_error`. On an
unsupported platform the report marks cases `unsupported`. If setup fails,
check `setup_status` and `error` before reading counts. Cases that never ran
remain `unverified`.

The reporter checks the four fixture and tactic hashes before starting a fresh
logic check. Review the expectations before updating those hashes. Each case
uses a separate output directory and one compiler thread. All three share
the newly checked logic. The compiler digest identifies the binary including
its embedded AnTT checker. The manifest digest identifies the supplied library
list. The optional `source_commit_declared` is a caller-supplied label, which
defaults to null. This test does not independently recheck the compiler or
authenticate the build. Commands and diagnostics can contain local paths.
Review them before sharing.

To exercise report handling without a compiler, run this from the repository root.

```sh
python3 -m unittest discover -v -s rattle/examples/contract_checks -p test_report.py
```

These tests simulate compiler responses. They do not establish proof results.
