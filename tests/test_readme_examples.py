"""U9, R20: the README shows the command's real output and makes its disclosures. Every `text` fence is a file of docs/examples/
verbatim (the files scripts/walkthrough.py writes and compares with the real output), every file is shown, and the disclosures the
plan requires are present."""

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
README = (REPO / "README.md").read_bytes().decode("utf-8")
EXAMPLES = {p.stem: p.read_bytes().decode("utf-8") for p in sorted((REPO / "docs" / "examples").glob("*.txt"))}
FENCE = re.compile(r"^```text\n(.*?)^```$", re.MULTILINE | re.DOTALL)


def test_every_text_fence_of_the_readme_is_an_example_file_verbatim_and_every_file_is_shown():
    fences = FENCE.findall(README)
    assert sorted(fences) == sorted(EXAMPLES.values())
    assert len(fences) == len(EXAMPLES) >= 8


def test_the_examples_are_exactly_the_scenarios_of_the_walkthrough():
    import walkthrough

    assert sorted(name for name, *_ in walkthrough.SCENARIOS) == sorted(EXAMPLES)


def test_no_example_line_is_a_command_the_readme_check_would_run():
    for name, text in EXAMPLES.items():
        assert not any(line.lstrip().startswith("$ ") for line in text.split("\n")), name


def test_the_readme_states_the_exit_order_and_its_difference_the_key_disclosure_and_the_count_only_mode():
    assert "**3, 1, 2, 0**" in README and "contract-impact-analyzer's order (3, 2, 1, 0)" in README
    assert "Keys are shown by default" in README and "`--max-examples 0` is the count-only mode" in README
    assert "Non-key values are hidden unless `--show-values` is given" in README
    assert "no connection or password option" in README
    assert "1,000,000 rows per side and 20 columns" in README


def test_the_supported_types_in_the_readme_are_the_allowlist():
    import fixture_types

    lines = README.split("\n")
    start = next(i for i, l in enumerate(lines) if l.startswith("- **Supported types:**"))
    line = " ".join(lines[start:next(i for i in range(start + 1, len(lines)) if lines[i].startswith("- **") or not lines[i].strip())])
    for base in fixture_types.SUPPORTED:
        assert f"`{base}" in line or (base == "char" and "`char(n)`" in line), base


def test_the_checked_commands_include_the_walkthrough_and_every_command_has_its_exit_code():
    commands = [l.strip() for l in README.split("\n") if l.strip().startswith("$ ")]
    assert any("scripts/walkthrough.py" in c for c in commands)
    assert all(re.search(r" # exit [0-9]+$", c) for c in commands)


def test_no_checked_command_runs_docker_compose_bare():
    """P2-2: a bare `docker compose run` would build or reuse a tag shared between clones; the commands go through make or stack_run.sh."""
    commands = [line.strip() for line in (REPO / "README.md").read_bytes().decode("utf-8").split("\n") if line.strip().startswith("$ ")]
    assert commands and not [c for c in commands if "docker compose" in c], commands
