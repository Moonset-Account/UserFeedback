"""本地合成数据演示：地址翻译模块的关键场景。

运行：python3 scripts/synthetic_demo.py
（仅使用标准库与本工作区的 address_translation 模块，不联网、不装依赖。）
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from address_translation import (  # noqa: E402
    DeviceTree,
    Node,
    Status,
    Window,
    maximal_status_runs,
    translate,
)


def build_convergence_tree(ambiguous: bool = False) -> DeviceTree:
    """构造“子层看似冲突、到根层汇合”的两层重叠窗口树。

    soc 层两个重叠窗口把查询 [0x1000,0x2000) 分别送到 pbus 的
    [0x101000,0x102000) 与 [0x200000,0x201000)（子层映射看似冲突）；
    pbus 层两个互不重叠的窗口用互补平移把两条链送到同一根区间
    [0xf01000,0xf02000)。ambiguous=True 时把第二条上层窗口改成恒等，
    两条链在根上确实分开，形成歧义。
    """
    root = Node("root", address_cells=2, size_cells=2)
    pbus_ranges = [
        Window(child=0x100000, parent=0xF00000, length=0x10000, index=0),
        Window(
            child=0x200000,
            parent=0x200000 if ambiguous else 0xF01000,
            length=0x2000,
            index=1,
        ),
    ]
    pbus = Node("pbus", address_cells=1, size_cells=1, parent=root, ranges=pbus_ranges)
    soc = Node(
        "soc",
        address_cells=1,
        size_cells=1,
        parent=pbus,
        ranges=[
            Window(child=0x000000, parent=0x100000, length=0x10000, index=0),
            Window(child=0x1000, parent=0x200000, length=0x2000, index=1),
        ],
    )
    return DeviceTree({"root": root, "pbus": pbus, "soc": soc}, "root")


def show(title: str, segments) -> None:
    print(f"\n=== {title} ===")
    for s in segments:
        root = (
            f"root=[0x{s.root_start:x}, 0x{s.root_end:x})"
            if s.root_start is not None
            else "root=<见 paths>"
        )
        print(
            f"  [{s.start:#x}, {s.end:#x}) {s.status.chinese}({s.status.value}) "
            f"{root} paths={len(s.paths)} "
            f"routes-per-path={[len(p.routes) for p in s.paths]}"
        )
        for p in s.paths:
            chains = [
                " -> ".join(
                    f"{st.node}:{st.kind}"
                    + (f"#{st.window_index}" if st.window_index is not None else "")
                    for st in r.steps
                )
                for r in p.routes
            ]
            print(f"      RootPath [0x{p.root_start:x}, 0x{p.root_end:x}) offset=0x{p.root_start - s.start:x}")
            for c in chains:
                print(f"        chain: {c}")
        for r in s.undecided:
            print(f"      未决: 停在 {r.node} ({r.reason})")
        for r in s.dead:
            print(f"      止步: {r.node} ({r.reason})")


def main() -> None:
    tree = build_convergence_tree(ambiguous=False)
    segs = translate(tree, "soc", 0x1000, 0x1000)
    show("汇合用例（子层冲突 -> 根层同一地址，应合并为确定）", segs)
    runs = maximal_status_runs(segs)
    print("  最大状态段:", [(r.status.value, hex(r.start), hex(r.end)) for r in runs])

    tree2 = build_convergence_tree(ambiguous=True)
    segs2 = translate(tree2, "soc", 0x1000, 0x1000)
    show("分歧用例（根地址确实不同，应报歧义并保留两条路径）", segs2)

    # 首尾相接窗口跨请求 -> 根上若干段
    root = Node("root")
    bus = Node(
        "bus",
        parent=root,
        ranges=[
            Window(0x1000 * i, 0x100000 + 0x1000 * i, 0x1000, index=i)
            for i in range(4)
        ],
    )
    t3 = DeviceTree({"root": root, "bus": bus}, "root")
    show("首尾相接窗口，请求 [0x500,0x3500) 跨 4 窗", translate(t3, "bus", 0x500, 0x3000))

    # 稀疏超大窗口（长度 2^100，绝不逐字节展开）
    big = Node("big", parent=root, ranges=[Window(0, 0x8000_0000_0000_0000_0000_0000_0000, 1 << 100, index=0)])
    t4 = DeviceTree({"root": root, "big": big}, "root")
    show("稀疏超大窗口 length=2^100，查询 [0x10,0x20)", translate(t4, "big", 0x10, 0x10))

    print("\nSMOKE OK")


if __name__ == "__main__":
    main()
