"""测试包初始化：保证 ``python -I`` 隔离模式下也能导入工作区内的
``doc_boundary`` 包（-I 不把当前目录放入 ``sys.path``）。"""

import os
import sys

_WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, _WORKSPACE_ROOT)
