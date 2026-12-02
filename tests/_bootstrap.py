"""测试引导：把工作区根目录加入 sys.path。

``python3 -I -m unittest discover -s tests`` 在隔离模式下既不会把 cwd 加入
sys.path，也不会导入 tests 包本身（测试模块按顶层模块加载），因此无法 import
工作区根下的 history_checker。各测试模块在最开头 import 本模块即可，
仅依赖标准库与本文件的文件系统相对位置，不读取环境变量。
"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
