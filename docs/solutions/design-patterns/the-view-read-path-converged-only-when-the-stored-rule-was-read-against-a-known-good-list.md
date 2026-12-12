---
title: The view read path converged only when the stored rule was read against a known-good list
date: 2026-12-11
category: design-patterns
module: read closure and stored-rule scan (src/table_diff/catalog.py ALLOWED_TAGS, ALLOWED_FIELDS, REFUSED_FIELDS; tests/test_nodes.py; docs/comparison-rules.md section 7)
problem_type: design_pattern
component: service_layer
related_components: [testing_framework, documentation]
severity: high
applies_when:
  - A tool must prove that what it read cannot change under it, and the input is a third-party internal representation (PostgreSQL's stored rule text of a view)
  - Review rounds keep finding one more construct the scan does not judge
  - The platform publishes no list of the node kinds its parser can emit
  - An earlier project in the track already learned that a completeness guard beats case-by-case fixes
tags: [allowlist, fail-closed, postgresql, views, pg_rewrite, node-tags, read-closure, review-rounds]
---

# The view read path converged only when the stored rule was read against a known-good list

## Context

A view's result depends on everything its stored rule reaches: the relations, functions, operators and types it names, and the session settings those use. To say "identical and complete", the tool has to show that none of this changed between the snapshot and the read. It does this by locking, fingerprinting or judging each thing. A dependency the scan never visited is not an error. It leaves an "identical" verdict that can be wrong, which is the outcome the product forbids.

M2 needed seven review rounds, all on this path (`docs/evidence/m2.md`, decisions 0006 to 0009):

- round 3 added the read closure over views;
- round 4 added known-good lists for functions and relations;
- round 5 added the type closure;
- round 6 found `JSON_VALUE(... RETURNING enum)`, whose type sits in a field (`:typid`) the type scan did not treat as a root, and a composite whose live shape `record_out` reads at run time;
- round 7 found a partition attached mid-run, plus settings that `pg_settings` hides.

Until round 6 every fix named one more dangerous thing, and every round found another. The track already knew this pattern: contract-impact-analyzer's learning "A structural completeness guard converges where case-by-case fixes of silent losses do not" (2026-12-04) records the same loop over three rounds. The plan's research section draws on five of contract-impact-analyzer's learnings but not this one. Nobody applied it to the stored rule until the orchestrator directed it in round 6. Decision 0009 records the direction: "Stop enumerating what is dangerous; enumerate what is known safe and refuse the rest."

## Guidance

- **Decide on the allowlist before the first review, for any input in a representation you do not own.** The signal was there from round 1: the scan read PostgreSQL's node-tree text, whose vocabulary the project does not control and which grows with every release.
- **When the platform publishes no list, build one from what the platform emits.** The lists (`ALLOWED_TAGS`, `ALLOWED_FIELDS`) were made from three sources: the node tags and fields in every stored rule of the pinned server's own catalog, a corpus of ordinary SQL (`tests/test_nodes.py::COMPLETE`), and a corpus of refused constructs (`REFUSED`). A tag no corpus emits is refused, and that is the fail-closed side.
- **Test the list in both directions.** One test fails if the server emits a tag or field that is neither allowed nor explicitly refused. Another fails if a list holds an entry nothing exercised. Without the second test, the list drifts into a permissive one no corpus justifies.
- **Give every allowed entry a written reason, and pin the table.** Decision 0009 has a row per node tag, type group and pinned setting, saying why its output cannot change between the snapshot and the read. A test requires a row for each entry and no other. Writing those reasons is what exposed the round-7 corrections: `:opfamilies` is read at run time, and `SUBSCRIPTINGREF` has two handlers.
- **Where you cannot prevent a change, detect it.** A composite type cannot be locked. Its shape is fingerprinted (the `pg_attribute` rows including `xmin`, so a change made and then undone is still visible) and compared again under the locks, so a change in the window is reported as `relation_changed`.
- **Say what the allowlist costs.** SQL/JSON functions, XML constructors, `GROUPING()`, `FOR UPDATE/SHARE` in a view, and anything a later PostgreSQL adds are refused as `unparsed_rule` until audited. Ordinary SQL stays complete (`COMPLETE`). The README and rules section 7 state the limits, and the v0.1.1 list carries the ones worth lifting.

## Why This Matters

Each denylist round looked like progress: a real finding, a fix, a test, a control. The class only closed when the question changed from "what else is dangerous?" to "what do we know is safe?". Five rounds went to the first question. Each round cost a full verification set and a review.

## When to Apply

- Any "prove nothing changed" or "prove nothing was skipped" property over a parser's, planner's or compiler's internal representation.
- Any review loop where two rounds in a row find a new instance of the same class: switch to an allowlist in the next round, not the fifth.

## Examples

Before round 6, `JSON_VALUE(col, '$.a' RETURNING some_enum)` in a view read as complete. The enum's type lived in `:typid`, which no type root named, so the type scan never judged the enum. (A view that passes an enum through is refused for that reason, decision 0009.) After round 6, `typid` is on `REFUSED_FIELDS` and the view is `unparsed_rule` (incomplete, exit 2). This follows from the list, not from a special case: the round-6 red log `m2-r6-red-first.log` shows `json_value`, `json_query`, `json_exists` and `is json` reading as complete before the change.
