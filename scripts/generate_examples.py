#!/usr/bin/env python3
"""Generate examples/canonical_acceptance.json from the built-in synthetic
fixture.  Run from the workspace root:

    python3 scripts/generate_examples.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from atlas_guard.fixtures import canonical_acceptance_layout  # noqa: E402
from atlas_guard.model import dump_layout  # noqa: E402


def main() -> int:
    out = ROOT / "examples" / "canonical_acceptance.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    dump_layout(canonical_acceptance_layout(), out)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
