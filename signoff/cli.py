"""命令行入口：``python3 -m signoff`` 运行内置合成场景并打印摘要。

``python3 -m signoff --json`` 打印完整签字报告 JSON（含全部片段与操作包）。
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional, Sequence

from .demo import build_demo_ledger, demo_summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m signoff",
        description="签认凭据汇总库：本地合成场景自检（不访问网络 / 真实数据）",
    )
    parser.add_argument(
        "--json", action="store_true", help="输出完整 SigningReport JSON"
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.json:
        report = build_demo_ledger().build_signing_report()
        json.dump(report.to_dict(), sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return 0

    summary = demo_summary()
    print("== signoff 合成场景自检 ==")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["fragments_replay_ok"] and summary["replay_digest_match"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
