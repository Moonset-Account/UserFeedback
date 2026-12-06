"""测试导入引导。

普通运行（``python3 -m unittest discover -s tests``）下工作区根目录已在
``sys.path`` 中；隔离运行（``python3 -I``）下 cwd 不会自动加入路径，
这里显式登记工作区根，保证两种方式都能导入 ``threshold_unseal`` 包，
且不依赖任何环境变量或已安装的第三方包。
"""

import os
import sys

_WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _WORKSPACE_ROOT not in sys.path:
    sys.path.insert(0, _WORKSPACE_ROOT)
