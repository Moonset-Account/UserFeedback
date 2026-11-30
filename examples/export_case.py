"""Write the sample case to stdout as JSON (synthetic data only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.sample_case import CASE  # noqa: E402

if __name__ == "__main__":
    json.dump(CASE, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
