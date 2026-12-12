"""Helpers shared by the command-line tests: the real `table-diff` command as a subprocess with a hard timeout (the shim the dev
image installs: `python -m table_diff`, the passfile of diff_reader only), and ad-hoc cases loaded as fixture_loader."""

import json
import os
import subprocess

from engine_helpers import REPO, load, make_case  # noqa: F401  (REPO is re-exported to the tests)

TIMEOUT = 90


def table_diff(*args, env=None, stdout=subprocess.PIPE, input_bytes=None):
    """CompletedProcess of `table-diff ARGS` (bytes out), killed after TIMEOUT seconds."""
    return subprocess.run(["table-diff", *args], stdout=stdout, stderr=subprocess.PIPE, timeout=TIMEOUT, check=False,
                          env={**os.environ, **(env or {})}, input=input_bytes)


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def relation(names):
    return ".".join(quoted(part) for part in names)


def loaded(name, before, after, key, exclude=(), **extra):
    """Load an ad-hoc case; (before argument, after argument) for the command."""
    case = make_case(name, before, after, key, exclude, **extra)
    left, right = load(case)
    return relation(left), relation(right), case


def run_case(name, before, after, key, *options, exclude=(), env=None):
    left, right, case = loaded(name, before, after, key, exclude)
    args = [left, right, "--key", ",".join(quoted(k) for k in key)]
    for column in exclude:
        args += ["--exclude", quoted(column)]
    return table_diff(*args, *options, env=env)


def as_json(process):
    assert process.stdout.endswith(b"\n"), process.stdout[-200:]
    return json.loads(process.stdout)
