#!/usr/bin/env python3
"""把 fragment_match.synthetic 中的合成场景写入本地 data/ 目录。

用法：
    python3 scripts/generate_fixtures.py
仅写当前工作区，不联网、不安装依赖。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fragment_match.io_json import dump_pieces  # noqa: E402
from fragment_match.synthetic import ALL_SCENARIOS  # noqa: E402


def main() -> int:
    data_dir = ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for name, builder in ALL_SCENARIOS.items():
        pieces = builder()
        out_path = data_dir / f"{name}.json"
        dump_pieces(pieces, out_path)
        print(f"wrote {out_path.relative_to(ROOT)} ({len(pieces)} pieces)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
