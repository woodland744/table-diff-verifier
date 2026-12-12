# Concepts

> Shared domain vocabulary for this project — entities, named processes, and status concepts with project-specific meaning. Seeded with core domain vocabulary, then accretes as ce-compound and ce-compound-refresh process learnings; direct edits are fine. Glossary only, not a spec or catch-all.

## The comparison

### Side
One of the two relations being compared, before or after, each a table, view, materialized view or partitioned table in the same database.

### Key
The columns the user declares to identify a row; never inferred. A key value that occurs on several rows of a side, or that holds a NULL, is not known to mean one row, so its rows are counted and listed but never compared value by value.

### Row classes
Every row of a side falls in exactly one class: null-key, duplicate, withheld by the other side, only this side, or paired. Only paired rows are compared value by value.

- **Null-key row:** a row with a NULL in any key column.
- **Withheld by the other side:** a row whose key occurs once on this side but is a duplicate on the other, so it can be neither paired nor called missing.

### Outcome
The verdict of a run: identical, different, incomplete or error, each with its own exit code. When several apply, the worst wins in the order error, different, incomplete, identical. A difference that was found outranks incompleteness, because it already proves the sides are not identical.

### Complete / not compared
A run is complete when nothing is listed as not compared. Not compared covers duplicate and null keys, columns of unsupported or incomparable type, a time-out, a relation that changed under the run, and an opaque dependency. "Identical" is only ever said of what was compared.

### Examples and the cap
Per kind of finding, the first keys in key order, up to a cap; the counts are always exact whatever the cap. A null-key list holds distinct key tuples while the null-key count is of rows, so the two cannot be compared to tell whether the cap cut a list.

### Truncation notice
The report's statement that the cap cut a particular example list. It is decided by whether more entries existed than the cap, never by comparing the list's length with a count that may measure something else.

## Trusting the read

### Snapshot
The single read-only, repeatable-read transaction in which both sides are read, under settings the tool pins itself rather than the role's defaults.

### Read closure
Everything a side's read depends on: the relation, every relation a view's stored rule reads (recursively), and every child of every table in that set. Each member is locked where possible and fingerprinted, and the closure is read again under the locks before the run reports anything.

### Fingerprint
What the tool records about a closure member or a type it cannot lock, so that a change during the run is detected. A composite type's fingerprint includes its attribute rows' row versions, so a change that was made and then undone is still seen.

### Relation changed
The not-compared reason for a closure member that changed during the run in a way the locks cannot prevent. Nothing read from it is reported; a schema difference still counts.

### Opaque dependency
The not-compared reason for a side whose read reaches something the tool cannot prove fixed for the snapshot: a function, operator or type off the known-good lists, or a stored rule using a node kind or field that has not been audited. Such a side is not read at all.

### Known-good list
The fail-closed rule of the read path: something a stored rule reaches is trusted only if it is on an audited list with a written reason. Everything else, including whatever a later database release adds, is an opaque dependency until audited.

*Avoid: denylist, "dangerous constructs"; the project deliberately stopped enumerating what is unsafe.*

## Running and verifying

### Run project
One uniquely named compose project per run (a test run, a control run, a reviewer probe) that owns its containers, volumes and images and tears them down itself.

### Run tag
The image tag that belongs to one run project. Every run builds or re-tags its own images under it, and teardown removes only its own tags, by exact name. A run tag is required: there is no default tag, because a default is a tag shared by every run.

### Render-only tag
A placeholder tag used only so that commands which merely render the compose file (stopping and removing a stack) can run without a run tag. The compose check rejects it on any running image.

### Control
A deliberate mutation of the code or a test, paired with the exact assertion that must fail under it. A control passes only when that assertion is where the run failed. Failing earlier, at a precondition, a crash or a shell abort, does not count, and neither does running unmutated code.

### Full set
The complete verification run of a milestone: the main CI target, every milestone's controls, the verbose run, the benches and the 20-run repeats of the timing-sensitive tests, on a fresh clone of one commit. It runs once after acceptance and again at release.

### Targeted round
A review-fix round that runs only what its change touches: changed tests and their files, controls aimed at changed files, and the host and pin tests. Infrastructure changes, or a change whose reach cannot be named, take the full set instead.

### Closing runs
The CI run and controls repeated on a fresh clone of the commit that records the evidence, so the evidence commit itself is shown green. Any commit after them, evidence-only ones included, needs its own recorded run.

## Flagged ambiguities

- "Count" of null keys meant rows in the counts and distinct key tuples in the examples. The two are kept distinct: counts are of rows, example lists are of distinct keys.
