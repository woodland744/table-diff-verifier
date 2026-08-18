# Toolchain pins (KTD1)

Resolved on 2026-12-04, M1. Every image is pinned by digest; the Python lock is compiled with hashes in a one-off container of
the pinned base (`make lock`) and installed with `--require-hashes`.

| Pin | Value | Where |
|---|---|---|
| Python base image | `python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1` | `Dockerfile` (the digest the other DC repos run) |
| PostgreSQL | `postgres:18.6-trixie@sha256:74935e72241653ca55e0414067e6d8763aceb8a810eb51b452253ec3dcfc4336` | `compose.yaml` (streaming-reference-platform's pin, its `docs/decisions/0001`) |
| psycopg | 3.3.9, with `psycopg-binary` 3.3.9 (the binary wheel, no compiler or libpq in the image) | `requirements.lock` |
| jsonschema | 4.26.0 (report schema, from M3) | `requirements.lock` |
| pytest | 9.2.0 | `requirements.lock` |
| uv (lock compiler only) | 0.13.0 | `Makefile` |

`requirements.in` names the three direct dependencies without versions; the resolver picks the newest compatible release when
`make lock` runs, and the lock (with hashes) is what is installed. The `oracle` image has the standard library only.
The released toolkit wheel, sqlglot and dbt of contract-impact-analyzer are not dependencies of this project.
