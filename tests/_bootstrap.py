"""测试引导：把仓库根目录加入 ``sys.path``。

``python3 -m unittest discover -s tests`` 运行时，``discover`` 会把
``tests/`` 目录放到 ``sys.path[0]``，默认无法导入工作区根下的
``printer_match`` 包；本模块在被各测试模块导入时先补上根目录。
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
