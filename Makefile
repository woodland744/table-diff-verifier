# Command surface (U1). Everything runs in containers; the host needs Docker, Compose and git.
# Scripts are called through their interpreter because the workspace mount drops exec bits.

# Recipes run in bash with errexit and pipefail. A command substitution inside an argument is
# not checked even then, so a recipe assigns it to a variable first (workspace CLAUDE.md).
SHELL := bash
.SHELLFLAGS := -euo pipefail -O inherit_errexit -c

export UID := $(shell id -u)
export GID := $(shell id -g)

COMPOSE := docker compose
DEV := $(COMPOSE) run --rm --no-deps dev
EXCLUSIVE := bash scripts/run_exclusive.sh
# Every target that starts containers runs in a compose project of its own and tears down only that
# project (scripts/run_project.sh); the *-steps targets are what runs inside it.
RUN_PROJECT := bash scripts/run_project.sh
RAW := docs/evidence/raw
STAMP := $(shell date -u +%Y%m%dT%H%M%SZ)
FACTS ?= $(RAW)/facts-$(STAMP)
# The pinned base, read from the Dockerfile so a re-pin cannot leave the lock on another base.
BASE_IMAGE := $(shell sed -n 's/^FROM \(python[^ ]*@sha256:[0-9a-f]\{64\}\) AS base$$/\1/p' Dockerfile)
UV := uv==0.13.0
M ?=
HEADER_FACTS ?= $(FACTS)-stack
REPEAT ?= 20
# BUILD_FLAGS=--allow-dirty builds from an uncommitted tree for iteration (the compose check rejects such images).
BUILD_FLAGS ?=
# PYTEST_ARGS narrows `make test` to a selection while iterating (the evidence runs use none).
PYTEST_ARGS ?=

.PHONY: help build down facts check-compose check-compose-steps test test-steps test-host test-host-steps \
	stack-work-steps oracle-check oracle-check-steps fixtures-check fixtures-check-steps readme-check readme-check-steps controls controls-steps \
	build-steps evidence-header evidence-header-steps ci ci-steps lock vendor pytest pytest-steps py py-steps collect collect-steps

help:
	@echo "build ci check-compose test test-host fixtures-check readme-check controls M=m1 lock vendor pytest ARGS=... down"

# Images from the current clean tree, labelled with HEAD's tree hash and tagged with the run's own tag
# (scripts/build_images.sh, decision 0011). Every *-steps target that starts containers depends on build-steps, which builds
# once per run project; `make build` alone builds in a run project of its own and removes its tags again (a cache warm-up).
build:
	$(RUN_PROJECT) build build-steps
build-steps:
	bash scripts/build_images.sh $(BUILD_FLAGS)

# The interactive project only; run projects tear themselves down (scripts/run_project.sh).
down:
	TDV_IMAGE_TAG=render-only $(COMPOSE) --profile '*' down -v --remove-orphans

# Vendor the streaming fixtures read-only from the released repo: make vendor TDV_RELEASES=/path/to/Releases/DC
vendor:
	bash scripts/vendor_fixtures.sh

# One facts directory per make run; targets in the same run (make ci) share it.
facts:
	test -d $(FACTS) || bash scripts/docker_facts.sh $(FACTS)

# The compose check judges the RUNNING dev + oracle + postgres stack in total: scripts/stack.sh starts them in this run's
# project and records their identities, the facts are collected while they run, and the checker runs inside the running
# dev container. The stack is removed afterwards, whatever happened.
check-compose:
	$(RUN_PROJECT) compose check-compose-steps
check-compose-steps: build-steps
	$(EXCLUSIVE) --starts "dev oracle postgres" check-compose -- bash scripts/check_stack.sh $(FACTS)-stack
# pytest runs INSIDE that stack, against its postgres, and the stack is checked again afterwards
# (scripts/check_stack.sh), so the containers that did the work are the ones judged. `make test` is this step.
stack-work-steps: build-steps
	$(EXCLUSIVE) --starts "dev oracle postgres" check-compose-and-test -- bash scripts/check_stack.sh $(FACTS)-stack \
		env TDV_FACTS=$(FACTS)-stack python -m pytest $(PYTEST_ARGS)
test:
	$(RUN_PROJECT) test test-steps
test-steps: build-steps stack-work-steps

# Host-side tests: they need the Docker CLI, so they cannot run in dev.
test-host:
	$(RUN_PROJECT) testhost test-host-steps
test-host-steps: build-steps
	$(EXCLUSIVE) --starts "dev oracle postgres" test-host -- bash scripts/run_host_tests.sh

# The matrix and the converted streaming cases regenerate byte-identical (the vendored hashes are pinned in pytest).
fixtures-check:
	$(RUN_PROJECT) fixtures fixtures-check-steps
fixtures-check-steps: build-steps
	$(EXCLUSIVE) fixtures-check -- $(DEV) sh -c 'python scripts/gen_matrix.py --check && python scripts/convert_streaming.py --check'

# The oracle container (KTD10): isolation by content and the mount table, as composed, and the replay of every case.
oracle-check:
	$(RUN_PROJECT) oracle oracle-check-steps
oracle-check-steps: build-steps
	$(EXCLUSIVE) --starts oracle oracle-check -- $(COMPOSE) run --rm --no-deps oracle

# Every command the README shows, run verbatim, each exit code compared with the documented one.
readme-check:
	$(RUN_PROJECT) readme readme-check-steps
readme-check-steps: build-steps
	$(EXCLUSIVE) --starts "dev oracle postgres" readme-check -- bash scripts/check_readme.sh README.md

# Mutation controls in a scratch clone of HEAD (scripts/m<N>_controls.sh): make controls M=m1
controls:
	test -n "$(M)" && [[ "$(M)" =~ ^m[1-3]$$ ]]
	$(RUN_PROJECT) $(M) controls-steps M=$(M)
controls-steps: build-steps facts
	$(EXCLUSIVE) --starts "dev oracle postgres" $(M)-controls -- bash scripts/$(M)_controls.sh $(FACTS)

evidence-header:
	$(RUN_PROJECT) header evidence-header-steps FACTS=$(FACTS) STAMP=$(STAMP) CHECKS="$(CHECKS)"
evidence-header-steps: build-steps
	$(EXCLUSIVE) evidence-header -- $(DEV) python scripts/evidence.py header --expect-limits 1.00 1280 \
		--facts $(HEADER_FACTS) --out $(RAW)/header-$(STAMP).json $(CHECKS)

# Local CI: each step must exit 0 before the next runs, so the header lists them as passed.
ci:
	$(RUN_PROJECT) ci ci-steps
ci-steps: build-steps
	$(MAKE) stack-work-steps FACTS=$(FACTS)
	$(MAKE) test-host-steps
	$(MAKE) oracle-check-steps
	$(MAKE) fixtures-check-steps
	$(MAKE) readme-check-steps
	$(MAKE) evidence-header-steps FACTS=$(FACTS) STAMP=$(STAMP) HEADER_FACTS=$(FACTS)-stack-after \
		CHECKS="--check check-compose=passed --check test=passed --check test-host=passed --check oracle-check=passed --check fixtures-check=passed --check readme-check=passed"

# The lock, resolved for the image's platform in a capped, labelled one-off of the pinned base image (no dev image
# needed, so a fresh clone can lock before its first build).
lock:
	test -n "$(BASE_IMAGE)"
	$(EXCLUSIVE) lock -- docker run --rm --cpus 1 --memory 1280m --memory-swap 1280m \
		--label jobs.team=dc --label jobs.repo=table-diff-verifier --user $(UID):$(GID) \
		-e HOME=/tmp -v "$(CURDIR):/workspace" -w /workspace $(BASE_IMAGE) sh -c '\
		pip install -q --user $(UV) && \
		/tmp/.local/bin/uv pip compile --quiet --generate-hashes --python-version 3.12 \
			--python-platform x86_64-unknown-linux-gnu --no-header -o requirements.lock requirements.in'

# pytest --collect-only in dev (no database), in a run project of its own: make collect ARGS="tests/x.py".
collect:
	$(RUN_PROJECT) collect collect-steps ARGS="$(ARGS)"
collect-steps: build-steps
	$(EXCLUSIVE) collect -- $(DEV) python -m pytest --collect-only -q $(ARGS)

# Any pytest selection, or any Python file, in dev, against the database stack, in a run project of its own:
#   make pytest ARGS="tests/test_roles.py -k temp"      make py ARGS="scripts/x.py"
pytest:
	$(RUN_PROJECT) pytest pytest-steps ARGS="$(ARGS)"
pytest-steps: build-steps
	$(EXCLUSIVE) --starts "dev oracle postgres" pytest -- bash scripts/stack_run.sh python -m pytest $(ARGS)
py:
	$(RUN_PROJECT) py py-steps ARGS="$(ARGS)"
py-steps: build-steps
	$(EXCLUSIVE) --starts "dev oracle postgres" py -- bash scripts/stack_run.sh python $(ARGS)
