"""The README's walkthrough, run for real (U9): load a few fixture cases, run `table-diff` on them, and compare every output with the
committed text in docs/examples/ (which the README shows verbatim: tests/test_readme_examples.py), the exit code with the one written
here, and the facts the README and the evidence quote with explicit assertions. Run it in the dev container of a stack:
    bash scripts/stack_run.sh python scripts/walkthrough.py            check (exit 0, or non-zero on any mismatch)
    bash scripts/stack_run.sh python scripts/walkthrough.py --write    rewrite docs/examples/ from the real outputs (a deliberate step)
Nothing here reads a value from the data except through the command's own output."""

import shlex
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import load_fixtures  # noqa: E402

EXAMPLES = REPO / "docs" / "examples"
RC = "streaming-retro-correction-fct-booking"
# name, case, extra arguments, exit code, strings the output must hold, strings it must not hold
SCENARIOS = [
    ("identical-reordered", "hand-numeric-scale-and-row-order", [], 0, ["identical (exit 0), complete", "in both 3"], ["different"]),
    ("retro-correction", RC, [], 1, ['changed "property_region": ("RC1") ("RC3")', "rows: before 3, after 3, in both 3 (unchanged 1, changed 2)", "values: hidden"],
     ["north", "south"]),
    ("retro-correction-values", RC, ["--show-values"], 1, ['value "property_region" ("RC1"): "north" -> ', "values: shown"], []),
    ("duplicate-key", "hand-duplicate-key-and-another-change", [], 1, ["different (exit 1), not complete", "duplicate_key side before"], []),
    ("jsonb-not-compared", "hand-jsonb-not-compared", [], 2, ["incomplete (exit 2), not complete", 'unsupported_type column "doc"'], ["identical"]),
    ("count-only", RC, ["--max-examples", "0"], 1, ['"property_region" 2', "was cut at the cap"], ['("RC1")']),
    ("retro-correction-json", RC, ["--format", "json"], 1, ['"outcome": "different"', '"exit_code": 1', '"values_shown": false'], ["north"]),
    ("unknown-relation", None, [], 3, [], []),
]


def run(case, extra):
    if case is None:
        args = ['"nowhere"."before"', '"nowhere"."after"', "--key", "id"]
    else:
        spec = load_fixtures.read_case(case)
        names = [".".join('"' + part.replace('"', '""') + '"' for part in load_fixtures.side_names(spec, side)) for side in ("before", "after")]
        args = [*names, "--key", ",".join('"' + k.replace('"', '""') + '"' for k in spec["key"])]
    return args + extra, subprocess.run(["table-diff", *args, *extra], capture_output=True, timeout=120, check=False)


def main(write):
    cases = sorted({c for _, c, *_ in SCENARIOS if c})
    code = subprocess.run([sys.executable, str(REPO / "scripts" / "load_fixtures.py"), *[a for c in cases for a in ("--case", c)]], timeout=300,
                          capture_output=True, check=False)
    if code.returncode != 0:
        print("walkthrough: the fixtures did not load", file=sys.stderr)
        return 1
    failures = 0
    for name, case, extra, want_exit, must, must_not in SCENARIOS:
        shown, process = run(case, extra)
        text = (process.stdout if process.returncode != 3 else process.stderr).decode("utf-8")
        problems = []
        if process.returncode != want_exit:
            problems.append(f"exit {process.returncode}, expected {want_exit}")
        problems += [f"missing {item!r}" for item in must if item not in text]
        problems += [f"must not hold {item!r}" for item in must_not if item in text]
        golden = EXAMPLES / f"{name}.txt"
        document = f"table-diff {shlex.join(shown)}   # exit {process.returncode}\n{text}".encode("utf-8")
        if write:
            golden.write_bytes(document)
        elif not golden.exists() or golden.read_bytes() != document:
            problems.append(f"differs from {golden.relative_to(REPO)}")
        print(f"{'FAIL' if problems else 'ok'}: {name} exits {process.returncode}" + ("".join(f"; {p}" for p in problems)))
        failures += bool(problems)
    if failures:
        print(f"walkthrough: {failures} scenario(s) failed", file=sys.stderr)
        return 1
    print(f"walkthrough: passed ({len(SCENARIOS)} scenarios)")
    return 0


if __name__ == "__main__":
    sys.exit(main("--write" in sys.argv[1:]))
