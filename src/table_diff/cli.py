"""The command (U8, R1, R11, R20; KTD4, KTD8): `table-diff BEFORE AFTER --key COL[,COL...] [options]`.

The connection comes from libpq's environment only (no connection or password option), the run is one `compare.compare` call, and
the result is a report in the format asked for, on stdout or atomically in `--output FILE`. Every way out is an exit code of the
tool's own: 0 identical, 1 different, 2 incomplete, 3 error, the worst winning in the order 3, 1, 2, 0. argparse's own exit
status 2 and an uncaught exception's 1 never escape: `main` maps them to 3 (`usage_error`, `internal_error` naming only the type).
Error text is fixed per (role, code) and never holds a value, a name or a connection setting."""

import argparse
import math
import os
import re
import sys
import tempfile

import psycopg

from table_diff import __version__, compare, identifiers, report
from table_diff.errors import EngineError

ORDER = (3, 1, 2, 0)                          # the worst exit code wins in this order (R11; contract-impact-analyzer's differs)
MAX_EXAMPLES = 10000
CONNECT_TIMEOUT = "15"
TYPE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,80}(?![\s\S])")

DESCRIPTION = """Compare two relations of one PostgreSQL database on declared key columns, exactly, and say what was not compared.
The connection comes from the PG* environment (PGHOST, PGPORT, PGDATABASE, PGUSER and PGPASSFILE or PGPASSWORD); there is no connection
option. Exit codes: 0 identical and complete, 1 a difference was found, 2 no difference but something was not compared, 3 error. The
worst wins in the order 3, 1, 2, 0 (contract-impact-analyzer's order is 3, 2, 1, 0). Keys are shown; other values only with --show-values."""


class UsageError(Exception):
    """A command line the parser refused. Carries no text of it."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError


class Once(argparse.Action):
    """Store the value; a second occurrence is a usage error (argparse would silently keep the last, and `--key a --key b` is
    ambiguous: one key of two columns, or the second?)."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, "_given_" + self.dest, False):
            raise UsageError
        setattr(namespace, "_given_" + self.dest, True)
        setattr(namespace, self.dest, values)


def worst(codes):
    """The code that wins among `codes` in the order 3, 1, 2, 0 (0 when there is none)."""
    return next((code for code in ORDER if code in set(codes)), 0)


def positive_seconds(text):
    value = float(text)
    if not math.isfinite(value) or value <= 0 or value > 86400 * 7:
        raise ValueError(text)
    return value


def example_cap(text):
    if not re.fullmatch(r"[0-9]{1,5}", text) or int(text) > MAX_EXAMPLES:
        raise ValueError(text)
    return int(text)


def parser():
    p = Parser(prog="table-diff", description=DESCRIPTION, allow_abbrev=False, exit_on_error=False)
    p.add_argument("before", metavar="BEFORE", help="the before relation, schema.relation (PostgreSQL identifier syntax)")
    p.add_argument("after", metavar="AFTER", help="the after relation, schema.relation")
    p.add_argument("--key", action=Once, required=True, metavar="COL[,COL...]", help="the key columns, declared, never inferred")
    p.add_argument("--exclude", action="append", default=[], metavar="COL", help="a column left out of the value comparison (repeatable)")
    p.add_argument("--show-values", action="store_true", help="add the before and after values of changed examples (default: hidden)")
    p.add_argument("--max-examples", action=Once, type=example_cap, default=compare.DEFAULT_EXAMPLES, metavar="N",
                   help="examples per kind, default 20; 0 gives counts and no keys")
    p.add_argument("--timeout", action=Once, type=positive_seconds, default=compare.DEFAULT_TIMEOUT, metavar="SECONDS",
                   help="a deadline for the whole run, default 300; a run that reaches it is incomplete")
    p.add_argument("--format", action=Once, choices=("human", "json"), default="human")
    p.add_argument("--output", action=Once, metavar="FILE", help="write the report to FILE (atomically) instead of stdout")
    p.add_argument("--version", action="version", version=f"table-diff {__version__}")
    return p


def parse(argv):
    try:
        return parser().parse_args(argv)
    except UsageError:
        raise EngineError("usage", "usage_error") from None
    except argparse.ArgumentError:
        raise EngineError("usage", "usage_error") from None


def names_of(args):
    """(before, after, key, exclude) as parsed identifiers; a malformed one is an error naming the argument and the rule."""
    out = []
    for role, text, reader in (("before", args.before, identifiers.parse_relation), ("after", args.after, identifiers.parse_relation),
                               ("key", args.key, identifiers.parse_key)):
        try:
            out.append(reader(text))
        except identifiers.IdentifierError as error:
            raise EngineError(role, error.code) from None
    exclude = []
    for text in args.exclude:
        try:
            exclude.append(identifiers.parse_column(text))
        except identifiers.IdentifierError as error:
            raise EngineError("exclude", error.code) from None
    return out[0], out[1], out[2], exclude


def connect():
    """The one connection, autocommit (the engine makes its own transaction), from the PG* environment only."""
    options = {} if "PGCONNECT_TIMEOUT" in os.environ else {"connect_timeout": CONNECT_TIMEOUT}
    try:
        return psycopg.connect("", autocommit=True, **options)
    except psycopg.Error:
        raise EngineError("connection", "connection_failed") from None


def run(args):
    """The report of a comparison, from parsed arguments."""
    before, after, key, exclude = names_of(args)
    show = args.show_values
    connection = connect()
    try:
        record = compare.compare(connection, before, after, key, exclude, max_examples=args.max_examples, timeout=args.timeout,
                                 show_values=show)
    finally:
        try:
            connection.close()
        except psycopg.Error:
            pass
    return report.build(record, before, after, key, exclude, show, args.max_examples)


def render(built, form):
    return report.render_json(built) if form == "json" else report.render_human(built)


def write_atomically(path, data):
    """`data` (bytes) to `path` through a temporary file of this call's own in the same directory: written, fsynced, renamed."""
    directory = os.path.dirname(os.path.abspath(path))
    descriptor, temporary = tempfile.mkstemp(prefix=".table-diff-", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(temporary, 0o666 & ~umask)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)           # the file this call created, by the name mkstemp returned
        except OSError:
            pass
        raise


def deliver(built, form, output):
    text = render(built, form).encode("utf-8")
    if output is not None:
        write_atomically(output, text)
        return
    sys.stdout.buffer.write(text)
    sys.stdout.buffer.flush()


def silence_stdout():
    """A stdout that failed would fail again when the interpreter flushes it at exit (status 120): point it at /dev/null."""
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    except OSError:
        pass


def fail(role, code, form, output, exception_type=None):
    """Report an error: fixed text on stderr, the error report where the report would have gone. Returns 3."""
    try:
        sys.stderr.write(f"table-diff: error: {role}: {code}: {report.message(role, code)}\n")
        sys.stderr.flush()
    except (OSError, AttributeError, ValueError):       # a closed or full stderr: the exit code still says it
        pass
    built = report.error_report(role, code, exception_type)
    try:
        if form == "json" or output is not None:
            deliver(built, form, output)
    except (OSError, AttributeError, ValueError):       # an output that cannot be written, or no stdout at all
        silence_stdout()
    return 3


def declared(argv, option, allowed=None):
    """What a command line the parser refused still said about `option` (`--format json`, `--output=FILE`), so that a CI job that asked
    for a JSON report or a file gets the error there too; None when it said nothing usable. Nothing is echoed."""
    for index, word in enumerate(argv):
        if word == option and index + 1 < len(argv):
            value = argv[index + 1]
        elif word.startswith(option + "="):
            value = word[len(option) + 1:]
        else:
            continue
        if (allowed is None and value and not value.startswith("-")) or (allowed is not None and value in allowed):
            return value
    return None


def main(argv=None):
    """The exit code of one invocation; never raises."""
    form, output = "human", None
    try:
        argv = list(sys.argv[1:] if argv is None else argv)
        try:
            args = parse(argv)
        except SystemExit as stop:                               # --help and --version
            return 0 if stop.code in (0, None) else 3
        except EngineError:
            form, output = declared(argv, "--format", ("human", "json")) or "human", declared(argv, "--output")
            raise
        form, output = args.format, args.output
        built = run(args)
        try:
            deliver(built, form, output)
        except (OSError, AttributeError, ValueError):
            silence_stdout()
            return fail("output", "write_failed", "human", None)
        return worst([built["exit_code"]])
    except EngineError as error:
        return fail(error.role, error.code, form, output)
    except KeyboardInterrupt:
        return fail("internal", "interrupted", form, output)
    except BaseException as error:                               # an uncaught exception's status 1 must not escape
        name = type(error).__name__
        return fail("internal", "internal_error", form, output, name if TYPE_NAME.fullmatch(name) else None)
