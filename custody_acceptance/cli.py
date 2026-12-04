"""命令行入口：``python -m custody_acceptance <spec.json> [--json] [--strict]``。

JSON 用例格式见 ``examples/acceptance_input.example.json`` 与 README。
顶层 JSON 也可以是用例数组，此时依次验收并分别输出报告。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .audit import AcceptanceReport, verify_acceptance
from .report import render_report


def spec_to_kwargs(spec: Dict[str, Any]) -> Dict[str, Any]:
    if "prime" not in spec and "p" not in spec:
        raise ValueError("用例缺少必需字段 prime（素数）")
    if "matrix" not in spec:
        raise ValueError("用例缺少必需字段 matrix（矩阵）")
    if "holders" not in spec:
        raise ValueError("用例缺少必需字段 holders（每行持有人）")
    condition = spec.get("condition", spec.get("approval"))
    if condition is None:
        raise ValueError("用例缺少必需字段 condition（审批条件）")
    return {
        "name": spec.get("name", "CLI 验收用例"),
        "prime": spec["prime"] if "prime" in spec else spec["p"],
        "matrix": spec["matrix"],
        "holders": spec["holders"],
        "condition": condition,
        "parties": spec.get("parties"),
        "random_layout": spec.get("random_layout", "independent"),
    }


def run_specs(spec_data: Any) -> List[AcceptanceReport]:
    if isinstance(spec_data, list):
        reports = []
        for i, item in enumerate(spec_data):
            if not isinstance(item, dict):
                raise ValueError(f"用例列表第 {i} 项必须是对象")
            reports.append(verify_acceptance(**spec_to_kwargs(item)))
        return reports
    if isinstance(spec_data, dict):
        return [verify_acceptance(**spec_to_kwargs(spec_data))]
    raise ValueError("JSON 顶层必须是用例对象或用例数组")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m custody_acceptance",
        description="保管室线性分片审批验收库：核对线性可还原集合与嵌套审批允许集合。",
    )
    parser.add_argument("spec", help="JSON 用例文件路径（单个用例或用例数组）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON 报告")
    parser.add_argument("--out", help="把输出写入指定文件（默认打印到标准输出）")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="任一用例存在差异时以退出码 1 结束（便于 CI 验收）",
    )
    parser.add_argument(
        "--max-detail",
        type=int,
        default=8,
        help="文本报告最多展开多少个最少差异明细（默认 8）",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        spec_text = Path(args.spec).read_text(encoding="utf-8")
        spec_data = json.loads(spec_text)
        reports = run_specs(spec_data)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"[custody_acceptance] 输入错误: {exc}", file=sys.stderr)
        return 2

    if args.json:
        payload = [r.to_dict() for r in reports]
        output = json.dumps(payload if len(payload) != 1 else payload[0],
                             ensure_ascii=False, indent=2)
    else:
        chunks = [render_report(r, max_detail=args.max_detail) for r in reports]
        output = "\n\n".join(chunks)

    if args.out:
        Path(args.out).write_text(output + "\n", encoding="utf-8")
        print(f"报告已写入 {args.out}")
    else:
        # macOS 终端通常是 UTF-8；显式重配置以保证中文与符号正常
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass
        print(output)

    if args.strict and any(not r.matches for r in reports):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
