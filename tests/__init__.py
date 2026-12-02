"""测试包初始化：在导入任何被测实现前完成工作区根路径引导。

隔离模式 ``python -I`` 不把当前工作目录加入 ``sys.path``，而
``unittest discover -s tests`` 只把测试目录加入路径。测试模块以
``tests.test_xxx`` 形式被导入时，父包 ``tests`` 最先初始化，在这里把
工作区根补进 ``sys.path``，随后各测试模块即可直接 ``import tileconv``。
"""

import sys
from pathlib import Path

_WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
_ROOT_STR = str(_WORKSPACE_ROOT)
if _ROOT_STR not in sys.path:
    sys.path.insert(0, _ROOT_STR)
