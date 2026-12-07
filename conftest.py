"""测试收集引导：确保无论用 unittest 还是 pytest、从何种 cwd 启动，
都能导入工作区根目录下的 ``noise_table`` 包。

题面规定的验收命令仍是::

    python3 -m unittest discover -s tests -v
"""

import sys
import pathlib

_ROOT = pathlib.Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
