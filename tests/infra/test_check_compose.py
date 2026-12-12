"""scripts/check_compose.py, driven through its command line on facts directories (adapted from contract-impact-analyzer).

The valid configuration is the live `docker compose config` of this checkout, rendered on the
host by scripts/docker_facts.sh just before the run (`make test-py` passes the facts directory
in TDV_FACTS), so the tests cannot drift from compose.yaml. Each test mutates a copy and checks
the reason the checker reports.
"""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CHECKER = REPO / "scripts" / "check_compose.py"
sys.path.insert(0, str(REPO / "scripts"))
import check_compose  # noqa: E402

if not os.environ.get("TDV_FACTS"):
    pytest.fail("TDV_FACTS is not set; run these tests through `make test-py`", pytrace=False)
FACTS = REPO / os.environ["TDV_FACTS"]
VALID = json.loads((FACTS / "compose.json").read_bytes())
# The facts may come from a dirty tree while a developer iterates; the rules are tested on a clean one.
HOST = {**json.loads((FACTS / "host.json").read_bytes()), "git_dirty": False}
ROOT = HOST["repo_root"]
NEGATIVES = ["bind_outside_repo", "cap_add", "docker_socket", "host_network", "oracle_mounts", "over_budget",
             "postgres_mounts", "privileged", "published_port_not_loopback", "repo_mount", "shared_image_tag",
             "swap_not_capped", "unlabelled", "user_mismatch"]
FACT_NEGATIVES = ["container_replaced", "dirty_tree", "stack_not_running", "stale_image_tree"]
# The live project: the interactive one, or this run's project (KTD2).
LIVE = VALID["name"]
MIB = 1024**2


SERVICES = ["dev", "oracle", "postgres"]


def mounts_of(service, project=None):
    """The running container's Mounts as docker inspect reports them for the compose service's volumes."""
    found = []
    for m in VALID["services"][service].get("volumes") or []:
        if m["type"] == "volume":
            found.append({"Type": "volume", "Name": f"{project or LIVE}_{m['source']}", "Source": f"/var/lib/docker/{m['source']}",
                          "Destination": m["target"], "RW": not m.get("read_only")})
        else:
            found.append({"Type": "bind", "Source": m["source"], "Destination": m["target"], "RW": not m.get("read_only")})
    return found


def container(service, n=1, project=LIVE, repo="table-diff-verifier", cpus=None, mib=None):
    svc = VALID["services"][service]
    mem = mib * MIB if mib is not None else int(svc["mem_limit"])
    return {
        "Id": f"{project}-{service}-{n}-id",
        "Image": f"sha256:image-{service}",
        "Name": f"/{project}-{service}-{n}",
        "Config": {
            "User": svc["user"],
            "Labels": {
                "com.docker.compose.project": project,
                "com.docker.compose.service": service,
                "jobs.team": "dc",
                "jobs.repo": repo,
            },
        },
        "HostConfig": {
            "NanoCpus": int(float(cpus if cpus is not None else svc["cpus"]) * 1e9),
            "Memory": mem,
            "MemorySwap": mem,
            "Privileged": False,
            "CapAdd": None,
            "NetworkMode": f"{project}_default",
            "PidMode": "",
            "IpcMode": "private",
            "UTSMode": "",
            "UsernsMode": "",
            "CgroupnsMode": "private",
            "SecurityOpt": None,
            "Devices": None,
            "DeviceCgroupRules": None,
            "Sysctls": None,
            "CgroupParent": "",
        },
        "Mounts": mounts_of(service, project),
        "State": {"StartedAt": f"2026-10-14T07:00:0{n}.000000000Z"},
        "RestartCount": 0,
    }


def default_uid(c):
    postgres = c["Config"]["Labels"]["com.docker.compose.service"] == "postgres"
    return check_compose.POSTGRES_UID if postgres else HOST["uid"]


def process_entry(c, uid=None, events=None):
    return {
        "service": c["Config"]["Labels"]["com.docker.compose.service"],
        "container_id": c["Id"],
        "memory_events": events or {"max": 0, "oom": 0, "oom_kill": 0},
        "procs": [{"pid": 10, "name": "main", "uid": default_uid(c) if uid is None else uid, "rss_kb": 1}],
    }


def running(services):
    containers = [container(s) for s in services]
    return containers, [process_entry(c) for c in containers]


REQUIRED = object()  # write the full set of negative controls
STACK = object()  # the valid running stack: dev and the oracle, with their process facts


def baseline_of(containers, project=LIVE):
    """The identity lines scripts/stack.sh up would have recorded for the run project's containers."""
    lines = []
    for c in containers:
        labels = c["Config"]["Labels"]
        if labels["com.docker.compose.project"] == project:
            lines.append(f"{labels['com.docker.compose.service']} {c['Id']} {c['State']['StartedAt']} "
                         f"{c['RestartCount']}")
    return "\n".join(sorted(lines)) + "\n"


def images_of(containers, tree=None):
    tree = HOST["git_tree"] if tree is None else tree
    return [{"Id": c["Image"], "Config": {"Labels": {"jobs.tree": tree}}} for c in containers]


def write_facts(tmp_path, config, containers=STACK, procs=(), negatives=REQUIRED, images=None, baseline=None):
    """`images` and `baseline` default to what a correctly started stack leaves; baseline False omits the file."""
    if containers is STACK:
        containers, procs = running(SERVICES)
    facts = tmp_path / "facts"
    facts.mkdir()
    (facts / "compose.json").write_text(json.dumps(config), "utf-8")
    (facts / "host.json").write_text(json.dumps(HOST), "utf-8")
    (facts / "containers.json").write_text(json.dumps(list(containers)), "utf-8")
    (facts / "processes.jsonl").write_text("".join(json.dumps(p) + "\n" for p in procs), "utf-8")
    (facts / "images.json").write_text(json.dumps(images_of(containers) if images is None else images), "utf-8")
    if baseline is not False:
        (facts / "baseline.txt").write_text(baseline_of(containers) if baseline is None else baseline, "utf-8")
    if negatives is REQUIRED:
        negatives = all_negatives()
    if negatives is not None:
        (facts / "negative").mkdir()
        for reason, cfg in negatives.items():
            (facts / "negative" / f"{reason}.json").write_text(json.dumps(cfg), "utf-8")
    return facts


def run(facts, repo=REPO):
    return subprocess.run([sys.executable, str(CHECKER), "--facts", str(facts), "--repo", str(repo)],
                          capture_output=True, text=True)


def mutated(change):
    cfg = copy.deepcopy(VALID)
    change(cfg)
    return cfg


def svc(name, **changes):
    def change(cfg):
        cfg["services"][name].update(changes)

    return change


def add_volume(service, source, target="/x", kind="bind"):
    def change(cfg):
        cfg["services"][service].setdefault("volumes", []).append({"type": kind, "source": source, "target": target})

    return change


def top_level(kind, name, spec):
    def change(cfg):
        cfg.setdefault(kind, {})[name] = {"labels": dict(check_compose.LABELS), **spec}

    return change


def drop_labels(cfg):
    del cfg["services"]["dev"]["labels"]


def unlabel_network(cfg):
    del cfg["networks"]["default"]["labels"]


def oracle_from_an_unpinned_image(cfg):
    del cfg["services"]["oracle"]["build"]
    cfg["services"]["oracle"]["image"] = "python:3.12"


def extra_service(cfg):
    cfg["services"]["redis"] = copy.deepcopy(cfg["services"]["dev"])


def all_negatives():
    """The negative controls a passing run needs, each failing for its own reason."""
    return {
        "bind_outside_repo": mutated(add_volume("dev", "/home")),
        "cap_add": mutated(svc("dev", cap_add=["NET_ADMIN"])),
        "docker_socket": mutated(add_volume("dev", "/var/run/docker.sock", "/var/run/docker.sock")),
        "host_network": mutated(svc("dev", network_mode="host")),
        "oracle_mounts": mutated(add_volume("oracle", f"{ROOT}/src", "/oracle/extra")),
        "over_budget": mutated(svc("dev", mem_limit=str(5 * 1024 * MIB), memswap_limit=str(5 * 1024 * MIB))),
        "postgres_mounts": mutated(add_volume("postgres", f"{ROOT}/src", "/db/extra")),
        "privileged": mutated(svc("dev", privileged=True)),
        "published_port_not_loopback": mutated(svc("postgres", ports=[{"target": 5432, "published": "5432", "protocol": "tcp"}])),
        "repo_mount": mutated(add_volume("postgres", ROOT, "/repo")),
        "shared_image_tag": mutated(svc("dev", image="dc-table-diff-verifier-dev:local")),
        "swap_not_capped": mutated(svc("dev", memswap_limit=str(2 * 1280 * MIB))),
        "unlabelled": mutated(drop_labels),
        "user_mismatch": mutated(svc("dev", user="0:0")),
    }


def test_the_live_config_tags_every_built_image_with_this_runs_tag():
    tag = LIVE.removeprefix("dc-table-diff-verifier-")
    assert tag.startswith("run-")
    built = {n: s["image"] for n, s in VALID["services"].items() if "build" in s}
    assert built == {n: f"dc-table-diff-verifier-{n}:{tag}" for n in ("dev", "oracle", "secrets")}


def test_the_live_config_has_the_four_capped_services():
    """KTD2: postgres at 1.00 CPU and 1024m, dev at 1.00 and 1280m, the oracle at 0.20 and 256m, the one-shot secrets at
    0.10 and 64m; swap equal; dev, the oracle and secrets run as the host user, postgres as postgres; only dev mounts
    the repo."""
    dev, oracle, postgres, secrets = (VALID["services"][name] for name in ("dev", "oracle", "postgres", "secrets"))
    assert set(VALID["services"]) == {"dev", "oracle", "postgres", "secrets"}
    for service, limits in ((dev, (1.0, 1280)), (postgres, (1.0, 1024)), (oracle, (0.2, 256)), (secrets, (0.1, 64))):
        assert (float(service["cpus"]), int(service["mem_limit"]), int(service["memswap_limit"])) == \
            (limits[0], limits[1] * MIB, limits[1] * MIB)
    assert dev["user"] == oracle["user"] == secrets["user"] == f"{HOST['uid']}:{HOST['gid']}" and postgres["user"] == "postgres"
    assert [(m["type"], m["source"], m["target"]) for m in dev["volumes"]] == [("bind", ROOT, "/workspace"),
                                                                            ("volume", "secrets", "/secrets")]
    assert all(s["profiles"] == ["tools"] for s in VALID["services"].values())


def test_postgres_mounts_only_its_wrapper_its_init_its_data_and_the_secrets_read_only():
    """KTD2: no repo root; the wrapper and init directory read-only; the secrets volume read-only; no port published."""
    postgres = VALID["services"]["postgres"]
    mounts = {((os.path.relpath(m["source"], ROOT) if m["type"] == "bind" else m["source"]), m["target"]): bool(m.get("read_only"))
              for m in postgres["volumes"]}
    assert mounts == {**check_compose.POSTGRES_BINDS, **check_compose.POSTGRES_VOLUMES}
    assert not postgres.get("ports") and "@sha256:" in postgres["image"]


def test_only_dev_and_postgres_mount_the_secrets_volume_and_only_secrets_writes_it():
    users = {n: [m for m in s.get("volumes") or [] if m.get("source") == "secrets"] for n, s in VALID["services"].items()}
    assert {n for n, ms in users.items() if ms} == {"dev", "postgres", "secrets"}
    assert all(m.get("read_only") for n in ("dev", "postgres") for m in users[n])
    assert not any(m.get("read_only") for m in users["secrets"])
    assert VALID["services"]["secrets"]["network_mode"] == "none"


def test_a_running_container_without_network_passes_only_as_a_no_network_service(tmp_path):
    containers, procs = running(SERVICES)
    victim = next(c for c in containers if c["Config"]["Labels"]["com.docker.compose.service"] == "dev")
    victim["HostConfig"]["NetworkMode"] = "none"
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert result.returncode == 1
    assert "FAIL shared_namespace: container" in result.stdout and "NetworkMode: none" in result.stdout


def test_live_config_passes(tmp_path):
    result = run(write_facts(tmp_path, VALID))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "dev: 1.00 CPUs, 1280 MiB" in result.stdout
    assert "tools: 2.20 CPUs, 2560 MiB" in result.stdout
    assert "postgres: 1.00 CPUs, 1024 MiB" in result.stdout
    assert "containers: 3 checked" in result.stdout
    assert "running dc total: 2.20 CPUs, 2560 MiB" in result.stdout
    for reason in NEGATIVES + FACT_NEGATIVES:
        assert f"negative {reason}: failed as expected" in result.stdout
    assert result.stdout.count("failed as expected") == len(NEGATIVES) + len(FACT_NEGATIVES)


def test_the_required_negatives_are_the_rendered_overlays():
    """Every required negative has an overlay under tests/infra/negative/, and nothing else is there."""
    overlays = {p.stem for p in (REPO / "tests" / "infra" / "negative").glob("*.yaml")}
    assert overlays == check_compose.RENDERED_NEGATIVES == set(NEGATIVES)
    assert set(FACT_NEGATIVES) == check_compose.FACT_NEGATIVES
    assert check_compose.REQUIRED_NEGATIVES == overlays | set(FACT_NEGATIVES)
    rendered = {p.stem for p in (FACTS / "negative").glob("*.json")}
    assert rendered == overlays


@pytest.mark.parametrize(
    ("reason", "change"),
    [
        ("unlabelled", drop_labels),
        ("unlabelled", unlabel_network),
        ("unlabelled", lambda cfg: cfg["services"]["oracle"]["labels"].pop("jobs.repo")),
        ("privileged", svc("dev", privileged=True)),
        ("docker_socket", add_volume("dev", "/var/run/docker.sock", "/var/run/docker.sock")),
        ("docker_socket", add_volume("oracle", "/run/docker.sock", "/s")),
        ("over_budget", svc("dev", mem_limit=str(5 * 1024 * MIB), memswap_limit=str(5 * 1024 * MIB))),
        ("over_budget", svc("dev", cpus=2.9)),
        ("missing_limit", lambda cfg: cfg["services"]["dev"].pop("mem_limit")),
        ("missing_limit", lambda cfg: cfg["services"]["oracle"].pop("cpus")),
        ("swap_not_capped", lambda cfg: cfg["services"]["dev"].pop("memswap_limit")),
        ("swap_not_capped", svc("dev", memswap_limit=str(2 * 1280 * MIB))),
        ("swap_not_capped", svc("oracle", memswap_limit="-1")),
        ("shared_image_tag", svc("dev", image="dc-table-diff-verifier-dev:local")),
        ("shared_image_tag", svc("oracle", image="dc-table-diff-verifier-oracle:unset")),
        ("shared_image_tag", svc("secrets", image="dc-table-diff-verifier-secrets")),
        ("shared_image_tag", svc("dev", image="dc-table-diff-verifier-dev:run-ci-20261014t000000z-abcdef")),
        ("user_mismatch", svc("dev", user="0:0")),
        ("user_mismatch", svc("oracle", user="root")),
        ("user_mismatch", lambda cfg: cfg["services"]["dev"].pop("user")),
        ("host_network", svc("dev", network_mode="host")),
        ("shared_namespace", svc("dev", network_mode="service:oracle")),
        ("shared_namespace", svc("dev", network_mode="container:abc")),
        ("host_namespace", svc("dev", pid="host")),
        ("host_namespace", svc("dev", ipc="host")),
        ("host_namespace", svc("dev", uts="host")),
        ("host_namespace", svc("dev", userns_mode="host")),
        ("host_namespace", svc("dev", cgroup="host")),
        ("shared_namespace", svc("dev", pid="container:abc")),
        ("cap_add", svc("dev", cap_add=["NET_ADMIN"])),
        ("security_opt", svc("dev", security_opt=["seccomp:unconfined"])),
        ("devices", svc("dev", devices=[{"source": "/dev/sda", "target": "/dev/sda", "permissions": "rwm"}])),
        ("devices", svc("dev", device_cgroup_rules=["b 8:* rmw"])),
        ("sysctls", svc("dev", sysctls={"net.ipv4.ip_forward": "1"})),
        ("cgroup_parent", svc("dev", cgroup_parent="/system.slice")),
        ("disallowed_key", svc("dev", oom_kill_disable=True)),
        ("published_port_not_loopback", svc("dev", ports=[{"target": 80, "published": "8080", "protocol": "tcp"}])),
        ("port_published", svc("dev", ports=[{"target": 80, "published": "8080", "host_ip": "127.0.0.1", "protocol": "tcp"}])),
        ("bind_outside_repo", add_volume("dev", "/home")),
        ("bind_outside_repo", add_volume("dev", ROOT + "-sibling")),
        ("bind_outside_repo", top_level("volumes", "etc", {"driver": "local",
                                                           "driver_opts": {"type": "none", "o": "bind",
                                                                           "device": "/etc"}})),
        ("bind_outside_repo", top_level("volumes", "disk", {"driver": "local",
                                                            "driver_opts": {"type": "ext4", "device": "/dev/sda1"}})),
        ("bind_outside_repo", top_level("secrets", "shadow", {"file": "/etc/shadow"})),
        ("bind_outside_repo", top_level("configs", "passwd", {"file": "/etc/passwd"})),
        ("docker_socket", top_level("volumes", "sock", {"driver": "local",
                                                        "driver_opts": {"o": "bind",
                                                                        "device": "/var/run/docker.sock"}})),
        ("privileged", lambda cfg: cfg["services"]["dev"]["build"].update(privileged=True)),
        ("host_network", lambda cfg: cfg["services"]["dev"]["build"].update(network="host")),
        ("disallowed_key", lambda cfg: cfg["services"]["dev"]["build"].update(ssh=["default"])),
        ("unpinned_image", oracle_from_an_unpinned_image),
        ("unknown_service", extra_service),
        ("missing_service", lambda cfg: cfg["services"].pop("oracle")),
        ("profile_mismatch", svc("dev", profiles=["core"])),
        ("profile_mismatch", lambda cfg: cfg["services"]["oracle"].pop("profiles")),
        ("project_name", lambda cfg: cfg.update(name="other")),
        ("project_name", lambda cfg: cfg.update(name="dc-table-diff-verifier-run-ci")),
        ("project_name", lambda cfg: cfg.update(name="dc-table-diff-verifier-run-ci-20261014t000000z-abcdef\n")),
        ("external_resource", top_level("volumes", "shared", {"name": "someone-elses", "external": True})),
        ("external_resource", lambda cfg: cfg["networks"]["default"].update(external=True)),
        ("repo_mount", add_volume("oracle", ROOT, "/repo")),
        ("repo_mount", add_volume("oracle", ROOT + "/", "/repo")),
        ("repo_mount", add_volume("oracle", str(Path(ROOT).parent), "/parent")),
        ("oracle_mounts", add_volume("oracle", f"{ROOT}/src", "/oracle/extra")),
        ("oracle_mounts", lambda cfg: cfg["services"]["oracle"]["volumes"][0].update(read_only=False)),
        ("oracle_mounts", lambda cfg: cfg["services"]["oracle"]["volumes"].pop()),
        ("oracle_mounts", lambda cfg: cfg["services"]["oracle"]["volumes"][1].update(target="/oracle/bin2")),
        ("oracle_mounts", lambda cfg: cfg["services"]["oracle"]["volumes"][-1].update(source=f"{ROOT}/fixtures")),
        ("repo_mount", add_volume("postgres", ROOT, "/repo")),
        ("postgres_mounts", add_volume("postgres", f"{ROOT}/src", "/db/extra")),
        ("postgres_mounts", lambda cfg: next(m for m in cfg["services"]["postgres"]["volumes"] if m["target"] == "/db/entrypoint.sh")
         .update(read_only=False)),
        ("postgres_mounts", lambda cfg: next(m for m in cfg["services"]["postgres"]["volumes"] if m["target"] == "/var/lib/postgresql")
         .update(read_only=True)),
        ("postgres_mounts", lambda cfg: cfg["services"]["postgres"]["volumes"].pop()),
        ("secrets_mounts", lambda cfg: next(m for m in cfg["services"]["postgres"]["volumes"] if m["target"] == "/secrets")
         .update(read_only=False)),
        ("secrets_mounts", lambda cfg: next(m for m in cfg["services"]["dev"]["volumes"] if m["target"] == "/secrets")
         .update(read_only=False)),
        ("secrets_mounts", add_volume("oracle", "secrets", "/secrets", "volume")),
        ("secrets_mounts", add_volume("oracle", "secrets", "/elsewhere", "volume")),
        ("secrets_mounts", lambda cfg: cfg["services"]["secrets"]["volumes"].append(
            {"type": "volume", "source": "pgdata", "target": "/var/lib/postgresql"})),
        ("user_mismatch", svc("postgres", user=f"{HOST['uid']}:{HOST['gid']}")),
        ("no_network_service", svc("secrets", network_mode="bridge")),
        ("no_network_service", lambda cfg: cfg["services"]["secrets"].pop("network_mode")),
        ("host_network", svc("secrets", network_mode="host")),
        ("disallowed_key", svc("dev", network_mode="none")),
        ("disallowed_key", svc("secrets", network_mode="bridge")),
        ("shared_namespace", svc("secrets", network_mode="container:abc")),
    ],
)
def test_violation_fails_with_its_reason(tmp_path, reason, change):
    result = run(write_facts(tmp_path, mutated(change)))
    assert result.returncode == 1
    assert f"FAIL {reason}:" in result.stdout


def test_bind_and_secret_inside_repo_pass(tmp_path):
    def change(cfg):
        add_volume("dev", f"{ROOT}/docs")(cfg)
        top_level("secrets", "local", {"file": f"{ROOT}/README.md"})(cfg)

    result = run(write_facts(tmp_path, mutated(change)))
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize(
    ("dockerfile", "unpinned"),
    [
        ("FROM python:3.12-slim AS base\n", "python:3.12-slim"),
        ("FROM --platform=linux/amd64 python:3.12-slim\n", "python:3.12-slim"),
        ("from python@sha256:" + "a" * 64 + " as base\nFROM base AS dev\nFROM base2\n", "base2"),
    ],
)
def test_unpinned_dockerfile_base_fails(tmp_path, dockerfile, unpinned):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Dockerfile").write_text(dockerfile, "utf-8")
    result = run(write_facts(tmp_path, VALID), repo=repo)
    assert result.returncode == 1
    assert f"FAIL unpinned_image: dev builds FROM {unpinned}" in result.stdout


def test_pinned_multistage_dockerfile_passes(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    pin = "@sha256:" + "b" * 64
    (repo / "Dockerfile").write_text(f"FROM python{pin} AS base\nFROM base AS dev\nFROM python{pin} AS oracle\n",
                                     "utf-8")
    result = run(write_facts(tmp_path, VALID), repo=repo)
    assert result.returncode == 0, result.stdout


# The running stack, judged in total.

def test_running_dev_oracle_and_postgres_pass(tmp_path):
    containers, procs = running(SERVICES)
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "containers: 3 checked" in result.stdout
    assert "running dc total: 2.20 CPUs, 2560 MiB" in result.stdout


def test_other_dc_repo_containers_count_toward_the_budget(tmp_path):
    """The stack (2.20, 2560) plus another repo's 0.90 CPUs and 2560 MiB is 3.10 CPUs and 5120 MiB: over."""
    containers, procs = running(SERVICES)
    other = container("dev", project="dc-other-repo", repo="other-repo", cpus=0.9, mib=2560)
    result = run(write_facts(tmp_path, VALID, containers + [other], procs))
    assert "FAIL over_budget_running: dc containers hold 3.10 CPUs and 5120 MiB" in result.stdout, result.stdout
    assert result.returncode == 1
    assert "containers: 3 checked" in result.stdout
    assert "unknown_container" not in result.stdout and "container_user_mismatch" not in result.stdout


def test_other_dc_repo_containers_exactly_at_the_budget_pass(tmp_path):
    """The budget is inclusive: 3.00 CPUs and 5120 MiB in total pass, one MiB or 0.01 CPU more fails."""
    containers, procs = running(SERVICES)
    at = container("dev", project="dc-other-repo", repo="other-repo", cpus=0.8, mib=2560)
    result = run(write_facts(tmp_path, VALID, containers + [at], procs))
    assert "running dc total: 3.00 CPUs, 5120 MiB" in result.stdout
    assert "FAIL over_budget_running" not in result.stdout, result.stdout
    assert result.returncode == 0, result.stdout
    for cpus, mib in ((0.81, 2560), (0.8, 2561)):
        over = container("dev", project="dc-other-repo", repo="other-repo", cpus=cpus, mib=mib)
        tmp = tmp_path / f"{cpus}-{mib}"
        tmp.mkdir()
        result = run(write_facts(tmp, VALID, containers + [over], procs))
        assert result.returncode == 1 and "FAIL over_budget_running:" in result.stdout, result.stdout


def test_uncapped_container_of_another_dc_repo_fails(tmp_path):
    containers, procs = running(SERVICES)
    other = container("dev", project="dc-other-repo", repo="other-repo")
    other["HostConfig"].update(NanoCpus=0, Memory=0, MemorySwap=0)
    result = run(write_facts(tmp_path, VALID, containers + [other], procs))
    assert result.returncode == 1
    assert "FAIL uncapped_running: dc-other-repo-dev-1 runs without a CPU or memory limit" in result.stdout


def test_containers_of_another_project_of_this_repo_count_only_toward_the_budget(tmp_path):
    """A second project of this repo (the interactive stack beside a run) is not judged as this
    run's, but its limits still count."""
    containers, procs = running(SERVICES)
    other = container("oracle", project="dc-table-diff-verifier-run-negctl-20261014t000000z-abcdef")
    result = run(write_facts(tmp_path, VALID, containers + [other], procs))
    assert result.returncode == 0, result.stdout
    assert "containers: 3 checked" in result.stdout
    assert "running dc total: 2.40 CPUs, 2816 MiB" in result.stdout


def test_two_containers_of_one_service_are_each_checked(tmp_path):
    first, second = container("dev", 1), container("dev", 2)
    result = run(write_facts(tmp_path, VALID, [first, second], [process_entry(first), process_entry(second, uid=0)]))
    assert result.returncode == 1
    assert f"FAIL container_user_mismatch: {LIVE}-dev-2 pid 10" in result.stdout
    assert f"{LIVE}-dev-1 pid" not in result.stdout


@pytest.mark.parametrize("counter", ["max", "oom", "oom_kill"])
def test_memory_limit_hit_fails(tmp_path, counter):
    containers, procs = running(SERVICES)
    procs[1]["memory_events"][counter] = 3
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert result.returncode == 1
    assert f"FAIL memory_limit_hit: {LIVE}-oracle-1 memory.events {counter}=3" in result.stdout


def test_missing_memory_events_fails(tmp_path):
    containers, procs = running(SERVICES)
    del procs[0]["memory_events"]
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert result.returncode == 1
    assert f"FAIL memory_limit_hit: {LIVE}-dev-1 has no memory.events" in result.stdout


def host_config(**changes):
    def change(c):
        c["HostConfig"].update(changes)

    return change


@pytest.mark.parametrize(
    ("reason", "change"),
    [
        ("container_limit_mismatch", host_config(Memory=2 * 1024 * MIB, MemorySwap=2 * 1024 * MIB)),
        ("container_limit_mismatch", host_config(NanoCpus=int(0.5e9))),
        ("swap_not_capped", host_config(MemorySwap=-1)),
        ("privileged", host_config(Privileged=True)),
        ("host_network", host_config(NetworkMode="host")),
        ("shared_namespace", host_config(NetworkMode="container:abc")),
        ("cap_add", host_config(CapAdd=["SYS_ADMIN"])),
        ("host_namespace", host_config(PidMode="host")),
        ("host_namespace", host_config(IpcMode="host")),
        ("host_namespace", host_config(UTSMode="host")),
        ("host_namespace", host_config(UsernsMode="host")),
        ("host_namespace", host_config(CgroupnsMode="host")),
        ("shared_namespace", host_config(PidMode="container:abc")),
        ("security_opt", host_config(SecurityOpt=["seccomp=unconfined"])),
        ("devices", host_config(Devices=[{"PathOnHost": "/dev/sda", "PathInContainer": "/dev/sda"}])),
        ("devices", host_config(DeviceCgroupRules=["b 8:* rmw"])),
        ("sysctls", host_config(Sysctls={"net.ipv4.ip_forward": "1"})),
        ("cgroup_parent", host_config(CgroupParent="/system.slice")),
        ("docker_socket", lambda c: c["Mounts"].append(
            {"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock"})),
        ("bind_outside_repo", lambda c: c["Mounts"].append({"Type": "bind", "Source": "/home", "Destination": "/h"})),
        ("secrets_mounts", lambda c: next(m for m in c["Mounts"] if m.get("Name", "").endswith("_secrets")).update(RW=True)),
        ("port_published", host_config(PortBindings={"8081/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18081"}]})),
        ("container_restarted", lambda c: c.update(RestartCount=1)),
        ("uncapped_running", host_config(NanoCpus=0)),
        ("uncapped_running", host_config(Memory=0, MemorySwap=0)),
        ("unlabelled", lambda c: c["Config"]["Labels"].pop("jobs.team")),
        ("unknown_container", lambda c: c["Config"]["Labels"].update({"com.docker.compose.service": "redis"})),
    ],
)
def test_running_container_violation_fails(tmp_path, reason, change):
    containers, procs = running(SERVICES)
    change(containers[0])
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert result.returncode == 1
    assert f"FAIL {reason}:" in result.stdout


def test_the_identity_baseline_catches_a_restart_that_leaves_the_restart_count_at_zero(tmp_path):
    """`docker compose restart` keeps the container Id and RestartCount; only State.StartedAt moves."""
    containers, procs = running(SERVICES)
    recorded = baseline_of(containers)
    containers[0]["State"]["StartedAt"] = "2026-10-14T09:30:00.000000000Z"
    result = run(write_facts(tmp_path, VALID, containers, procs, baseline=recorded))
    assert result.returncode == 1
    assert "FAIL container_replaced: dev is [('" in result.stdout, result.stdout
    assert "oracle is" not in result.stdout.split("negative ")[0]


def test_a_recreated_container_fails_the_baseline(tmp_path):
    containers, procs = running(SERVICES)
    recorded = baseline_of(containers)
    containers[1]["Id"] = "recreated"
    procs[1]["container_id"] = "recreated"
    result = run(write_facts(tmp_path, VALID, containers, procs, baseline=recorded))
    assert result.returncode == 1
    assert "FAIL container_replaced: oracle is" in result.stdout, result.stdout


def test_a_baseline_container_that_stopped_fails(tmp_path):
    containers, procs = running(SERVICES)
    result = run(write_facts(tmp_path, VALID, containers[:1], procs[:1], baseline=baseline_of(containers)))
    assert "FAIL container_replaced: oracle was recorded at stack start and is no longer running" in result.stdout
    assert "FAIL stack_not_running: oracle: 0 running container(s), expected 1" in result.stdout
    assert result.returncode == 1


def test_a_container_the_stack_start_did_not_record_fails(tmp_path):
    containers, procs = running(SERVICES)
    result = run(write_facts(tmp_path, VALID, containers, procs, baseline=baseline_of(containers[:1])))
    assert "FAIL container_replaced: oracle runs but the stack start did not record it" in result.stdout, result.stdout
    assert result.returncode == 1


def test_no_baseline_fails(tmp_path):
    result = run(write_facts(tmp_path, VALID, baseline=False))
    assert result.returncode == 1
    assert "FAIL baseline_missing:" in result.stdout, result.stdout


def test_a_stack_that_is_not_running_fails(tmp_path):
    result = run(write_facts(tmp_path, VALID, containers=[], procs=[]))
    assert result.returncode == 1
    for service in ("dev", "oracle", "postgres"):
        assert f"FAIL stack_not_running: {service}: 0 running container(s), expected 1" in result.stdout
    assert "FAIL baseline_missing" not in result.stdout  # an empty baseline file exists; the stack is what is missing


@pytest.mark.parametrize("label", ["0" * 40, None])
def test_an_image_not_built_from_heads_tree_fails(tmp_path, label):
    containers, procs = running(SERVICES)
    images = images_of(containers)
    if label is None:
        del images[0]["Config"]["Labels"]["jobs.tree"]
    else:
        images[0]["Config"]["Labels"]["jobs.tree"] = label
    result = run(write_facts(tmp_path, VALID, containers, procs, images=images))
    assert result.returncode == 1
    assert "FAIL stale_image_tree: dev runs an image whose jobs.tree label is not HEAD's tree hash" in result.stdout
    assert "FAIL stale_image_tree: oracle" not in result.stdout


def test_the_upstream_database_image_is_not_judged_by_a_tree_label_but_a_built_image_is(tmp_path):
    containers, procs = running(SERVICES)
    images = images_of(containers)
    postgres = next(i for c, i in zip(containers, images) if c["Config"]["Labels"]["com.docker.compose.service"] == "postgres")
    del postgres["Config"]["Labels"]["jobs.tree"]
    result = run(write_facts(tmp_path, VALID, containers, procs, images=images))
    assert result.returncode == 0, result.stdout
    images = images_of(containers)
    images[0]["Config"]["Labels"]["jobs.tree"] = "0" * 40
    (tmp_path / "again").mkdir()
    result = run(write_facts(tmp_path / "again", VALID, containers, procs, images=images))
    assert result.returncode == 1 and "FAIL stale_image_tree: dev runs an image" in result.stdout


def test_a_service_that_may_not_see_the_secrets_volume_fails_wherever_it_mounts_it(tmp_path):
    containers, procs = running(SERVICES)
    oracle = next(c for c in containers if c["Config"]["Labels"]["com.docker.compose.service"] == "oracle")
    oracle["Mounts"].append({"Type": "volume", "Name": f"{LIVE}_secrets", "Source": "/v/secrets", "Destination": "/somewhere/else", "RW": False})
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert result.returncode == 1 and f"FAIL secrets_mounts: container {LIVE}-oracle-1 mounts the secrets volume outside its rights" in result.stdout


def test_the_postgres_healthcheck_probes_tcp_so_it_cannot_pass_during_the_images_socket_only_init():
    test = VALID["services"]["postgres"]["healthcheck"]["test"]
    assert test[:4] == ["CMD", "pg_isready", "-h", "127.0.0.1"], test


def test_the_compose_file_itself_probes_tcp_for_postgres_health():
    """Read from the file, not from rendered facts, so that a copy of the repo with its compose file changed is judged."""
    text = (REPO / "compose.yaml").read_text("utf-8")
    assert '["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "diff"]' in text


def test_a_dirty_working_tree_fails(tmp_path):
    """The code is bind-mounted, so an image labelled with HEAD's tree says nothing about a dirty tree."""
    facts = write_facts(tmp_path, VALID)
    (facts / "host.json").write_text(json.dumps({**HOST, "git_dirty": True}), "utf-8")
    result = run(facts)
    assert result.returncode == 1
    assert "FAIL dirty_tree: the working tree is not clean" in result.stdout, result.stdout
    assert "negative dirty_tree: the real facts already show dirty_tree" in result.stdout


def test_a_host_fact_without_git_dirty_fails_closed(tmp_path):
    facts = write_facts(tmp_path, VALID)
    (facts / "host.json").write_text(json.dumps({k: v for k, v in HOST.items() if k != "git_dirty"}), "utf-8")
    assert "FAIL dirty_tree:" in run(facts).stdout


def test_a_fact_negative_that_the_real_facts_already_show_proves_nothing(tmp_path):
    """The control is the real facts with one change; when they already fail that way, it must not count."""
    containers, procs = running(SERVICES)
    result = run(write_facts(tmp_path, VALID, containers, procs, images=images_of(containers, tree="0" * 40)))
    assert "negative stale_image_tree: the real facts already show stale_image_tree" in result.stdout
    assert result.returncode == 1


def test_uncapped_swap_is_reported_with_its_values(tmp_path):
    """The swap rule's own line, before any exit code: a control that disables it fails here."""
    result = run(write_facts(tmp_path, mutated(svc("dev", memswap_limit=str(2 * 1280 * MIB)))))
    assert "FAIL swap_not_capped: dev memswap_limit 2684354560 != mem_limit 1342177280" in result.stdout, result.stdout
    assert result.returncode == 1


def test_a_restarted_container_fails_with_its_count(tmp_path):
    containers, procs = running(SERVICES)
    containers[0]["RestartCount"] = 2
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert f"FAIL container_restarted: {LIVE}-dev-1 restarted 2 time(s); memory.events were reset" in result.stdout, \
        result.stdout
    assert result.returncode == 1


def test_process_running_as_another_uid_fails(tmp_path):
    containers, procs = running(SERVICES)
    procs[1]["procs"][0]["uid"] = 0
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert result.returncode == 1
    assert f"FAIL container_user_mismatch: {LIVE}-oracle-1 pid 10 (main) runs as uid 0" in result.stdout


def bootstrap(**changes):
    return {"pid": 11, "name": "runc:[2:INIT]", "uid": 0, "rss_kb": 1, "persisted": False, **changes}


def verdict(tmp_path, label, procs):
    directory = tmp_path / label
    directory.mkdir()
    containers, _ = running(SERVICES)
    return run(write_facts(directory, VALID, containers, procs))


def test_the_root_bootstrap_process_of_a_docker_exec_is_not_a_container_process_running_as_root(tmp_path):
    """The postgres healthcheck execs every few seconds; for an instant `runc:[2:INIT]` is root in the cgroup."""
    containers, procs = running(SERVICES)
    procs[2]["procs"].append(bootstrap())
    assert run(write_facts(tmp_path, VALID, containers, procs)).returncode == 0


def test_a_process_that_only_carries_the_bootstrap_name_is_a_root_process(tmp_path):
    """A container process can rename itself; only the exact name that is gone 200 ms later is the bootstrap."""
    containers, procs = running(SERVICES)
    for label, changes in (("other-name", {"name": "runc"}), ("suffix", {"name": "runc:[2:INIT]x"}), ("prefix", {"name": "xrunc:[2:INIT]"}),
                           ("other-number", {"name": "runc:[3:INIT]"}), ("still-there", {"persisted": True}), ("never-reread", {"persisted": None})):
        procs[2]["procs"].append(bootstrap(**changes))
        result = verdict(tmp_path, label, procs)
        assert result.returncode == 1 and "FAIL container_user_mismatch" in result.stdout and "pid 11 (" in result.stdout, (label, result.stdout)
        procs[2]["procs"].pop()
    procs[2]["procs"].append({key: value for key, value in bootstrap().items() if key != "persisted"})
    result = verdict(tmp_path, "no-key", procs)
    assert result.returncode == 1 and "pid 11 (runc:[2:INIT]) runs as uid 0" in result.stdout


def test_a_container_whose_every_process_is_set_aside_has_nothing_checked_and_fails(tmp_path):
    containers, procs = running(SERVICES)
    procs[1]["procs"] = [bootstrap()]
    result = run(write_facts(tmp_path, VALID, containers, procs))
    assert result.returncode == 1
    assert f"FAIL container_user_mismatch: {LIVE}-oracle-1 has no process left to check once the exec bootstrap is set aside" in result.stdout


def test_container_without_process_facts_fails(tmp_path):
    containers, procs = running(SERVICES)
    result = run(write_facts(tmp_path, VALID, containers, procs[1:]))
    assert result.returncode == 1
    assert f"FAIL container_user_mismatch: {LIVE}-dev-1 has no process facts" in result.stdout


# The negative controls themselves.

def test_missing_negative_control_fails(tmp_path):
    negatives = all_negatives()
    del negatives["privileged"]
    result = run(write_facts(tmp_path, VALID, negatives=negatives))
    assert result.returncode == 1
    assert "FAIL negative_missing: privileged" in result.stdout


def test_no_negative_directory_fails(tmp_path):
    result = run(write_facts(tmp_path, VALID, negatives=None))
    assert result.returncode == 1
    assert result.stdout.count("FAIL negative_missing:") == len(NEGATIVES)
    assert result.stdout.count("failed as expected") == len(FACT_NEGATIVES)


def test_negative_control_that_passes_fails_the_check(tmp_path):
    negatives = {**all_negatives(), "privileged": VALID}
    result = run(write_facts(tmp_path, VALID, negatives=negatives))
    assert result.returncode == 1
    assert "negative privileged: NOT rejected for privileged (got nothing)" in result.stdout


def test_negative_control_failing_for_another_reason_fails_the_check(tmp_path):
    negatives = {**all_negatives(), "privileged": mutated(add_volume("dev", "/var/run/docker.sock"))}
    result = run(write_facts(tmp_path, VALID, negatives=negatives))
    assert "negative privileged: NOT rejected for privileged (got docker_socket)" in result.stdout, result.stdout
    assert result.returncode == 1


def named(name):
    """VALID rendered as project `name`, its built images tagged for that project (as run_project.sh does)."""
    config = copy.deepcopy(VALID)
    config["name"] = name
    tag = name.removeprefix("dc-table-diff-verifier-")
    for service, spec in config["services"].items():
        if "build" in spec:
            spec["image"] = f"dc-table-diff-verifier-{service}:{tag}"
    return config


def test_a_run_project_name_passes_with_its_own_image_tags(tmp_path):
    name = "dc-table-diff-verifier-run-ci-20261014t134129z-0a1b2c"
    containers = [container(service, project=name) for service in SERVICES]
    result = run(write_facts(tmp_path, named(name), containers, [process_entry(c) for c in containers],
                             baseline=baseline_of(containers, name)))
    assert result.returncode == 0, result.stdout


def test_the_interactive_project_owns_no_run_tag_so_its_built_images_fail(tmp_path):
    """Its name is valid, but a built image there would carry a shared tag: only run projects are checked as a stack."""
    name = "dc-table-diff-verifier"
    containers = [container(service, project=name) for service in SERVICES]
    result = run(write_facts(tmp_path, named(name), containers, [process_entry(c) for c in containers],
                             baseline=baseline_of(containers, name)))
    assert result.returncode == 1
    assert "FAIL shared_image_tag:" in result.stdout
    assert "FAIL project_name" not in result.stdout


def test_the_oracle_mounts_only_its_scripts_expectations_and_cases_read_only():
    """KTD10: no repo mount and nothing of src/; every mount read-only; the oracle image target."""
    oracle = VALID["services"]["oracle"]
    mounts = {(os.path.relpath(m["source"], ROOT), m["target"]) for m in oracle["volumes"]}
    assert mounts == check_compose.ORACLE_MOUNTS == {
        ("oracle", "/oracle/bin"), ("tests/expected", "/oracle/expected"), ("fixtures/cases", "/oracle/cases")}
    assert all(m["read_only"] for m in oracle["volumes"])
    assert oracle["build"]["target"] == "oracle"
    dockerfile = (REPO / "Dockerfile").read_text("utf-8")
    stage = dockerfile.split(" AS oracle\n", 1)[1].split("\nFROM ", 1)[0]
    assert "COPY oracle/manifest.py" in stage and "requirements" not in stage
    assert "src" not in stage.replace("/usr/src", "")


def test_every_image_carries_the_tree_label_and_compose_passes_it_as_a_build_label():
    for name, svc_config in VALID["services"].items():
        if name == "postgres":
            continue  # the database runs the pinned upstream image, not one built here
        assert set(svc_config["build"]["labels"]) == {"jobs.team", "jobs.repo", "jobs.tree"}, name


def test_unreadable_facts_exit_2_without_echoing_their_content(tmp_path):
    facts = write_facts(tmp_path, VALID)
    canary = "canary-value-0042"
    (facts / "host.json").write_text('{"uid": "' + canary + '", broken', "utf-8")
    result = run(facts)
    assert result.returncode == 2
    assert "ERROR reading facts: host.json" in result.stderr
    assert canary not in result.stdout + result.stderr


def test_run_exclusive_uses_the_same_track_budget():
    """The host preflight (bash) and this checker hold the budget separately; they must agree."""
    lines = (REPO / "scripts" / "run_exclusive.sh").read_bytes().decode("utf-8").split("\n")
    assert [line for line in lines if line.startswith("BUDGET_")] == [
        f"BUDGET_CPUS={check_compose.BUDGET_CPUS}", f"BUDGET_MIB={check_compose.BUDGET_MIB}"]
