---
title: A control runner that checks the failing assertion can still be fooled, and a new control's first run belongs before the full set
date: 2026-12-11
category: test-failures
module: mutation controls (scripts/controls.sh run_control, host_control, clone_control, db_control; scripts/m1_controls.sh, m2_controls.sh, m3_controls.sh; tests/infra/test_control_targets.sh)
problem_type: test_failure
component: testing_framework
severity: high
symptoms:
  - "A new control passed in the target code but ran the unmutated checkout (exit 0, expected text not found)"
  - "After that fix, the same control's test died at a command substitution under set -e, before the assertion the control names"
  - "A control's expected text named a call, not an assert, so a schema error raised inside the call counted as the failure (M3 review P2-4)"
  - "Controls appended after the runner's verdict line ran, but their failures did not count"
  - "Controls mutated code no path reaches (argparse error() under exit_on_error=False)"
root_cause: test_isolation
resolution_type: test_fix
tags: [mutation-controls, negative-controls, errexit, pytest, control-runner, verification]
---

# A control runner that checks the failing assertion can still be fooled, and a new control's first run belongs before the full set

## Problem

The workspace rule says a control must fail *at the assertion under test*. This repo's runner checks that from the start. A pytest control passes only when the test failed, the `>` line pytest marks equals the control's expected text, and the output holds no crash exception (`KeyError`, `IndexError`, `TypeError`, `AttributeError`, `NameError`, `UnboundLocalError`). A shell control passes only when its expected text appears in the output. The runner still accepted or mis-ran controls in five ways across M2 and M3, and two of them each cost a two-hour full verification set.

## What went wrong

1. **The control ran the unmutated code.** `host_control` mutates a scratch clone but runs the command from the checkout the runner started in. Only `ERREXIT_SOURCE` points at the mutated clone, which suits tests that source through that variable. `tests/infra/test_teardown.sh` loads `scripts/lib_teardown.sh` relative to itself, so the control `run-tags-not-removed` tested unmutated code. The runner reported it (`exit 0, expected failure text not found`) in the acceptance run of `c5b91a9`, which the orchestrator then stopped. Fixed in `70d9b3a` by switching to `clone_control`.
2. **The test died before its assertion.** In the next full set (on `70d9b3a`), the mutation removed every `rmi` call, and `removed=$(grep '^rmi ' ...)` aborted the test under `set -e` before `fail "images: status ..."`. The runner reported `exit 1, expected failure text not found` (`m3-full-controls-m1-failed.log`, row 11). Fixed in `6f86f46` with `|| true` on that line.
3. **The expected text named a call, and the call failed for another reason.** The control `error-report-carries-the-exception-text` added a field to the error object. The error report validates itself against its schema, so the extra field raised a `ValidationError` inside `error_report(...)`, and the expected text named exactly that call line. `ValidationError` is not on the crash list, so the runner accepted it. Fixed in `5e46cb7`: the control returns the unvalidated report, and the expected text is the test's own two-sided `assert internal["error"] == {...}`.
4. **Controls after the verdict line did not count.** Round-5 controls were appended after the line that prints the runner's verdict. They ran, and their failures were not counted (`8afa98b`). The host test now requires the verdict to be the last statement.
5. **The mutation was unreachable.** The argparse controls mutated `error()`, which `exit_on_error=False` means is never called (`3ed7490`). In the same week, the first run of the M3 controls found three defects in the controls themselves (`22dfd51`).

A sixth case, in M2 round 5, was caught by the crash check as designed. The snapshot test read the counts before asserting the outcome, so the control failed at a `TypeError` (`6eca284`). The test now asserts the outcome first.

## Solution and prevention

- **Choose the control mode by where the test loads the code from.** A test that sources scripts relative to its own checkout needs `clone_control`.
- **The expected text is the assertion.** For pytest controls it should be an `assert` line, never a call or setup line. Not enforced in v0.1.0; a candidate runner rule is to reject expected text that does not start with `assert`.
- **Treat every exception the code under test can raise on bad input as a precondition failure**, including validation errors, not only Python's built-in crash types.
- **In bash tests, reach the assertion under the mutation.** Give a command substitution that may find nothing an explicit fallback (`|| true`), so the assertion line runs and fails with its own message.
- **Run a new or retargeted control alone, before the full set.** Run `make controls M=<m>` on a fresh clone, targeted, and look at its line. Cases 1 and 2 were one new control (decision 0011). Its first and second runs were each inside an acceptance run of about two hours (the acceptance run of `c5b91a9`, then `m3-full-run-summary.txt`), and each run found one defect. A targeted run takes minutes.
- **Keep `tests/infra/test_control_targets.sh`.** It requires each mutation's target text to occur exactly once and the verdict to be last. It catches stranded controls after refactors, but not cases 1 to 3, which only running the control finds.

## Related

- Workspace rule "Assertions must be two-sided and controls must reach them" (`/work/projects/Projects/CLAUDE.md`).
- `docs/evidence/m3.md` rows 11 and 12, round 1 P2-4.
