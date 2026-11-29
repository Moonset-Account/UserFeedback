#!/usr/bin/env python3
"""Print the demo report: a late old checksum spanning two segments.

Run with::

    python3 demo.py
"""

import json
import sys

import medium_checker as mc


def main() -> int:
    if len(sys.argv) > 1:
        print("usage: python3 demo.py", file=sys.stderr)
        return 2
    report = mc.run_demo()
    json.dump(report, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
