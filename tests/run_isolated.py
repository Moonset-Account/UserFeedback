#!/usr/bin/env python3
"""隔离模式测试运行器。

``python3 -I`` 不会把当前工作目录加入 ``sys.path``，因此
``python3 -I -m unittest discover`` 无法发现项目包。本脚本先把项目根
目录注入 ``sys.path``，再以隔离模式语义运行全部测试，供安全复核使用。

标准运行方式仍是：

    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.discover(
        start_dir=str(PROJECT_ROOT / "tests"),
        top_level_dir=str(PROJECT_ROOT),
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
