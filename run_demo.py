#!/usr/bin/env python3
"""根目录便捷演示入口：等价于 ``python3 -m publisher --demo``。"""

from publisher.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["--demo"]))
