#!/usr/bin/env python3
"""Run the built-in synthetic two-plan comparison.

From the workspace root::

    python3 examples/demo.py

Equivalent to ``python3 -m call_eval demo``.  Fully offline, synthetic data.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from call_eval import demo_text  # noqa: E402

if __name__ == "__main__":
    print(demo_text())
