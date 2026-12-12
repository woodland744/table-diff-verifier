"""The tested size (R13, KTD6): generate a pair of tables at the target size, run the real command on them in a child with a hard
timeout, and assert the report against the counts the generator makes exact by construction. Run in the dev container of a stack:
    bash scripts/stack_run.sh python scripts/bench.py [--rows N] [--no-index]   (default 1000000 rows per side, 20 columns, key indexed)
The relations live in a schema this script creates (it refuses to run when the schema exists) and drops again. It prints one
line per fact, so the log is the evidence; it asserts, it does not just print."""

import json
import os
import subprocess
import sys
import time

import psycopg

SCHEMA = "bench_m3"
COLUMNS = 20
TIMEOUT = 300        # the command's own default deadline (KTD6): the size is tested within it
HARD = TIMEOUT + 120
# 19 columns besides the key: five int4, three int8, three numeric, two float8, four text, one timestamptz, one bool
DDL = """CREATE TABLE {s}.{t} (id int8 PRIMARY KEY, i1 int4, i2 int4, i3 int4, i4 int4, i5 int4, b1 int8, b2 int8, b3 int8, n1 numeric(12,2),
 n2 numeric(12,2), n3 numeric(12,2), f1 float8, f2 float8, t1 text, t2 text, t3 text, t4 text, ts timestamptz, ok bool)"""
VALUES = """g, (g * 7 % 1000)::int4, (g * 11 % 1000)::int4, (g * 13 % 1000)::int4, (g * 17 % 1000)::int4, (g * 19 % 1000)::int4,
 g * 3, g * 5, g * 7, (g * 13 % 100000) / 100.0, (g * 17 % 100000) / 100.0, (g * 19 % 100000) / 100.0 {n1_shift}, (g % 977) / 7.0, (g % 331) / 3.0,
 {t1}, md5((g + 1)::text), md5((g + 2)::text), md5((g + 3)::text), timestamptz '2026-01-01 00:00:00+00' + (g % 100000) * interval '1 second',
 g % 2 = 0"""


def count_rows(connection, name):
    return connection.execute(f'SELECT count(*) FROM {SCHEMA}.{name}').fetchone()[0]


def main(rows, indexed):
    started = time.monotonic()
    with psycopg.connect(user="fixture_loader", autocommit=True, connect_timeout=15) as loader:
        loader.execute(f"CREATE SCHEMA {SCHEMA}")              # fails when it exists: only what this run created is dropped
        try:
            loader.execute(DDL.format(s=SCHEMA, t="before"))
            loader.execute(DDL.format(s=SCHEMA, t="after"))
            loader.execute(f"INSERT INTO {SCHEMA}.before SELECT {VALUES.format(n1_shift='', t1='md5(g::text)')} FROM generate_series(1, {rows}) g")
            # after: every 1000th key removed, rows/1000 new keys added, every 100th row (g % 100 = 1) changed in n3... and t1
            loader.execute(f"INSERT INTO {SCHEMA}.after SELECT {VALUES.format(n1_shift='+ CASE WHEN g % 100 = 1 THEN 1 ELSE 0 END', t1='md5(g::text) || CASE WHEN g % 100 = 1 THEN $$x$$ ELSE $$$$ END')} "
                           f"FROM generate_series(1, {rows + rows // 1000}) g WHERE g > {rows} OR g % 1000 <> 0")
            if not indexed:                  # the harder case: no index on the key on either side
                for name in ("before", "after"):
                    loader.execute(f"ALTER TABLE {SCHEMA}.{name} DROP CONSTRAINT {name}_pkey")
            loader.execute(f"ANALYZE {SCHEMA}.before")
            loader.execute(f"ANALYZE {SCHEMA}.after")
            assert count_rows(loader, "before") == rows and count_rows(loader, "after") == rows
            print(f"bench: loaded 2 x {rows} rows x {COLUMNS} columns in {time.monotonic() - started:.1f} s")
            began = time.monotonic()
            process = subprocess.run(["table-diff", f"{SCHEMA}.before", f"{SCHEMA}.after", "--key", "id", "--format", "json",
                                      "--timeout", str(TIMEOUT)], capture_output=True, timeout=HARD, check=False)
            elapsed = time.monotonic() - began
            report = json.loads(process.stdout)
        finally:
            loader.execute(f"DROP SCHEMA {SCHEMA} CASCADE")
    removed, added, changed = rows // 1000, rows // 1000, rows // 100
    expected = {"before": rows, "after": rows, "paired": rows - removed, "only_before": removed, "only_after": added, "changed": changed,
                "unchanged": rows - removed - changed}
    got = {k: report["rows"][k] for k in expected} if report["rows"] else None
    assert process.returncode == 1 and report["outcome"] == "different" and report["complete"] is True and not report["timed_out"], (process.returncode, report["outcome"])
    assert got == expected, (got, expected)
    assert report["changed"]["t1"] == changed and report["changed"]["n3"] == changed, report["changed"]
    assert sum(1 for count in report["changed"].values() if count) == 2 and len(report["columns"]["compared"]) == COLUMNS - 1
    assert elapsed < TIMEOUT
    print(f"bench: the command took {elapsed:.1f} s (limit {TIMEOUT} s) and exited {process.returncode}")
    print(f"bench: rows {json.dumps(expected, sort_keys=True)}; changed t1 {report['changed']['t1']}, n3 {report['changed']['n3']}; examples capped at 20")
    print(f"bench: passed ({rows} rows per side, {COLUMNS} columns, key {'indexed' if indexed else 'not indexed'})")
    return 0


if __name__ == "__main__":
    n = int(sys.argv[sys.argv.index("--rows") + 1]) if "--rows" in sys.argv else 1_000_000
    assert os.environ.get("PGHOST") and n >= 1000
    sys.exit(main(n, "--no-index" not in sys.argv))
