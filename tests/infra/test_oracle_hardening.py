"""The oracle's self-hardening (KTD18), as pure functions: the mount table and the PYTHON* variables. The
container cases (a mount under /dev/shm, PYTHONPATH, no -I) are in the oracle isolation test of the milestone that adds the replay."""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("oracle_check", REPO / "oracle" / "check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

IMAGE_ENV = {"PYTHONUNBUFFERED": "1", "PYTHON_VERSION": "3.12.15"}


def line(number, point, options, fstype):
    return f"{number} 1 0:1 / {point} {options} shared:1 - {fstype} src rw".encode()


EXPECTED = [line(1, "/", "rw", "overlay"), line(2, "/proc", "rw", "proc"), line(3, "/dev", "rw", "tmpfs"),
            line(4, "/dev/shm", "rw", "tmpfs"), line(5, "/sys", "ro", "sysfs"), line(6, "/etc/hosts", "rw", "ext4"),
            line(7, "/etc/hostname", "rw", "ext4"), line(8, "/etc/resolv.conf", "rw", "ext4"),
            line(9, "/sbin/docker-init", "ro", "ext4"), line(10, "/oracle/bin", "ro", "fuseblk"),
            line(11, "/oracle/expected", "ro", "fuseblk"), line(12, "/oracle/cases", "ro", "fuseblk"),
            line(14, "/proc/kcore", "rw", "tmpfs")]


def problems(lines, environ=IMAGE_ENV, isolated=True):
    return check.hardening(b"\n".join(lines) + b"\n", environ, isolated, IMAGE_ENV)


def test_the_expected_mounts_and_environment_pass():
    assert problems(EXPECTED) == []


def test_mountinfo_escapes_are_decoded():
    assert check.mounts_of(line(1, "/oracle/a\\040b", "ro", "ext4")) == [("/oracle/a b", ["ro"], "ext4")]


def test_an_extra_mount_outside_the_kernel_trees_is_a_problem():
    assert problems(EXPECTED + [line(15, "/usr/local/lib/x", "ro", "fuseblk")]) == [
        "unexpected_mount /usr/local/lib/x"]


def test_a_host_directory_mounted_inside_a_kernel_tree_is_a_problem():
    assert problems(EXPECTED + [line(15, "/dev/shm/helpers", "ro", "fuseblk")]) == [
        "unexpected_mount /dev/shm/helpers"]


def test_a_writable_or_missing_oracle_mount_is_a_problem():
    writable = [line(10, "/oracle/bin", "rw", "fuseblk") if b" /oracle/bin " in entry else entry for entry in EXPECTED]
    assert problems(writable) == ["writable_mount /oracle/bin"]
    missing = [entry for entry in EXPECTED if b" /oracle/cases " not in entry]
    assert problems(missing) == ["missing_mount /oracle/cases"]


def test_python_variables_beyond_the_image_are_named_never_valued():
    canary = "/canary-7f3a"
    found = problems(EXPECTED, {**IMAGE_ENV, "PYTHONPATH": canary, "PYTHONUNBUFFERED": "0", "pythonhome": canary})
    assert found == ["python_env PYTHONPATH", "python_env PYTHONUNBUFFERED", "python_env pythonhome"]
    assert canary not in " ".join(found)


def test_a_run_without_isolation_is_a_problem():
    assert problems(EXPECTED, isolated=False) == ["not_isolated"]
