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
  # a recognisable shape (tdvpw_ and 48 hex digits) so that a committed log can be scanned for a leaked password
  password="tdvpw_$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  [ "${#password}" -eq 54 ] || { echo "secrets: could not draw random bytes" >&2; exit 1; }
  # noclobber: an existing (empty) file is an error, never overwritten
  ( set -C; printf '%s' "$password" > "$file" )
  echo "secrets: $role: generated"
done
