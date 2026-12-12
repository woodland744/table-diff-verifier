"""`python -m table_diff`: the same command as `table-diff` (the dev image's shim)."""

import sys

from table_diff.cli import main

try:
    code = main()
except BaseException:       # main never raises; this is for an import-time or interpreter-level failure only: the tool's own code, not 1
    code = 3
sys.exit(code)
