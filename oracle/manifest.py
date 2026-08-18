"""The oracle image's own files by content (KTD18): one walk and one record format, used when the image
is built (`python manifest.py OUT ENV_OUT`, as root) and by check.py at run time, so the two cannot disagree.
ENV_OUT records the image's own PYTHON* variables (written first, so the manifest covers it): at run time
any other PYTHON* variable, or another value, is a problem (KTD18).

record(path) is ["link:<target>"] for a symlink, [sha256, size, mode, uid] for a regular file,
["dir", mode, uid] for a directory and ["other", mode, uid] for anything else. /proc, /sys and /dev
(exactly those trees) are not walked.
"""

import hashlib
import json
import os
import stat
import sys

SKIP = ("/proc", "/sys", "/dev")


def skipped(path):
    return path in SKIP or path.startswith(tuple(top + "/" for top in SKIP))


def walk(root="/", unreadable=None):
    """Every path below root outside the skipped trees (directories included); a symlink to a directory is
    an entry, never followed. Directories that cannot be listed are appended to `unreadable`."""
    def failed(error):
        if unreadable is not None:
            unreadable.append(error.filename)

    for top, dirs, files in os.walk(root, onerror=failed):
        if skipped(top):
            dirs[:] = []
            continue
        links = [d for d in dirs if os.path.islink(os.path.join(top, d))]
        dirs[:] = [d for d in dirs if d not in links and not skipped(os.path.join(top, d))]
        for name in dirs + files + links:
            yield os.path.join(top, name)


def record(path, read=True):
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        return ["link:" + os.readlink(path)]
    if stat.S_ISDIR(info.st_mode):
        return ["dir", info.st_mode, info.st_uid]
    if not stat.S_ISREG(info.st_mode):
        return ["other", info.st_mode, info.st_uid]
    if not read:
        return [None, info.st_size, info.st_mode, info.st_uid]
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return [digest.hexdigest(), info.st_size, info.st_mode, info.st_uid]


def matches(path, expected):
    """Whether a path still is what the manifest recorded. A root-only file the runtime user cannot read is
    compared by size, mode and owner; a mount from the host belongs to the host user, so it is read."""
    try:
        return record(path) == expected
    except PermissionError:
        found = record(path, read=False)
        return expected[0] not in ("dir", "other") and not expected[0].startswith("link:") and (
            found[1:] == expected[1:])


def python_environment(environ):
    return {name: value for name, value in environ.items() if name.upper().startswith("PYTHON")}


def build(out, env_out):
    with open(env_out, "w", encoding="ascii") as handle:
        json.dump(python_environment(os.environ), handle, sort_keys=True)
    manifest = {path: record(path) for path in walk("/")}
    with open(out, "w", encoding="ascii") as handle:
        json.dump(manifest, handle, sort_keys=True)
    return len(manifest)


if __name__ == "__main__":
    print(f"manifest: {build(sys.argv[1], sys.argv[2])} entries")
