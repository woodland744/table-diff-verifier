# 0011: run-tagged images (workspace rule "Run-tagged images", user's decision 2026-12-10)

Replaces the shared `dc-table-diff-verifier-<service>:local` tags, which a build in one clone could retag under another clone's
`make ci` (decision 0009 P3-5, the v0.1.1 item this closes).

1. **The tag is the run's.** `scripts/run_project.sh` exports `TDV_IMAGE_TAG=run-<kind>-<stamp>-<nonce>`, the project name without
   its `dc-table-diff-verifier-` prefix; `compose.yaml` tags `dev`, `oracle` and `secrets` `dc-table-diff-verifier-<service>:${TDV_IMAGE_TAG:-unset}`.
   The tag is required: `compose.yaml` renders only with `TDV_IMAGE_TAG` set (`${TDV_IMAGE_TAG:?...}`), so a bare `docker compose run` can never build or reuse a tag shared between clones (M3 review round 1, P2-2; the earlier `:-unset` fallback did exactly that). `make down` and `teardown_project` pass the render-only tag `render-only` when no run tag is set; the compose check rejects it.
2. **Every run builds its own images.** `build-steps` (`scripts/build_images.sh`, which refuses a tag that is not a run tag) is a
   prerequisite of every target that starts containers and builds once per run project (it skips when all three tags exist). The tag
   points at the cached layers, so it costs a cache lookup, not a rebuild. `make build` alone builds in a run project of its own and
   removes its tags again. `BUILD_FLAGS=--allow-dirty` builds from an uncommitted tree for iteration (the compose check rejects it).
3. **Teardown removes only the run's tags.** `remove_run_images` (`scripts/lib_teardown.sh`), after the project's own teardown proof,
   `docker rmi`s exactly `dc-table-diff-verifier-{dev,oracle,secrets}:<the project's tag>` and fails if one is still there. It logs to `docs/evidence/raw/teardown-<project>-images.log`, so the project teardown proof stays the last line of `teardown-<project>.log`. It never
   removes by name pattern or by tree hash; an image another tag still references stays.
4. **The compose check judges the tag.** New rendered negative `shared_image_tag`: a built service's image tag must equal the tag of
   the rendered project's name; `:local`, `:unset`, another run's tag and the interactive project all fail. The existing
   `stale_image_tree` check (running image's `jobs.tree` label against HEAD) is unchanged.
5. **Proof.** `tests/infra/test_run_tagged_images.sh` runs two clones at different commits at once (images of both present, each
   stack's check passes while the other clone's images exist; the budget fits one stack at a time, so the second clone's stack starts
   after the first is judged), and a negative control that builds the second clone under the first one's tag, after which the
   first's check fails with `stale_image_tree`.

6. **Round 1 of the M3 review (P2-3, P3-5).** The two-clone test no longer removes an image by ID unconditionally: the ID is shared with other
   clones' tags at the same commit, so it is removed only when no tag points at it. In the negative control, `stale_image_tree` fires
   because the running container's image ID is no longer among the images the check inspects by tag (the tag now points at B's image),
   which is the same rule and message as a label mismatch; the test now asserts that B's build moved A's tag to B's tree, so the
   control is known to have done what it claims. README commands go through `make` or `scripts/stack_run.sh`, never a bare compose.
