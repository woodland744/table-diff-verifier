---
title: Verification tiers saved two full sets in M3, and left commits after the closing run unrun
date: 2026-12-11
category: workflow-issues
module: verification workflow (scripts/acceptance_run.sh, docs/evidence/m3.md rows 11 to 19, tests/test_evidence_m3.py, tests/infra/test_evidence_files.sh)
problem_type: workflow_issue
component: development_workflow
related_components: [testing_framework]
severity: medium
applies_when:
  - A milestone's full verification set takes hours and review rounds keep producing small fixes
  - Evidence and pin documents are committed after the last recorded run
  - A round changes infrastructure (compose, Makefile, shared fixtures) and could be mistaken for a small change
tags: [verification-tiers, targeted-run, full-set, acceptance, closing-runs, evidence, review-rounds]
---

# Verification tiers saved two full sets in M3, and left commits after the closing run unrun

## Context

Until 2026-12-10 every review-fix round ran the full set. In M2 that meant a full set for each of seven fix rounds after the full review. On 2026-12-10 the user set verification tiers (workspace CLAUDE.md): a fix round runs only what the change touches, the full set runs once after ACCEPT, and again at release. M3 was the first milestone run under them.

What a full set costs here (`scripts/acceptance_run.sh`, one summary line per step): `make ci` (about 16 minutes with the image build, 3477 to 3481 tests), the m3, m2 and m1 controls (about 20 minutes), a verbose run, two 1,000,000-row benches, and four 20-run repeat sets (about 65 minutes). In total, about two hours per full set: `m3-full-run-summary.txt`, `m3-r1-run-summary.txt` and `m3-rel-run-summary.txt` each end about 1 h 56 min to 2 h after their driver started.

## What happened in M3

| Run | Tier | Why |
|---|---|---|
| `70d9b3a` (rows 11, 12) | full | acceptance of the M3 code with run-tagged images |
| `6f86f46` (row 11) | targeted: m1 controls and host tests | one test line fixed the only failing control |
| `a5e679c` (row 15) | full | round 1 changed `compose.yaml`, which counts as broad |
| `249782e` (row 18) | targeted: 121 tests in the touched files, m3 controls, host tests | round 2 changed tests and a control script, no source; minutes instead of hours |
| merge `c635b96` (row 19) | full | release |

**Saved:** two full sets (rows 11 and 18), about four hours of runner time. Under the old rule, each would have been a full set.

**What the reviewer's delta check judged:** "Fix round 6f86f46 coverage: adequate. Gap: post-closing commits" (M3 review P3-1).

## Risks seen, and what closed them

- **Commits after the closing run had no recorded run.** The closing runs (row 14, on `97e869d`) were followed by evidence-only commits. `71ab295` broke `tests/infra/test_evidence_files.sh`, and `4ef9bfd` repaired it, but no recorded run covered either commit. Only the reviewer found this (P3-1). It was fixed with row 17: a recorded run of the evidence, pin and tracked-file tests at the last commit of the round. **Evidence-only commits are not exempt.** They change the files the pin tests read, so they need a targeted run like any other change.
- **Calling a change small when it is broad.** Round 1 changed `compose.yaml`. That counts as infrastructure under the tier rules, so it ran the full set even though the diff was small. The full set passed. Classifying round 1 as targeted would have skipped the two-clone test, which is exactly what round 1 had changed.
- **A new control first run inside a full set.** The tiers do not say when a new control is first run. Here it ran first inside two-hour sets, twice. See the companion learning "A control runner that checks the failing assertion can still be fooled". Run a new control alone before launching a full set.

## Guidance

- Before a targeted round, list what the change touches: changed tests and every test in changed files, controls whose target or assertion is in a changed file, and host and pin tests. Put that list in the evidence row, so the reviewer's delta check can judge it.
- Treat any change to compose, Makefile, shared fixtures, run scripts or test infrastructure as broad. When unsure, run the full set.
- After the closing runs, any further commit, including evidence and pin edits, gets a recorded targeted run at the last commit before the hand-off.
