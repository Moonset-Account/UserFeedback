#!/usr/bin/env python3
"""根目录便捷入口 / 轻量库别名。

两种用法::

    # 命令行（等价于 python3 -m projector_verify.cli）
    python3 verify.py verify examples/case_alias.json --json
    python3 verify.py inspect examples/case_alias.json --candidate P10-K3
    python3 verify.py demo

    # 作为库导入（工作区根目录在 sys.path 上时）
    import verify
    report = verify.verify_case(verify.load_case("examples/case_alias.json"))

完整 API 见 projector_verify 包与 README.md。
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from projector_verify import (  # noqa: E402
    BeatBounds,
    Case,
    CaseFormatError,
    Candidate,
    PeriodRange,
    Row,
    Segment,
    VerificationReport,
    inspect_candidate,
    load_case,
    predict_label,
    verify_case,
)
from projector_verify.cli import main  # noqa: E402

__all__ = [
    "main",
    "Case",
    "Segment",
    "Row",
    "PeriodRange",
    "BeatBounds",
    "CaseFormatError",
    "Candidate",
    "VerificationReport",
    "load_case",
    "verify_case",
    "inspect_candidate",
    "predict_label",
]

if __name__ == "__main__":
    raise SystemExit(main())
