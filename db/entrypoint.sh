#!/bin/bash
# The postgres container's entrypoint wrapper (KTD2). It draws a random bootstrap superuser password for this start (it
# lives in this process's environment only: never in a file, the repo or the secrets volume), reads the two login
# passwords from the secrets volume for the init scripts (`\getenv` in db/init/01-roles.sql), and hands over to the
# image's own entrypoint. The container runs as the postgres user throughout.
set -euo pipefail
POSTGRES_PASSWORD=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
TDV_LOADER_PASSWORD=$(cat /secrets/fixture_loader.pw)
TDV_READER_PASSWORD=$(cat /secrets/diff_reader.pw)
export POSTGRES_PASSWORD TDV_LOADER_PASSWORD TDV_READER_PASSWORD
exec docker-entrypoint.sh "$@"
