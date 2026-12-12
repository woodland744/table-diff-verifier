# Toolchain images (KTD1). One pinned base, the digest the other DC repos run; docs/decisions/0001-toolchain-pins.md
# records every pin and when it was resolved. Adapted from contract-impact-analyzer's Dockerfile (docs/decisions/0002).
#
# Targets:
#   dev      Python 3.12 with the hash-locked toolchain (requirements.lock): psycopg 3 (binary wheel), jsonschema,
#            pytest. It runs the tool and the tests; its entrypoint builds this container's PGPASSFILE on a tmpfs.
#   secrets  the same base with one script: it generates the two login passwords into a labelled named volume, once.
#   oracle   the same base with the standard library only: the replay oracle, which never sees the engine (KTD10).
# The database is the pinned postgres image (compose.yaml), not built here.

FROM python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1 AS base
ARG UID=1000
ARG GID=1000
ENV TZ=UTC \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN groupadd -g "${GID}" app && useradd -u "${UID}" -g "${GID}" -m -d /home/app app

FROM base AS dev
COPY requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock && rm -f /tmp/requirements.lock
# The tool runs from the mounted repo (src/ on the path) through the command the README shows.
ENV PYTHONPATH=/workspace/src \
    PGPASSFILE=/run/pgpass/pgpass \
    PGHOST=postgres \
    PGPORT=5432 \
    PGDATABASE=diff \
    PGUSER=diff_reader
# The command reads a passfile that holds diff_reader's entry only (M1 review follow-up, decision 0010): the tests' passfile
# also holds fixture_loader's, which the command must never be able to use.
RUN printf '#!/bin/sh\nPGPASSFILE=/run/pgpass/reader\nexport PGPASSFILE\nexec python -m table_diff "$@"\n' > /usr/local/bin/table-diff \
 && chmod 0755 /usr/local/bin/table-diff \
 && mkdir /run/pgpass /secrets && chown "${UID}:${GID}" /run/pgpass
COPY --chmod=0755 scripts/dev-entrypoint.sh /usr/local/bin/dev-entrypoint.sh
WORKDIR /workspace
USER ${UID}:${GID}
ENTRYPOINT ["/usr/local/bin/dev-entrypoint.sh"]

FROM base AS secrets
# /secrets exists in the image, owned by the run user, so a new named volume mounted there inherits that owner.
RUN mkdir /secrets && chown "${UID}:${GID}" /secrets
COPY --chmod=0755 scripts/secrets.sh /usr/local/bin/secrets.sh
USER ${UID}:${GID}
ENTRYPOINT ["/usr/local/bin/secrets.sh"]

FROM base AS oracle
RUN mkdir /oracle
# The image's own files by content (KTD10): oracle/check.py (M2) allows a file outside /oracle only if its path and
# SHA-256 (or symlink target) are in this manifest, so nothing mounted or added later passes. The walk is
# oracle/manifest.py, the one check.py uses at run time.
COPY oracle/manifest.py /opt/oracle-manifest.py
RUN python /opt/oracle-manifest.py /opt/oracle-image.json /opt/oracle-env.json
WORKDIR /oracle
USER ${UID}:${GID}
