"""The credential policy as `dev` sees it (KTD2): which secrets exist where. The live view of the other services is
tests/infra/test_credentials.sh (a host test); the compose rules are scripts/check_compose.py."""

import os
import re
import stat
from pathlib import Path

import pytest

SECRETS = Path("/secrets")
PASSFILE = Path(os.environ.get("PGPASSFILE", "/run/pgpass/pgpass"))
REPO = Path(__file__).resolve().parents[1]
SHAPE = r"tdvpw_[0-9a-f]{48}"     # the shape scripts/secrets.sh gives every login password, so a leak can be searched for


def test_the_secrets_volume_holds_exactly_the_two_login_passwords():
    assert sorted(p.name for p in SECRETS.iterdir()) == ["diff_reader.pw", "fixture_loader.pw"]
    for name in ("diff_reader.pw", "fixture_loader.pw"):
        assert re.fullmatch(SHAPE, (SECRETS / name).read_text("ascii"))


def test_the_secrets_volume_is_read_only_here():
    with pytest.raises(OSError):
        (SECRETS / "extra.pw").write_text("x")
    with pytest.raises(OSError):
        (SECRETS / "diff_reader.pw").write_text("x")


def test_the_passfile_is_on_a_tmpfs_mode_0600_owned_by_this_user_and_names_only_the_two_login_roles():
    status = PASSFILE.stat()
    assert stat.S_IMODE(status.st_mode) == 0o600 and status.st_uid == os.getuid()
    assert PASSFILE.parent.stat().st_dev != REPO.stat().st_dev          # not the repo's bind mount
    mounts = Path("/proc/self/mountinfo").read_text("utf-8")
    assert re.search(r" /run/pgpass .* - tmpfs ", mounts)
    roles = sorted(line.split(":")[3] for line in PASSFILE.read_text("ascii").splitlines())
    assert roles == ["diff_reader", "fixture_loader"]


def test_the_environment_holds_no_password_and_no_superuser_setting():
    for name in os.environ:
        assert "PASSWORD" not in name.upper() or name == "PGPASSFILE", name
    assert os.environ["PGUSER"] == "diff_reader" and os.environ["PGHOST"] == "postgres"


def repo_files():
    for path in REPO.rglob("*"):
        if path.is_file() and ".git" not in path.parts and path.stat().st_size < 4_000_000:
            yield path


def test_the_login_passwords_are_nowhere_in_the_repo_tree_evidence_included():
    values = [(SECRETS / n).read_text("ascii").encode() for n in ("diff_reader.pw", "fixture_loader.pw")]
    for path in repo_files():
        data = path.read_bytes()
        assert not any(v in data for v in values), path.name


def test_no_file_of_the_repo_tree_holds_anything_of_the_shape_of_a_login_password():
    """Passwords are per run, so a committed log cannot be compared with this run's values: it is searched for the shape."""
    shape = re.compile(SHAPE.encode())
    assert [str(p.relative_to(REPO)) for p in repo_files() if shape.search(p.read_bytes())] == []
    assert shape.search(b"x tdvpw_" + b"0123456789abcdef" * 3 + b" y") and not shape.search(b"tdvpw_0123")


def test_dev_mounts_only_the_repo_the_secrets_volume_and_the_passfile_tmpfs():
    """No data volume of the database, so the role hashes and the data directory are not readable here either."""
    lines = Path("/proc/self/mountinfo").read_text("utf-8").splitlines()
    assert not any("pgdata" in line for line in lines)
    targets = [line.split()[4] for line in lines]
    from_volumes = {t for t in targets if t in ("/workspace", "/secrets", "/run/pgpass", "/var/lib/postgresql", "/pgdata")}
    assert from_volumes == {"/workspace", "/secrets", "/run/pgpass"}
