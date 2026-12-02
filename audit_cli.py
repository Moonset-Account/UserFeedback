#!/usr/bin/env python3
"""CLI 启动器：支持在隔离模式 ``python3 -I audit_cli.py`` 下运行。

``-I`` 会忽略 PYTHONPATH，而以脚本方式运行时脚本所在目录会自动进入
``sys.path``，因此把启动器放在工作区根目录即可定位 supplychain 包。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from supplychain.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
