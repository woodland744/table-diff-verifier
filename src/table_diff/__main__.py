"""`python -m table_diff`: the same command as `table-diff` (the dev image's shim)."""

import sys

from table_diff.cli import main

sys.exit(main())
