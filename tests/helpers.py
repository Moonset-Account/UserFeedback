"""Shared fixtures / layout constants for the reprodiff test suite."""

from __future__ import annotations

from synth import make_layout

# Layout used by test_equivalence: object 1 is the root with a pointer to
# object 2; object 2 is the child with business payload at offset 16.
ROOT_LAYOUT = make_layout(
    {
        1: [
            {"name": "magic", "offset": 0, "size": 4, "kind": "bytes"},
            {"name": "align", "offset": 4, "size": 4, "kind": "padding"},
            {"name": "built_at", "offset": 8, "size": 8, "kind": "time"},
            {"name": "version", "offset": 16, "size": 4, "kind": "bytes"},
            {"name": "child_ptr", "offset": 20, "size": 4, "kind": "pointer"},
        ],
        2: [
            {"name": "ctype", "offset": 0, "size": 4, "kind": "bytes"},
            {"name": "pad", "offset": 4, "size": 4, "kind": "padding"},
            {"name": "built_at", "offset": 8, "size": 8, "kind": "time"},
            {"name": "payload", "offset": 16, "size": 4, "kind": "bytes"},
        ],
    }
)
