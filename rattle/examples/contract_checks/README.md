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
