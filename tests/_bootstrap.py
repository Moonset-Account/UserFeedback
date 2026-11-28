"""测试引导：在 python -I（隔离模式）下也能导入工作区内的 stripe_repair 包。

隔离模式不会把当前工作目录加入 sys.path，因此在各测试模块最开头导入本模块，
由它把仓库根目录显式插入 sys.path。
"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
