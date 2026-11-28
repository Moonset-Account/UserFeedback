"""tests 包初始化。

``python3 -I``（隔离模式）不会把当前工作目录加入 ``sys.path``，
这里显式加入项目根目录，使验收套件在隔离模式下同样可运行；
普通 ``python3 -m unittest discover -s tests`` 不受影响。
"""

import sys
from pathlib import Path

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)
