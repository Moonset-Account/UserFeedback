"""端到端演示：用本地合成发布包打印核对结论。

运行（在仓库根目录）：
    python3 -I examples/demo.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from capaudit import Reconciler  # noqa: E402
from fixtures import build_package  # noqa: E402


def main() -> None:
    reconciler = Reconciler(build_package())

    print("== 跨架构裸编号语义冲突 ==")
    for number, entries in reconciler.number_collisions():
        rendered = ", ".join(f"{arch}={semantic}" for arch, semantic in entries)
        print(f"  编号 {number}: {rendered}")

    report = reconciler.audit("aa64", "normal")
    print("\n== 超额能力（含继承路径） ==")
    for finding in report.all_excess():
        print(f"  [{finding.service}] {finding.semantic}: {finding.explanation}")

    print("\n== 实际已撤去的授权 ==")
    for removal in report.all_removals():
        print(f"  [{removal.service}] {removal.explanation}")

    print("\n== 待核条目 ==")
    for item in report.pending:
        print(f"  {item.kind.value}: {item.detail}")

    switch = reconciler.switch_mode("aa64", "boot", "normal")
    print("\n== 模式切换 boot -> normal：仍依赖旧祖先进程 ==")
    for finding in switch.stale_ancestor:
        print(f"  [{finding.service}] {finding.semantic}: {finding.explanation}")

    print("\n== 模式切换 boot -> normal：需要重新确认 ==")
    for finding in switch.reconfirm:
        print(f"  [{finding.service}] {finding.semantic}: {finding.explanation}")

    print("\n== 未知架构 ==")
    unknown = reconciler.audit("risc-v", "normal")
    for item in unknown.pending:
        print(f"  {item.kind.value}: {item.detail}")


if __name__ == "__main__":
    main()
