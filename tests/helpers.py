"""Shared fixtures for the test suite."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mountscope  # noqa: E402

# The "same read-only sample directory" from the task: it is mounted at two
# positions, so the two positions are aliases of the same host objects.
SAMPLE = {
    "/srv/sample": "dir",
    "/srv/sample/notes.txt": "file",
    "/srv/sample/config.ini": "file",
    "/srv/sample/logs": "dir",
    "/srv/sample/logs/app.log": "file",
    "/srv/sample/private": "dir",
    "/srv/sample/docs": "dir",
    "/srv/sample/docs/readme.md": "file",
}

# A second tree used as the source of a remount, so "the object changed" is
# observable rather than asserted.
OTHER = {
    "/srv/other": "dir",
    "/srv/other/notes.txt": "file",
    "/srv/other/logs": "dir",
    "/srv/other/logs/archive.log": "file",
}


def tree(entries):
    return [{"path": path, "kind": kind} for path, kind in entries.items()]


def scenario(**overrides):
    """The default scenario: one sample directory mounted at two positions."""
    data = {
        "label": "same sample at /work/a and /work/b",
        "targets": ["/work/a", "/work/b"],
        "hosts": tree(SAMPLE),
        "mounts": [
            {
                "source": "/srv/sample",
                "targets": ["/work/a", "/work/b"],
                "read_only": True,
            }
        ],
    }
    data.update(overrides)
    return mountscope.parse_scenario(data)


def assert_raises_input_error(testcase, callable_, *args, **kwargs):
    with testcase.assertRaises(mountscope.InputError):
        callable_(*args, **kwargs)
