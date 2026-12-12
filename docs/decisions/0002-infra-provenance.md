# Infrastructure provenance (KTD3)

The Docker, compose-check, run-exclusive, run-project, controls, evidence and guard infrastructure is adapted from
contract-impact-analyzer at `Releases/DC/contract-impact-analyzer` commit `ea02f31` (read with `git show`, never written
there), which in turn adapts streaming-reference-platform and data-contracts-toolkit. Names were changed
(`contract-impact-analyzer` to `table-diff-verifier`, `CIA_` to `TDV_`), and then the files below were changed for this
project. The SHA-256 is that of the origin file at `ea02f31`.

What changed beyond names:

- `compose.yaml`, `Dockerfile`, `Makefile`: new services (`postgres`, `secrets`), no `gen` and no dbt, a database stack for
  every test run, `readme-check` and `fixtures-check` targets.
- `scripts/check_compose.py`, `tests/infra/test_check_compose.py`, `tests/infra/negative/`: `postgres` and `secrets` in the
  policy, `postgres` run as its own user, published ports refused unless on loopback, the secrets volume mounted only by
  `dev` and `postgres` (read-only) and written only by `secrets`, `gen` removed; two new rendered negatives
  (`postgres_mounts`, `published_port_not_loopback`).
- `scripts/stack.sh`, `scripts/check_stack.sh`, `scripts/docker_facts.sh`, `scripts/run_exclusive.sh`: the stack holds postgres
  as well; a project's volumes go with its containers (a fresh database each start); another project's dev or postgres container
  is another runner.
- `scripts/evidence.py`: the pins recorded are psycopg, jsonschema, pytest and the database image (no toolkit wheel).
- `scripts/m1_controls.sh`, `scripts/controls.sh`: new controls, and `db_control`, which runs a pytest node against a
  database stack started from the mutated clone.
- Left out until M2: `oracle/check.py`, the oracle isolation and hardening tests, the commit-order test, `m2` and `m3`
  controls. `scripts/run_host_tests.sh` lists the host tests that exist.

| Origin file (at `ea02f31`) | SHA-256 | Present here (adapted) |
|---|---|---|
| `Dockerfile` | `8caade6919640af64bd49d6516aba6596dc7b5044436789c2de343e057667cf3` | yes |
| `compose.yaml` | `3b0a68e55b094f79153a112ab8c74624893228a6aaac9234620e5c51fe98697d` | yes |
| `Makefile` | `4dc43ae03869fa1e9b6fcad00a64bdd7fe3fb6d6b09b9abfbb22e8bee22bfa50` | yes |
| `.gitignore` | `5771ca04a6a01647fc235a017bfcd70284755ed3320d8b0c4eba7278fffe116a` | yes |
| `.dockerignore` | `45d6522a400fe3b8656db34a26274ddfba826c498d4bfe1175a3fd30fe45f413` | yes |
| `scripts/build_images.sh` | `1e7896b92cdc90b22ed91e6abab259c7640e565bcff5bf37a190d3b69c79a69e` | yes |
| `scripts/check_compose.py` | `44eb6f0628455b4fc86ffddebb5793ab5c35e0f58f4964b2137a326d344945d7` | yes |
| `scripts/check_readme.sh` | `8b685ee26e35c2ae3be72e26bffd61af532a5b4d94c052d67886b11ee5082fc0` | yes |
| `scripts/check_stack.sh` | `188fd75173e955f5fac245ff087c08c4e2005c8f1db053a6d3c952696d2d6a89` | yes |
| `scripts/controls.sh` | `ea88a25150d37f208dff0444e8c4c6e5e0146289e400b1a5d2808dbe11a74ade` | yes |
| `scripts/docker_facts.sh` | `3bd884711627dc323047e80cf1766c667097b4a3764d2087e162ebe082a376ff` | yes |
| `scripts/evidence.py` | `a5f1d7788a44cfcc320679130874a79d493fdfd17d3fdd6e9a4e7e812fdf2869` | yes |
| `scripts/facts.py` | `0672df45e539e01628b11dff7f7eeaf19b5efc05dca104d348201e326a5703c2` | yes |
| `scripts/lib_teardown.sh` | `0871fdedcdad9f899e85df54a1ebdc76849e68b69f460ac3c140a38b403017a7` | yes |
| `scripts/repeat_pytest.sh` | `a07421919239563a9dd36beb90981cd6b3f0c88e6829fee7c2c0c3703f3ca71b` | yes |
| `scripts/run_exclusive.sh` | `74cf7d27f438e7f4df3b207bb5553f82d4cfbbc5180d777ed710eba9bf80e726` | yes |
| `scripts/run_host_tests.sh` | `b334df8449f851e493e85b20fc2b0a64717f002e562b6f39c77a67c760e6036c` | yes |
| `scripts/run_project.sh` | `b6de1dea215bb52d658b201d7d2cda28a4f30200498aac2efed4dd730b206ab3` | yes |
| `scripts/scratch.sh` | `ca7fac17d11042528b1f9d56a8e2ab82ed4279400c4be87249415aab802ddf3c` | yes |
| `scripts/stack.sh` | `10f6deea53f2e8f03c85a4331bf8708fbd11e58ca9887d3f8188b6211abcbfc4` | yes |
| `tests/infra/test_check_compose.py` | `64f27f93e4350da04844d4125f62c195147cbde28da25d2fc52395547bca03c5` | yes |
| `tests/infra/test_check_readme.sh` | `41402b0a1a14b764be08eaac3662e0bfaab547c31f9e66b4346f1b02a9c467f7` | yes |
| `tests/infra/test_check_stack.sh` | `1c880e9160fbdc1a0e0f114b2eadf5c2f3009a117b838a53da1497fb25eee2bd` | yes |
| `tests/infra/test_control_targets.sh` | `cb77489be8eb0541eb5f12013837ab9942588f262f2601e31a2c20facaf9b522` | yes |
| `tests/infra/test_errexit.sh` | `3f7ba3ca647fa5eaff040d0c875c898750cf6605658f79001c7077e27612c962` | yes |
| `tests/infra/test_evidence.py` | `e5d5bde8bd9a4796090d5b0f474123316a109bc3783554446f46f8be1877b20c` | yes |
| `tests/infra/test_evidence_files.sh` | `40c405ab2bdca35b5897ed5f5b20e9759d247b5fb4f303844baa59210b2ad27d` | yes |
| `tests/infra/test_repeat_pytest.sh` | `1fe108ebb89a0322a764851a95a67ac362c2ca8a61d3099a5b5de076b6706c93` | yes |
| `tests/infra/test_run_exclusive.sh` | `d141b75a6c9f99812ee74a2b98dfdc00285a1a86a9216b7bae8310e77b887ad0` | yes |
| `tests/infra/test_run_project.sh` | `f0c8b628523e710dd45975617d5d64cb482ec97473a4cb3c8e0994e7361e9e51` | yes |
| `tests/infra/test_scratch.sh` | `2511bb3d2b3692073e6cc7d871142d48d86eee8e1dad904eca14f430229a66c5` | yes |
| `tests/infra/test_teardown.sh` | `c662df096f324a429e00d067be981572479b259651573a3d464a2169be7d413c` | yes |
| `tests/infra/test_tracked_files.sh` | `00a0098b4687e21ed6d4ca5e51c5f57dfdec5fb025a118b27fa82b7d26f37aba` | yes |
| `tests/test_text_hygiene.py` | `9ab3fea07f3e28ed4ebdcb7140bf408c07b9d6b00d5c5dcb3d3e0b27b6a3a6ec` | yes |
| `tests/test_no_line_splitting.py` | `3b8451025d2202ab50ee5f6b9bfebd130c57e1084ffc6f9be8dd077c49aeb1fd` | yes |
| `oracle/manifest.py` | `f75e13434cb685d80d7970bc3228fc2cc324e40ed1c410821dbafb8637a76aec` | yes |
| `tests/infra/negative/bind_outside_repo.yaml` | `39e134a567a7b05b65ee4affa34cf77428a5d2e97fb60809ddbd3c33e71374d5` | yes |
| `tests/infra/negative/cap_add.yaml` | `e8d91f5956dbb210b7a103700c7849484405bafbbfa339c2c7fc67f01abea5fd` | yes |
| `tests/infra/negative/docker_socket.yaml` | `db10105243a9f77b73fcaa0b2dea8d8a831cd2c1b5a03da0289cced9180ec1e4` | yes |
| `tests/infra/negative/host_network.yaml` | `3dbff686ff519b60e3be16da943c978b03b9f10cc480aee53dfab54ea557fc7b` | yes |
| `tests/infra/negative/oracle_mounts.yaml` | `fd17baf0da8fa816f398bc420a4605d4b031dcfac52b588f6ba380c8408184d5` | yes |
| `tests/infra/negative/over_budget.yaml` | `b4a1452d772de1cf5ecd347df2f087c0ad19cccfb9c75fc528150a2c2aff0533` | yes |
| `tests/infra/negative/privileged.yaml` | `6faffdc896eb0a3b8421dbe900e66e59dc3af684ddbae64db3d3e31475270b09` | yes |
| `tests/infra/negative/repo_mount.yaml` | `49c5a181d5d2ccaf534ffb4a16a39d8c8a07bc19389c2002d3ceb8b629de79b9` | yes |
| `tests/infra/negative/swap_not_capped.yaml` | `1add527a562140980b80e16561c86b106bb38dcdd08e786c15cd7419aec2b7ed` | yes |
| `tests/infra/negative/unlabelled.yaml` | `0841aebb7a6686d1fe5db2dc13bcd8ea0124f50fa99cf347bb3be3b2618570b8` | yes |
| `tests/infra/negative/user_mismatch.yaml` | `1e3a52bdf8659f91a65cd9a61b421ce483655ffaf6746b73a71eac471bd3a53b` | yes |
