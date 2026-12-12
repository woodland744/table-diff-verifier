#!/bin/sh
# Build this container's PGPASSFILE on its tmpfs (mode 0600, this user's) from the secrets volume, then run the command
# (KTD2). Password material never touches the repo's bind mount. A container started without the volume's files (a
# command that needs no database) simply has no passfile.
set -eu
umask 077
if [ -r /secrets/fixture_loader.pw ] && [ -r /secrets/diff_reader.pw ]; then
  loader=$(cat /secrets/fixture_loader.pw)
  reader=$(cat /secrets/diff_reader.pw)
  {
    printf 'postgres:5432:diff:fixture_loader:%s\n' "$loader"
    printf 'postgres:5432:diff:diff_reader:%s\n' "$reader"
  } > /run/pgpass/pgpass
  printf 'postgres:5432:diff:diff_reader:%s\n' "$reader" > /run/pgpass/reader   # the `table-diff` command's passfile: this role only
fi
exec "$@"
