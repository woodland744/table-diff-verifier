"""scripts/evidence.py, driven through its command line inside dev."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = REPO / "scripts" / "evidence.py"
BASE = "python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1"


def run(*args, env=None):
    return subprocess.run([sys.executable, str(EVIDENCE), *args], capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


def write_facts(tmp_path):
    facts = tmp_path / "facts"
    facts.mkdir()
    host = {"uid": 1000, "gid": 1000, "repo_root": "/repo", "collected_at": "2026-10-14T00:00:00Z",
            "git_commit": "abc123", "git_tree": "def456", "git_dirty": False}
    (facts / "host.json").write_text(json.dumps(host), "utf-8")
    (facts / "containers.json").write_text("[]", "utf-8")
    (facts / "processes.jsonl").write_text("", "utf-8")
    (facts / "images.json").write_text("[]", "utf-8")
    return facts


def test_env_check_reports_utc():
    result = run("env-check")
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["tz"] == {"TZ": "UTC", "tzname": ["UTC", "UTC"], "utc_offset_seconds": 0}
    assert "locales" not in report  # the analyzer does nothing locale-sensitive (plan: no locale proof)


def test_header_refuses_a_dirty_working_tree(tmp_path):
    facts = write_facts(tmp_path)
    host = json.loads((facts / "host.json").read_text("utf-8"))
    (facts / "host.json").write_text(json.dumps({**host, "git_dirty": True}), "utf-8")
    out = tmp_path / "header.json"
    result = run("header", "--facts", str(facts), "--out", str(out))
    assert result.returncode == 1 and "the working tree is not clean" in result.stderr
    assert not out.exists()


def test_env_check_fails_outside_utc_without_echoing_the_zone():
    result = run("env-check", env={"TZ": "Europe/Istanbul"})
    assert result.returncode == 1
    assert "time zone is not UTC" in result.stderr
    assert "Istanbul" not in result.stderr


@pytest.mark.parametrize("status", ["passed", "failed", "unavailable", "pending: no cloud account"])
def test_header_accepts_the_four_status_forms(tmp_path, status):
    out = tmp_path / "header.json"
    result = run("header", "--facts", str(write_facts(tmp_path)), "--out", str(out), "--check", f"compose={status}")
    assert result.returncode == 0, result.stdout + result.stderr
    header = json.loads(out.read_text("utf-8"))
    assert header["checks"] == {"compose": status}
    assert header["git"] == {"commit": "abc123", "tree": "def456", "dirty": False}
    assert header["environment"]["tz"]["TZ"] == "UTC"


@pytest.mark.parametrize("status", ["ok", "PASSED", "passed!", "passed\n", "pending", "pending: ", "pending:x", ""])
def test_header_rejects_any_other_status(tmp_path, status):
    out = tmp_path / "header.json"
    result = run("header", "--facts", str(write_facts(tmp_path)), "--out", str(out), "--check", f"compose={status}")
    assert "status must be passed, failed, unavailable or 'pending: <reason>'" in result.stderr, result.stderr
    assert result.returncode == 2
    assert not out.exists()


def test_header_records_the_pins_this_run_sees(tmp_path):
    """KTD1: the pinned base, the locks' SHA-256 and the tool versions the dev image imports."""
    out = tmp_path / "header.json"
    result = run("header", "--facts", str(write_facts(tmp_path)), "--out", str(out))
    assert result.returncode == 0, result.stdout + result.stderr
    found = json.loads(out.read_text("utf-8"))["pins"]
    assert found["base_images"] == [BASE]
    assert found["database_images"] == ["postgres:18.6-trixie@sha256:74935e72241653ca55e0414067e6d8763aceb8a810eb51b452253ec3dcfc4336"]
    assert found["locks"] == {"requirements.lock": hashlib.sha256((REPO / "requirements.lock").read_bytes()).hexdigest()}
    assert found["tools"]["jsonschema"] == "4.26.0" and found["tools"]["pytest"] == "9.2.0"
    assert found["tools"]["psycopg"] == "3.3.9" and found["tools"]["psycopg-binary"] == "3.3.9"
    assert set(found["tools"]) == {"jsonschema", "pytest", "psycopg", "psycopg-binary"}


def test_header_reports_each_running_container(tmp_path):
    facts = write_facts(tmp_path)
    containers = [{
        "Id": "c1", "Name": "/dc-table-diff-verifier-dev-run-1", "Image": "sha256:img",
        "Config": {"Image": "dc-table-diff-verifier-dev:local", "User": "1000:1000",
                   "Labels": {"com.docker.compose.service": "dev"}},
        "HostConfig": {"NanoCpus": 1000000000, "Memory": 1280 * 1024**2, "MemorySwap": 1280 * 1024**2},
        "State": {},
    }]
    procs = {"service": "dev", "container_id": "c1", "memory_current": 25 * 1024**2,
             "memory_events": {"max": 0, "oom": 0, "oom_kill": 0},
             "procs": [{"pid": 1, "name": "docker-init", "uid": 1000, "rss_kb": 2048},
                       {"pid": 2, "name": "python", "uid": 1000, "rss_kb": 1024}]}
    (facts / "containers.json").write_text(json.dumps(containers), "utf-8")
    (facts / "processes.jsonl").write_text(json.dumps(procs) + "\n", "utf-8")
    (facts / "images.json").write_text(json.dumps([{"Id": "sha256:img", "RepoDigests": [], "Config": {"Labels": {"jobs.tree": "def456"}}}]), "utf-8")
    out = tmp_path / "header.json"
    result = run("header", "--facts", str(facts), "--out", str(out))
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(out.read_text("utf-8"))["services"]["dc-table-diff-verifier-dev-run-1"] == {
        "service": "dev", "image": "dc-table-diff-verifier-dev:local", "image_id": "sha256:img",
        "repo_digests": [], "tree_label": "def456", "user": "1000:1000", "process_uids": [1000],
        "cpus": 1.0, "memory_limit_mib": 1280.0, "swap_limit_mib": 1280.0,
        "cgroup_memory_current_mib": 25.0, "memory_events": {"max": 0, "oom": 0, "oom_kill": 0},
        "rss_mib": 3.0,
    }


def fake_cgroup(tmp_path, memory="1342177280", swap="0", cpu="100000 100000"):
    root = tmp_path / "cgroup"
    root.mkdir()
    for name, value in (("memory.max", memory), ("memory.swap.max", swap), ("cpu.max", cpu)):
        (root / name).write_text(value + "\n", "utf-8")
    return root


def test_header_records_the_limits_this_container_runs_under(tmp_path):
    """the kernel's own limits for this process's cgroup; make ci runs this inside dev."""
    out = tmp_path / "header.json"
    result = run("header", "--facts", str(write_facts(tmp_path)), "--out", str(out), "--expect-limits", "1.00", "1280")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(out.read_text("utf-8"))["environment"]["cgroup"] == {
        "cpus": 1.0, "memory_max_mib": 1280.0, "swap_max_mib": 0.0, "uid": os.getuid(), "gid": os.getgid()}


@pytest.mark.parametrize(("change", "message"), [
    ({"memory": "2684354560"}, "memory limit is not 1280 MiB"),
    ({"memory": "max"}, "memory limit is not 1280 MiB"),
    ({"swap": "1342177280"}, "swap is not capped at the memory limit"),
    ({"swap": "max"}, "swap is not capped at the memory limit"),
    ({"cpu": "200000 100000"}, "CPU limit is not 1.00"),
    ({"cpu": "max 100000"}, "CPU limit is not 1.00"),
])
def test_header_fails_when_the_cgroup_limits_differ(tmp_path, change, message):
    out = tmp_path / "header.json"
    result = run("header", "--facts", str(write_facts(tmp_path)), "--out", str(out), "--expect-limits", "1.00", "1280",
                 "--cgroup-root", str(fake_cgroup(tmp_path, **change)))
    assert result.returncode == 1
    assert f"env-check failed: {message}" in result.stderr
    assert not out.exists()


def test_header_with_matching_fake_limits_passes(tmp_path):
    out = tmp_path / "header.json"
    result = run("header", "--facts", str(write_facts(tmp_path)), "--out", str(out), "--expect-limits", "1.00", "1280",
                 "--cgroup-root", str(fake_cgroup(tmp_path)))
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(out.read_text("utf-8"))["environment"]["cgroup"]["memory_max_mib"] == 1280.0
