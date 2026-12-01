"""隔离模式测试入口: python3 -I run_tests.py。

以 -I 启动时 cwd 不在 sys.path 中, 本脚本显式插入工作区路径后
再走标准 unittest discover, 与 `python3 -m unittest discover -s tests`
发现的是同一批测试。
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
