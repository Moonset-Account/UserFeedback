"""测试公共引导：在 ``python -I -m unittest discover -s tests`` 场景下
（顶层目录为 tests、隔离模式无 cwd 路径）把工作区根加入 ``sys.path``。

正常包方式导入（``-t workspace``）时此操作幂等无副作用。
"""

import os
import sys

_WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, _WORKSPACE_ROOT)
