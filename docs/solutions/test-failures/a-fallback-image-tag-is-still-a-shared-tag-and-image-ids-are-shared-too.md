---
title: A fallback image tag is still a shared tag, and an image ID is shared by every tag built from the same commit
date: 2026-12-11
category: test-failures
module: run-tagged images (compose.yaml image tags, scripts/run_project.sh, scripts/build_images.sh, scripts/lib_teardown.sh, scripts/check_compose.py, tests/infra/test_run_tagged_images.sh)
problem_type: test_failure
component: infrastructure
severity: high
symptoms:
  - "One clone's make build retagged the shared dc-table-diff-verifier-*:local images, and another runner's make ci failed with stale_image_tree (the first round-7 make ci of M2)"
  - "After per-run tags were introduced, a bare docker compose run still built and reused a dev:unset image (label jobs.tree=unbuilt) shared by all clones"
  - "A test removed an image by ID, which deletes another clone's run tag when that tag is the ID's last reference"
root_cause: test_isolation
resolution_type: tooling_addition
tags: [docker, image-tags, run-tag, compose, teardown, shared-state, clones, negative-control]
---

# A fallback image tag is still a shared tag, and an image ID is shared by every tag built from the same commit

## Problem

Several clones of this repo run at once: the implementer's fresh clones, the reviewer's probes, closing runs. The images were tagged `dc-table-diff-verifier-<service>:local`, one tag for every clone. A `make build` in one clone moved the tag to its tree, and a `make ci` already running in another clone then failed its compose check with `stale_image_tree` (decision 0009, v0.1.1 list, P3-5). The workspace rule "Run-tagged images" was then applied in M3 (decision 0011). The first version still had two shared-state holes, which the M3 review found (P2-2, P2-3).

## Root cause

Three facts about Docker images, each of which looks harmless:

1. **A default value is a tag too.** `image: ...:${TDV_IMAGE_TAG:-unset}` gives every run without the variable the same tag. A bare `docker compose run`, as the README showed, built and reused `dev:unset` across clones. The host already held a stray `oracle:unset` from an earlier negative-control project.
2. **Run tags of the same commit share one image ID.** Builds are cached, so two clones at the same commit tag the same image. `docker rmi <id>` untags whatever still points at it, another run's tag included. `docker rmi <tag>` removes only that name.
3. **A builder that skips an existing tag hides a forced collision.** `scripts/build_images.sh` skips the build when all three tags exist, to keep runs cheap. A control that forces two clones onto one tag must therefore build with `docker compose build` directly (`7821abd`), or the second build never happens and the control proves nothing.

## Solution

- **The tag is required, not defaulted.** `compose.yaml` uses `${TDV_IMAGE_TAG:?...}`, so compose refuses to render without a run tag. `make down` and teardown, which only need to render the file, pass the render-only tag `render-only`, and the compose check rejects that tag on any running image (`5e46cb7`, decision 0011 item 1).
- **Each run makes its own tag.** `scripts/run_project.sh` exports `run-<kind>-<stamp>-<nonce>`, which is the project name without its prefix. The compose check's `shared_image_tag` rule requires each built service's tag to equal the tag of the rendered project's name, so `:local`, `:unset` and another run's tag all fail.
- **Remove by exact tag, never by ID, name pattern or tree hash.** `remove_run_images` runs `docker rmi` on the run's three `name:tag` references and fails if one survives. The two-clone test removes an ID only when no tag points at it (P2-3).
- **Old shared tags are cleaned up by exact name**, after checking their `jobs.repo` and `jobs.team` labels (`:unset` in round 1, the three `:local` in round 2; `docs/evidence/m3.md`).
- **Assert that the negative control did what it claims.** In the two-clone control, clone B builds under clone A's tag, and A's check then fails with `stale_image_tree`. The check inspects images by tag, so it fires because the running container's image ID is no longer among them, not because a label differs. The test now asserts that B's build moved A's tag to B's tree (P3-5, decision 0011 item 6).

## Prevention

- Treat every place a tag can come from as shared state: defaults, fallbacks, the IDs behind the tags, and builder shortcuts. Grep `compose.yaml` for `:-` in `image:` lines. Grep scripts and tests for `rmi` with anything other than a full `name:tag`.
- Keep bare `docker compose` out of documented commands (`test_no_checked_command_runs_docker_compose_bare`). The README goes through `make` or `scripts/stack_run.sh`, which set the tag.
- Prove isolation with two clones at different commits at once, plus a control that forces the collision past the builder's skip.

## Related

- Workspace rule "Run-tagged images" (`/work/projects/Projects/CLAUDE.md`).
- `docs/decisions/0011-run-tagged-images.md`; M3 review round 1 in `docs/evidence/m3.md`.
