"""测试引导：保证隔离模式（``python3 -I``）下也能导入工作区内的本地包。

测试模块以 ``from tests import _bootstrap`` 或直接 ``import _bootstrap`` 两种
方式都可能被加载（取决于 discover 的顶层目录推断），因此本文件不依赖包语义，
只负责把工作区根目录插入 ``sys.path``。
"""

import os
import sys

_WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, _WORKSPACE_ROOT)
