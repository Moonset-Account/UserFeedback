#!/usr/bin/env python3
"""命令行演示：对本地保全包 JSON 跑匹配并打印可复算结论。

用法::

    python3 scripts/match_package.py path/to/package.json

只读取本地文件，不做任何网络访问；输入应为合成或经授权的保全数据。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 允许直接从仓库根目录运行脚本。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from printer_match.loader import load_package
from printer_match.matcher import match_evidence
from printer_match.verification import all_records_pass, verify_result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="热敏小票走纸匹配（仅本地合成数据）"
    )
    parser.add_argument("package", help="保全包 JSON 文件路径")
    args = parser.parse_args(argv)

    evidence, sessions = load_package(args.package)
    result = match_evidence(evidence, sessions)
    payload = result.to_dict()
    verified = verify_result(result, sessions, evidence)

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print("\n=== 独立复核 ===")
    all_ok = True
    for key, records in verified.items():
        ok = all_records_pass(records)
        all_ok = all_ok and ok
        print(f"[{'通过' if ok else '失败'}] {key}")
        for record in records:
            print(f"    - {record['detail']}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
