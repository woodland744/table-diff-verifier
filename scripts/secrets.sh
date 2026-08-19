#!/bin/sh
# One-shot (KTD2): generate the two login passwords into /secrets, a labelled named volume, and never overwrite one.
# The files are world-readable inside that volume only; the volume is mounted by `postgres` (read-only, to set the
# roles' passwords at init) and by `dev` (read-only, to build its PGPASSFILE). No other service mounts it, and the
# bootstrap superuser's password is not here: it is random per postgres start and lives in that process alone.
set -eu
umask 022
for role in fixture_loader diff_reader; do
  file="/secrets/$role.pw"
  if [ -s "$file" ]; then
    echo "secrets: $role: present, kept"
    continue
  fi
  password=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
  [ "${#password}" -eq 64 ] || { echo "secrets: could not draw random bytes" >&2; exit 1; }
  # noclobber: an existing (empty) file is an error, never overwritten
  ( set -C; printf '%s' "$password" > "$file" )
  echo "secrets: $role: generated"
done
