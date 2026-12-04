"""测试包：把工作区根目录加入 sys.path，保证 ``python3 -I`` 下可导入。"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
