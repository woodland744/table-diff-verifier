#!/bin/bash
# pg_hba.conf (KTD2): the bootstrap superuser only over the container's local socket; the two login roles over the
# network with SCRAM and only to the `diff` database; everything else is rejected. The temporary init server has
# already read the old file, so the rest of the init (as the socket's superuser) is unaffected; the final server
# reads this one.
cat > "$PGDATA/pg_hba.conf" <<'HBA'
local   all   postgres                  trust
local   all   all                       reject
host    diff  fixture_loader  all       scram-sha-256
host    diff  diff_reader     all       scram-sha-256
host    all   all             all       reject
HBA
