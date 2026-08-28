# table-diff-verifier

Report exactly what differs between two relations in one PostgreSQL database (schema, keys added, removed or repeated,
per-column value changes), and say plainly whatever was not compared: it is never reported as identical.

This is milestone 1 of three: the Docker foundation, the database with its roles, the fixture format, loader and matrix,
and the guards. The comparison engine, the report and the `table-diff` command arrive in milestones 2 and 3, and this
README grows with them. Everything runs in Docker; the host needs only Docker, Compose and git. Run
`export UID GID=$(id -g)` once in your shell first (bash sets `UID` without exporting it), and build the images with
`make build`. `scripts/check_readme.sh` (`make readme-check`, part of `make ci`) runs each `$` line below verbatim and
compares its exit code with the one written after `# exit`:

    $ docker compose run --rm --no-deps dev python scripts/load_fixtures.py --list # exit 0
    $ make down # exit 0

`docker compose run` leaves the project's network and its secrets volume behind; `make down` removes them (and the database
volume, if a test run left one).
