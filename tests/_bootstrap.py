"""把仓库根目录加入 sys.path，使 ``import auth_codebook`` 在任意
工作目录下运行 ``python3 -m unittest discover -s tests`` 均可用。"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
