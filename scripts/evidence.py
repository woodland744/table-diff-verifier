"""Evidence helpers that run inside dev (ported from streaming-reference-platform).

  env-check   assert, inside this run, that the process is in UTC; print what the runtime
              reports as JSON
  header      combine host-collected Docker facts (scripts/docker_facts.sh) with git state, the
              toolchain pins as this run sees them, in-run environment checks and check statuses
              into one JSON header that evidence markdown embeds; with --expect-limits it also
              asserts the CPU, memory and swap limits the kernel applies to this container

A check status is exactly `passed`, `failed`, `unavailable` or `pending: <reason>`.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from importlib import metadata
from pathlib import Path

from facts import read_json, read_processes

REPO = Path(__file__).resolve().parents[1]
STATUS = re.compile(r"(passed|failed|unavailable|pending: \S.*)\Z")
TOOLS = ["jsonschema", "pytest", "psycopg", "psycopg-binary"]
LOCKS = ["requirements.lock"]
MIB = 1024**2
IMAGE_LINE = re.compile(r"^\s+image:\s*(\S+@sha256:[0-9a-f]{64})\s*$", re.MULTILINE)
FROM_LINE = re.compile(r"^FROM\s+(?:--\S+\s+)*(\S+@sha256:[0-9a-f]{64})", re.IGNORECASE | re.MULTILINE)


class CheckFailed(Exception):
    pass


def check_tz():
    tz = {"TZ": os.environ.get("TZ"), "tzname": list(time.tzname), "utc_offset_seconds": -time.timezone}
    if tz["TZ"] != "UTC" or time.tzname != ("UTC", "UTC") or time.timezone != 0:
        raise CheckFailed("time zone is not UTC")
    return tz


def check_cgroup(root, cpus, mib):
    """This process's cgroup v2 limits must be CPUS and MIB, with no swap beyond the memory limit."""
    try:
        memory, swap, cpu = ((root / name).read_bytes().decode("ascii").strip()
                             for name in ("memory.max", "memory.swap.max", "cpu.max"))
    except (OSError, UnicodeDecodeError):
        raise CheckFailed("cannot read the cgroup limits") from None
    quota, _, period = cpu.partition(" ")
    if memory != str(int(mib) * MIB):
        raise CheckFailed(f"memory limit is not {mib} MiB")
    if swap != "0":
        raise CheckFailed("swap is not capped at the memory limit")
    if not (quota.isdigit() and period.isdigit()) or abs(int(quota) / int(period) - float(cpus)) > 1e-9:
        raise CheckFailed(f"CPU limit is not {cpus}")
    return {"cpus": int(quota) / int(period), "memory_max_mib": int(memory) / MIB, "swap_max_mib": 0.0,
            "uid": os.getuid(), "gid": os.getgid()}


def environment(limits=None, cgroup_root=None):
    env = {"tz": check_tz(), "python": sys.version.split()[0]}
    if limits:
        env["cgroup"] = check_cgroup(cgroup_root, *limits)
    return env


def pins(repo):
    """The pinned base and database images, the lock files' SHA-256 and the tool versions this process imports."""
    return {
        "base_images": sorted(set(FROM_LINE.findall((repo / "Dockerfile").read_text("utf-8")))),
        "locks": {name: hashlib.sha256((repo / name).read_bytes()).hexdigest() for name in LOCKS},
        "database_images": sorted(set(IMAGE_LINE.findall((repo / "compose.yaml").read_text("utf-8")))),
        "tools": {name: metadata.version(name) for name in TOOLS},
    }


def services(facts):
    """Per running container: limits, configured user, process uids, memory and image."""
    images = {img["Id"]: img for img in read_json(facts / "images.json")}
    procs = read_processes(facts)
    result = {}
    for c in read_json(facts / "containers.json"):
        image = images.get(c["Image"], {})
        entry = procs.get(c["Id"], {})
        result[c["Name"].lstrip("/")] = {
            "service": c["Config"]["Labels"].get("com.docker.compose.service"),
            "image": c["Config"]["Image"],
            "image_id": c["Image"],
            "repo_digests": image.get("RepoDigests", []),
            "tree_label": (image.get("Config", {}).get("Labels") or {}).get("jobs.tree"),
            "user": c["Config"]["User"],
            "process_uids": sorted({p["uid"] for p in entry.get("procs", [])}),
            "cpus": c["HostConfig"]["NanoCpus"] / 1e9,
            "memory_limit_mib": c["HostConfig"]["Memory"] / 1024**2,
            "swap_limit_mib": c["HostConfig"]["MemorySwap"] / 1024**2,
            "cgroup_memory_current_mib": round(int(entry.get("memory_current", 0)) / 1024**2, 1),
            "memory_events": entry.get("memory_events"),
            "rss_mib": round(sum(p["rss_kb"] for p in entry.get("procs", [])) / 1024, 1),
        }
    return result


def parse_check(text):
    name, sep, status = text.partition("=")
    if not sep or not name or not STATUS.match(status):
        raise argparse.ArgumentTypeError("status must be passed, failed, unavailable or 'pending: <reason>'")
    return name, status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    env_p = sub.add_parser("env-check")
    header_p = sub.add_parser("header")
    header_p.add_argument("--facts", type=Path, required=True)
    header_p.add_argument("--out", type=Path, required=True)
    header_p.add_argument("--repo", type=Path, default=REPO)
    header_p.add_argument("--expect-limits", nargs=2, metavar=("CPUS", "MIB"),
                          help="assert this container's cgroup limits, e.g. 1.00 1280")
    header_p.add_argument("--cgroup-root", type=Path, default=Path("/sys/fs/cgroup"))
    header_p.add_argument("--check", action="append", type=parse_check, default=[], metavar="NAME=STATUS")
    args = parser.parse_args(argv)

    try:
        env = environment(getattr(args, "expect_limits", None), getattr(args, "cgroup_root", None))
    except CheckFailed as exc:
        print(f"env-check failed: {exc}", file=sys.stderr)
        return 1
    if args.command == "env-check":
        print(json.dumps(env, indent=2, ensure_ascii=False))
        return 0

    host = read_json(args.facts / "host.json")
    if host.get("git_dirty") is not False:
        print("evidence header: the working tree is not clean; evidence must come from committed code", file=sys.stderr)
        return 1
    header = {
        "collected_at": host["collected_at"],
        "git": {"commit": host["git_commit"], "tree": host.get("git_tree"), "dirty": host["git_dirty"]},
        "host": {k: host.get(k) for k in ("uid", "gid", "docker_version", "compose_version", "compose_project")},
        "environment": env,
        "pins": pins(args.repo),
        "services": services(args.facts),
        "checks": dict(args.check),
    }
    args.out.write_text(json.dumps(header, indent=2, ensure_ascii=False) + "\n", "utf-8")
    print(f"evidence header: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
