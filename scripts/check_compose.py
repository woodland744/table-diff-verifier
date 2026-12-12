"""Check the compose stack against the workspace rules and the KTD2 budget.

Reads a facts directory written on the host by scripts/docker_facts.sh:
  compose.json      `docker compose --profile '*' config --format json`
  host.json         host uid, gid, repo path, and the git tree hash of HEAD
  containers.json   `docker inspect` of every running jobs.team=dc container ([] when none)
  images.json       `docker image inspect` of the compose images (for their jobs.tree label)
  processes.jsonl   per container: memory.events and the uid and RSS of every process
  baseline.txt      container identities recorded when the stack started (scripts/stack.sh up)
  negative/*.json   rendered negative controls, each named after the reason it must fail with
The stack's own facts also yield the negative controls that cannot be rendered from compose alone
(a stale image tree label, a replaced container, a stack that is not running): each is the real
facts with one change, and must be rejected for its own reason.

Prints one `FAIL <reason>: <detail>` line per violation and exits 1 if any rule fails or any
required negative control is missing or not rejected for its reason; exits 2 on unreadable facts.
Adapted from contract-impact-analyzer's checker (itself from data-contracts-toolkit's; docs/decisions/0002), with
`postgres` (the one service with a network and no repo mount, its init mounts pinned) and the one-shot `secrets`
in the policy, and published ports refused unless on loopback (KTD2, KTD3).
"""

import argparse
import copy
import re
import sys
from pathlib import Path

from facts import read_json, read_processes

PROJECT = "dc-table-diff-verifier"
# The interactive project, or a run project from scripts/run_project.sh.
PROJECT_NAME = re.compile(re.escape(PROJECT) + r"(-run-[a-z0-9]+-[0-9]{8}t[0-9]{6}z-[0-9a-f]{6})?(?![\s\S])")
LABELS = {"jobs.team": "dc", "jobs.repo": "table-diff-verifier"}

# KTD2: service -> profile. dev, oracle and secrets run as the host uid:gid; postgres as the image's postgres user.
POLICY = {"dev": "tools", "oracle": "tools", "postgres": "tools", "secrets": "tools"}
POSTGRES_USER = "postgres"
POSTGRES_UID = 999
COMBINATIONS = {"dev": ["dev"], "oracle": ["oracle"], "postgres": ["postgres"], "tools": ["dev", "oracle", "postgres"],
                "secrets": ["secrets"]}
# The services a running stack must hold: secrets is a one-shot that has exited by then.
STACK = ("dev", "oracle", "postgres")
BUDGET_CPUS = 3.0
BUDGET_MIB = 5 * 1024

# Only dev mounts the repo (workspace rule: runtime services never mount the repo root).
REPO_MOUNT_SERVICES = {"dev"}
# network_mode is a namespace key, refused except for this one value on these services: no network at all.
NO_NETWORK_SERVICES = {"secrets"}
# KTD10: the oracle's mounts, exactly (repo-relative source, target), all read-only; no volume, so no secret.
ORACLE_MOUNTS = {("oracle", "/oracle/bin"), ("tests/expected", "/oracle/expected"), ("fixtures/cases", "/oracle/cases")}
# KTD2: postgres's mounts, exactly: its entrypoint wrapper and init directory read-only (never the repo root), its data
# volume, and the secrets volume read-only. A named volume's "source" is its project-scoped name, so volumes are keyed by
# their compose name instead (see volume_key).
POSTGRES_BINDS = {("db/entrypoint.sh", "/db/entrypoint.sh"): True, ("db/init", "/docker-entrypoint-initdb.d"): True}
POSTGRES_VOLUMES = {("pgdata", "/var/lib/postgresql"): False, ("secrets", "/secrets"): True}
# The secrets one-shot mounts only the secrets volume, writable.
SECRETS_VOLUMES = {("secrets", "/secrets"): False}
PINNED_MOUNTS = {"oracle": {mount: True for mount in ORACLE_MOUNTS},
                 "postgres": {**POSTGRES_BINDS, **POSTGRES_VOLUMES}, "secrets": dict(SECRETS_VOLUMES)}
MOUNT_REASONS = {"oracle": "oracle_mounts", "postgres": "postgres_mounts", "secrets": "secrets_mounts"}
# Only these services mount the secrets volume, and only these read it writable.
SECRETS_READERS = {"dev", "postgres"}

# Every negative control a passing run must have rejected: the rendered ones come from
# tests/infra/negative/<reason>.yaml, the fact-level ones from the stack's own facts (FACT_NEGATIVES).
RENDERED_NEGATIVES = {"bind_outside_repo", "cap_add", "docker_socket", "host_network", "oracle_mounts",
                      "over_budget", "postgres_mounts", "privileged", "published_port_not_loopback", "repo_mount",
                      "shared_image_tag", "swap_not_capped", "unlabelled", "user_mismatch"}
FACT_NEGATIVES = {"container_replaced", "dirty_tree", "stack_not_running", "stale_image_tree"}
REQUIRED_NEGATIVES = RENDERED_NEGATIVES | FACT_NEGATIVES

# Service keys this stack uses. Anything else is rejected, so a new isolation-relevant key
# cannot pass unnoticed; the keys below get their own named reasons.
ALLOWED_KEYS = {"build", "command", "cpus", "depends_on", "entrypoint", "environment", "healthcheck", "image", "init",
                "labels", "mem_limit", "memswap_limit", "networks", "ports", "profiles", "tmpfs", "user", "volumes",
                "working_dir"}
NAMESPACE_KEYS = ("network_mode", "pid", "ipc", "uts", "userns_mode", "cgroup")
NAMED_KEYS = {"privileged": "privileged", "cap_add": "cap_add", "security_opt": "security_opt",
              "devices": "devices", "device_cgroup_rules": "devices", "sysctls": "sysctls",
              "cgroup_parent": "cgroup_parent"}
# Running-container equivalents in `docker inspect` HostConfig.
NAMESPACE_MODES = ("NetworkMode", "PidMode", "IpcMode", "UTSMode", "UsernsMode", "CgroupnsMode")
PRIVATE_MODES = {"", "private", "shareable", "default", "bridge"}
NAMED_HOST_CONFIG = {"CapAdd": "cap_add", "SecurityOpt": "security_opt", "Devices": "devices",
                     "DeviceCgroupRules": "devices", "Sysctls": "sysctls", "CgroupParent": "cgroup_parent"}
MEMORY_EVENTS = ("max", "oom", "oom_kill")
# Build keys this stack uses; build.privileged and build.network get named reasons.
ALLOWED_BUILD_KEYS = {"context", "dockerfile", "target", "args", "labels"}

FROM_LINE = re.compile(r"^FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", re.IGNORECASE | re.MULTILINE)


def labelled(labels):
    return LABELS.items() <= (labels or {}).items()


def is_socket(path):
    return "docker.sock" in (path or "")


def inside(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


def relative_to_repo(path, repo_root):
    """The repo-relative form of a path inside the repo; any other path unchanged."""
    return path[len(repo_root.rstrip("/")) + 1:] if inside(path, repo_root) else path


def check_host_path(fail, where, source, target, repo_root):
    """A mount of a host path: only the repo, never the Docker socket."""
    if is_socket(source) or is_socket(target):
        fail("docker_socket", f"{where} mounts {source}")
    elif not inside(source or "", repo_root):
        fail("bind_outside_repo", f"{where} binds {source}")


def namespace_reason(value):
    """None for a private namespace, else the reason a shared one fails with."""
    if value == "host":
        return "host_namespace"
    if value.startswith(("container:", "service:")):
        return "shared_namespace"
    return None


def dockerfile_unpinned(repo, dockerfile):
    stages, unpinned = set(), []
    for image, alias in FROM_LINE.findall((repo / dockerfile).read_text("utf-8")):
        if image not in stages and "@sha256:" not in image:
            unpinned.append(image)
        if alias:
            stages.add(alias)
    return unpinned


def check_top_level(fail, config, repo_root):
    for kind in ("volumes", "networks"):
        for name, spec in (config.get(kind) or {}).items():
            if spec.get("external"):
                fail("external_resource", f"{kind[:-1]} {name} is external")
            elif not labelled(spec.get("labels")):
                fail("unlabelled", f"{kind[:-1]} {name}")
    # A local volume with a device option, or o=bind, mounts that host path.
    for name, spec in (config.get("volumes") or {}).items():
        opts = spec.get("driver_opts") or {}
        if "device" in opts or "bind" in str(opts.get("o", "")).split(","):
            check_host_path(fail, f"volume {name}", opts.get("device"), None, repo_root)
    for kind in ("secrets", "configs"):
        for name, spec in (config.get(kind) or {}).items():
            if "file" in spec:
                check_host_path(fail, f"{kind[:-1]} {name}", spec["file"], None, repo_root)


def check_service_isolation(fail, name, svc, repo_root):
    if name in NO_NETWORK_SERVICES and (svc.get("network_mode") != "none" or svc.get("networks")):
        fail("no_network_service", f"{name} must have network_mode none and no networks")
    for port in svc.get("ports") or []:
        if (port.get("host_ip") or "") not in ("127.0.0.1", "::1"):
            fail("published_port_not_loopback", f"{name} publishes a port on {port.get('host_ip') or 'every interface'}")
        else:
            fail("port_published", f"{name} publishes port {port.get('target')}")
    for key in sorted(set(svc) - ALLOWED_KEYS):
        value = svc[key]
        if key == "network_mode" and value == "none" and name in NO_NETWORK_SERVICES:
            continue
        if key in NAMESPACE_KEYS:
            reason = "host_network" if key == "network_mode" and value == "host" else namespace_reason(value)
            fail(reason or "disallowed_key", f"{name} {key}: {value}")
        elif key in NAMED_KEYS:
            if value:
                fail(NAMED_KEYS[key], f"{name} {key}: {value}")
        else:
            fail("disallowed_key", f"{name} sets {key}")
    for mount in svc.get("volumes") or []:
        if mount.get("type") == "volume" and mount.get("source") == "secrets":
            if name not in SECRETS_READERS | {"secrets"}:
                fail("secrets_mounts", f"{name} mounts the secrets volume")
            elif name in SECRETS_READERS and not mount.get("read_only"):
                fail("secrets_mounts", f"{name} mounts the secrets volume writable")
        if mount.get("type") == "bind" or is_socket(mount.get("source")):
            check_host_path(fail, name, mount.get("source"), mount.get("target"), repo_root)
        if mount.get("type") == "bind" and name not in REPO_MOUNT_SERVICES:
            source = (mount.get("source") or "").rstrip("/")
            if inside(repo_root.rstrip("/"), source):
                fail("repo_mount", f"{name} mounts the repo root or a directory above it")
    for key, value in sorted((svc.get("build") or {}).items()):
        if key == "privileged":
            if value:
                fail("privileged", f"{name} build.privileged")
        elif key == "network":
            fail("host_network" if value == "host" else "disallowed_key", f"{name} build.network: {value}")
        elif key not in ALLOWED_BUILD_KEYS:
            fail("disallowed_key", f"{name} sets build.{key}")


def check_pinned_mounts(fail, name, svc, repo_root):
    """KTD2: the service mounts exactly its pinned set, each a bind with the pinned access."""
    pinned = PINNED_MOUNTS[name]
    mounts = svc.get("volumes") or []
    found = {(relative_to_repo(m.get("source", ""), repo_root) if m.get("type") == "bind" else m.get("source", ""),
              m.get("target")): bool(m.get("read_only")) for m in mounts}
    named = {key for key in pinned if key not in {*POSTGRES_BINDS, *ORACLE_MOUNTS}}
    kinds_ok = all((m.get("type") == "volume") == ((m.get("source", ""), m.get("target")) in named) for m in mounts)
    if found != pinned or len(mounts) != len(pinned) or not kinds_ok:
        fail(MOUNT_REASONS[name], f"the {name} service's mounts differ from the pinned set or its access modes")


def run_image_tag(project):
    """The tag a run project's built images carry (scripts/run_project.sh): run-<kind>-<stamp>-<nonce>, or None
    for the interactive project, which has no run to own a tag."""
    prefix = PROJECT + "-"
    return project[len(prefix):] if str(project).startswith(prefix + "run-") else None


def check_config(config, host, repo):
    violations = []

    def fail(reason, detail):
        violations.append((reason, detail))

    if not PROJECT_NAME.match(str(config.get("name"))):
        fail("project_name", "project name is neither the interactive nor a run project")

    services = config.get("services", {})
    for name in sorted(set(POLICY) - set(services)):
        fail("missing_service", name)
    check_top_level(fail, config, host["repo_root"])

    host_user = f"{host['uid']}:{host['gid']}"
    for name, svc in sorted(services.items()):
        if name not in POLICY:
            fail("unknown_service", name)
            continue
        if not labelled(svc.get("labels")):
            fail("unlabelled", f"service {name}")
        if svc.get("profiles") != [POLICY[name]]:
            fail("profile_mismatch", f"{name} profiles {svc.get('profiles')}, expected [{POLICY[name]!r}]")
        if not svc.get("cpus") or not svc.get("mem_limit"):
            fail("missing_limit", f"{name} needs cpus and mem_limit")
        elif svc.get("memswap_limit") != svc["mem_limit"]:
            fail("swap_not_capped", f"{name} memswap_limit {svc.get('memswap_limit')} != mem_limit {svc['mem_limit']}")
        expected_user = POSTGRES_USER if name == "postgres" else host_user
        if svc.get("user") != expected_user:
            fail("user_mismatch", f"{name} runs as {svc.get('user')!r}, expected {expected_user!r}")
        check_service_isolation(fail, name, svc, host["repo_root"])
        if name in PINNED_MOUNTS:
            check_pinned_mounts(fail, name, svc, host["repo_root"])
        if "build" in svc:
            # Built images carry this run's tag, never one another clone's build can overwrite (decision 0011).
            tag = str(svc.get("image", "")).rpartition(":")[2]
            if run_image_tag(config.get("name")) is None or tag != run_image_tag(config.get("name")):
                fail("shared_image_tag", f"{name} image {svc.get('image')} is not tagged with its run's tag")
            for image in dockerfile_unpinned(repo, svc["build"].get("dockerfile", "Dockerfile")):
                fail("unpinned_image", f"{name} builds FROM {image}")
        elif "@sha256:" not in svc.get("image", ""):
            fail("unpinned_image", f"{name} uses {svc.get('image')}")

    totals = {}
    for combo, members in COMBINATIONS.items():
        present = [services[m] for m in members if m in services]
        cpus = sum(float(s.get("cpus") or 0) for s in present)
        mib = sum(int(s.get("mem_limit") or 0) for s in present) / 1024**2
        totals[combo] = (cpus, mib)
        if cpus > BUDGET_CPUS + 1e-9 or mib > BUDGET_MIB:
            fail("over_budget", f"{combo} needs {cpus:.2f} CPUs and {mib:.0f} MiB "
                                f"(budget {BUDGET_CPUS:.2f} CPUs, {BUDGET_MIB} MiB)")
    return violations, totals


def check_container_isolation(fail, name, hc, mounts, repo_root, service=None):
    if hc.get("Privileged"):
        fail("privileged", f"container {name}")
    for mode in NAMESPACE_MODES:
        value = hc.get(mode) or ""
        if mode == "NetworkMode" and value == "none" and service in NO_NETWORK_SERVICES:
            continue
        if mode == "NetworkMode" and value == "host":
            fail("host_network", f"container {name}")
        elif value not in PRIVATE_MODES and not (mode == "NetworkMode" and value.startswith(PROJECT)):
            fail(namespace_reason(value) or "shared_namespace", f"container {name} {mode}: {value}")
    for field, reason in NAMED_HOST_CONFIG.items():
        if hc.get(field):
            fail(reason, f"container {name} {field}: {hc[field]}")
    if hc.get("PortBindings"):
        fail("port_published", f"container {name} publishes {sorted(hc['PortBindings'])}")
    for mount in mounts:
        if mount.get("Type") == "bind" or is_socket(mount.get("Source")):
            check_host_path(fail, f"container {name}", mount.get("Source"), mount.get("Destination"), repo_root)
        if mount.get("Type") == "volume" and volume_key(mount, name) == "secrets":
            if service not in SECRETS_READERS | {"secrets"} or (service in SECRETS_READERS and mount.get("RW")):
                fail("secrets_mounts", f"container {name} mounts the secrets volume outside its rights")
    if service in PINNED_MOUNTS:
        found = {(relative_to_repo(m.get("Source", ""), repo_root) if m.get("Type") == "bind" else volume_key(m, name),
                  m.get("Destination")): not m.get("RW") for m in mounts}
        if found != PINNED_MOUNTS[service] or len(mounts) != len(PINNED_MOUNTS[service]):
            fail(MOUNT_REASONS[service], f"container {name} mounts differ from the {service} service's pinned set")


def volume_key(mount, container_name):
    """The compose name of a running container's named volume (docker inspect gives the project-scoped Name)."""
    name = mount.get("Name") or ""
    return name.rsplit("_", 1)[-1] if name else mount.get("Source", "")


def is_exec_bootstrap(proc):
    """The root `runc:[2:INIT]` process that docker starts for the instant of every `docker exec` (the postgres healthcheck runs
    one every few seconds). A process names itself (`/proc/self/comm`), so the name alone proves nothing: it is the bootstrap
    only when the facts re-read the same process 200 ms later and found it gone (`persisted` false). A missing or true
    `persisted` is not the bootstrap."""
    return proc["name"] == "runc:[2:INIT]" and proc.get("persisted") is False


def read_baseline(facts):
    """{service: (id, started_at, restart_count)} from baseline.txt, or None without one."""
    path = facts / "baseline.txt"
    if not path.is_file():
        return None
    baseline = {}
    for line in path.read_bytes().split(b"\n"):
        if line.strip():
            service, cid, started, restarts = line.decode("ascii").split(" ")
            baseline[service] = (cid, started, int(restarts))
    return baseline


def check_stack(fail, config, containers, baseline, images, host):
    """The running stack as a whole: dev and the oracle run, each is the container the stack start recorded
    (Id and State.StartedAt, so `docker compose restart` shows), and each image carries HEAD's tree hash."""
    if host.get("git_dirty") is not False:
        fail("dirty_tree", "the working tree is not clean: the code the stack runs is bind-mounted, so jobs.tree proves nothing")
    ours = {}
    for c in containers:
        labels = c["Config"].get("Labels") or {}
        if labels.get("com.docker.compose.project") == config.get("name"):
            ours.setdefault(labels.get("com.docker.compose.service"), []).append(c)
    for service in STACK:
        if len(ours.get(service, [])) != 1:
            fail("stack_not_running", f"{service}: {len(ours.get(service, []))} running container(s), expected 1")
    if baseline is None:
        fail("baseline_missing", "no container identity baseline: the stack was not started by scripts/stack.sh")
    else:
        for service in sorted(set(baseline) | set(STACK)):
            running = ours.get(service, [])
            identity = {(c["Id"], (c.get("State") or {}).get("StartedAt"), c.get("RestartCount") or 0)
                        for c in running}
            if service in baseline and identity and identity != {baseline[service]}:
                fail("container_replaced", f"{service} is {sorted(identity)}, but the stack start recorded {baseline[service]}")
            elif service in baseline and not running:
                fail("container_replaced", f"{service} was recorded at stack start and is no longer running")
            elif service not in baseline and running:
                fail("container_replaced", f"{service} runs but the stack start did not record it")
    built = {name for name, svc in config.get("services", {}).items() if "build" in svc}
    for service, running in sorted(ours.items()):
        if service not in built:
            continue   # the database runs the pinned upstream image, which carries no jobs.tree label
        for c in running:
            labels = (images.get(c["Image"]) or {}).get("Config", {}).get("Labels") or {}
            if labels.get("jobs.tree") != host.get("git_tree"):
                fail("stale_image_tree", f"{service} runs an image whose jobs.tree label is not HEAD's tree hash")


def check_containers(config, host, containers, processes, images=None, baseline=None):
    """Our containers against their compose service; every dc container against the budget."""
    violations = []

    def fail(reason, detail):
        violations.append((reason, detail))

    services = config.get("services", {})
    total_cpus = total_mib = 0.0
    ours = 0
    for c in containers:
        hc = c["HostConfig"]
        cpus, mem = (hc.get("NanoCpus") or 0) / 1e9, hc.get("Memory") or 0
        total_cpus += cpus
        total_mib += mem / 1024**2
        labels = c["Config"].get("Labels") or {}
        name = c["Name"].lstrip("/")
        if not cpus or not mem:
            fail("uncapped_running", f"{name} runs without a CPU or memory limit")
        if labels.get("com.docker.compose.project") != config.get("name"):
            continue  # another dc repo or project: it counts toward the track budget only
        ours += 1
        service = labels.get("com.docker.compose.service")
        if not labelled(labels):
            fail("unlabelled", f"container {name}")
        if service not in POLICY:
            fail("unknown_container", name)
            continue
        svc = services.get(service, {})
        if abs(cpus - float(svc.get("cpus") or 0)) > 1e-9 or mem != int(svc.get("mem_limit") or 0):
            fail("container_limit_mismatch",
                 f"{name} runs with {cpus} CPUs / {mem} bytes, compose says {svc.get('cpus')} / {svc.get('mem_limit')}")
        # A restart replaces the container's cgroup, so its memory.events start again from zero.
        if c.get("RestartCount"):
            fail("container_restarted", f"{name} restarted {c['RestartCount']} time(s); memory.events were reset")
        if hc.get("MemorySwap") != mem:
            fail("swap_not_capped", f"{name} swap limit {hc.get('MemorySwap')} != memory limit {mem}")
        check_container_isolation(fail, name, hc, c.get("Mounts") or [], host["repo_root"], service)

        entry = processes.get(c["Id"])
        if not entry:
            fail("container_user_mismatch", f"{name} has no process facts")
            continue
        expected_uid = POSTGRES_UID if service == "postgres" else host["uid"]
        checked = 0
        for proc in entry["procs"]:
            if is_exec_bootstrap(proc):
                continue
            checked += 1
            if proc["uid"] != expected_uid:
                fail("container_user_mismatch",
                     f"{name} pid {proc['pid']} ({proc['name']}) runs as uid {proc['uid']}, expected {expected_uid}")
        if not checked:
            fail("container_user_mismatch", f"{name} has no process left to check once the exec bootstrap is set aside")
        events = entry.get("memory_events")
        if not events:
            fail("memory_limit_hit", f"{name} has no memory.events")
        for counter in MEMORY_EVENTS:
            if events and events.get(counter):
                fail("memory_limit_hit", f"{name} memory.events {counter}={events[counter]}")

    check_stack(fail, config, containers, baseline, images or {}, host)
    if total_cpus > BUDGET_CPUS + 1e-9 or total_mib > BUDGET_MIB:
        fail("over_budget_running", f"dc containers hold {total_cpus:.2f} CPUs and {total_mib:.0f} MiB "
                                    f"(budget {BUDGET_CPUS:.2f} CPUs, {BUDGET_MIB} MiB)")
    return violations, ours, (total_cpus, total_mib)


def stack_reasons(config, host, containers, processes, images, baseline):
    return {reason for reason, _ in check_containers(config, host, containers, processes, images, baseline)[0]}


def fact_negatives(config, host, containers, images, baseline):
    """The negative controls made from the stack's own facts: {reason: (host, containers, images, baseline)}."""
    ours = [c for c in containers
            if (c["Config"].get("Labels") or {}).get("com.docker.compose.project") == config.get("name")]

    def service_of(c):
        return c["Config"]["Labels"].get("com.docker.compose.service")

    without_oracle = [c for c in containers if c not in ours or service_of(c) != "oracle"]
    restarted = dict(baseline or {})
    if "dev" in restarted:  # the identity the stack start recorded, with another StartedAt: a restart
        cid, _, restarts = restarted["dev"]
        restarted["dev"] = (cid, "1970-01-01T00:00:00.000000000Z", restarts)
    stale = copy.deepcopy(images)
    for image in stale.values():
        image.setdefault("Config", {}).setdefault("Labels", {})["jobs.tree"] = "0" * 40
    return {
        "container_replaced": (host, containers, images, restarted),
        "dirty_tree": ({**host, "git_dirty": True}, containers, images, baseline),
        "stack_not_running": (host, without_oracle, images, baseline),
        "stale_image_tree": (host, containers, stale, baseline),
    }


def check_negatives(facts, host, repo, config, containers, processes, images, baseline):
    """Each required negative control must exist and fail for the reason it is named after. The rendered
    ones are files; the fact-level ones are the real facts with one change, and only count when the real
    facts do not already show that reason."""
    ok = True
    negative_dir = facts / "negative"
    found_files = {p.stem: p for p in negative_dir.glob("*.json")} if negative_dir.is_dir() else {}
    for reason in sorted(RENDERED_NEGATIVES - set(found_files)):
        print(f"FAIL negative_missing: {reason}")
        ok = False
    for reason, path in sorted(found_files.items()):
        found = check_config(read_json(path), host, repo)[0]
        details = [d for r, d in found if r == reason]
        if details:
            print(f"negative {reason}: failed as expected ({details[0]})")
        else:
            got = sorted({r for r, _ in found}) or ["nothing"]
            print(f"negative {reason}: NOT rejected for {reason} (got {', '.join(got)})")
            ok = False
    base = stack_reasons(config, host, containers, processes, images, baseline)
    for reason, (n_host, n_containers, n_images, n_baseline) in sorted(
            fact_negatives(config, host, containers, images, baseline).items()):
        got = stack_reasons(config, n_host, n_containers, processes, n_images, n_baseline)
        if reason in base:
            print(f"negative {reason}: the real facts already show {reason}, so the control proves nothing")
            ok = False
        elif reason in got:
            print(f"negative {reason}: failed as expected")
        else:
            print(f"negative {reason}: NOT rejected for {reason} (got {', '.join(sorted(got)) or 'nothing'})")
            ok = False
    return ok


def read_facts(facts):
    """The facts, or SystemExit(2) naming the file that could not be read (never its content)."""
    current = "host.json"
    try:
        host = read_json(facts / current)
        current = "compose.json"
        config = read_json(facts / current)
        current = "containers.json"
        containers = read_json(facts / current)
        current = "processes.jsonl"
        processes = read_processes(facts)
        current = "images.json"
        images = {img["Id"]: img for img in read_json(facts / current)}
        current = "baseline.txt"
        baseline = read_baseline(facts)
        if not isinstance(host.get("uid"), int) or not isinstance(host.get("repo_root"), str):
            current = "host.json"
            raise ValueError("host facts lack uid or repo_root")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError) as exc:
        print(f"ERROR reading facts: {current}: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from None
    return host, config, containers, processes, images, baseline


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--facts", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path("."), help="repo checkout to read Dockerfiles from")
    args = parser.parse_args(argv)
    host, config, containers, processes, images, baseline = read_facts(args.facts)

    violations, totals = check_config(config, host, args.repo)
    running, ours, (cpus, mib) = check_containers(config, host, containers, processes, images, baseline)
    violations += running
    for combo, (combo_cpus, combo_mib) in totals.items():
        print(f"{combo}: {combo_cpus:.2f} CPUs, {combo_mib:.0f} MiB")
    print(f"containers: {ours} checked")
    print(f"running dc total: {cpus:.2f} CPUs, {mib:.0f} MiB")
    for reason, detail in violations:
        print(f"FAIL {reason}: {detail}")
    ok = check_negatives(args.facts, host, args.repo, config, containers, processes, images, baseline) \
        and not violations

    print("check_compose: " + ("passed" if ok else "failed"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
