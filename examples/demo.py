#!/usr/bin/env python3
"""wmmf 库的本地合成数据演示：覆盖正常分配、上限冻结、瓶颈链路、
容量更新与“释放共享链路未必加速每条流”的交错场景。

直接运行：python3 examples/demo.py
（脚本会把仓库根目录加入 sys.path，便于在未安装包时运行。）
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fractions import Fraction  # noqa: E402

from wmmf import (  # noqa: E402
    AllocationEngine,
    Link,
    Flow,
    compute_allocation,
)


def show(title: str, result) -> None:
    print("=" * 72)
    print(title)
    print("-" * 72)
    if not result.feasible:
        print("最低保证不可行，超额端口：")
        for v in result.violations:
            print(
                f"  [超额] {v.link_id}: C={v.capacity} "
                f"需求={v.required_minimum} 超额={v.excess} "
                f"贡献={[(c.flow_id, str(c.min_rate)) for c in v.contributions]}"
            )
        return
    for fid, alloc in result.allocations.items():
        print(
            f"  {fid:>4}: r={alloc.rate!s:>10}  λ={alloc.water_level!s:>10} "
            f"冻结于 {alloc.frozen_by.kind}:{alloc.frozen_by.target} "
            f"瓶颈链路={alloc.bottleneck_links}"
        )
    print("  链路负载:", {k: str(v) for k, v in result.link_loads.items()},
          "饱和:", result.saturated_links)


def main() -> None:
    # 场景 1：单链路、等权、无最低保证 -> 各分 5。
    links = [Link("L", 10)]
    flows = [
        Flow("a", ["L"], weight=1, min_rate=0, max_rate=100),
        Flow("b", ["L"], weight=1, min_rate=0, max_rate=100),
    ]
    show("场景1 单链路等权 (C=10)", compute_allocation(links, flows))

    # 场景 2：加权 1:2 -> 10/3 与 20/3。
    flows_w = [
        Flow("f1", ["L"], weight=1, min_rate=0, max_rate=100),
        Flow("f2", ["L"], weight=2, min_rate=0, max_rate=100),
    ]
    show("场景2 加权 1:2 (C=10)", compute_allocation(links, flows_w))

    # 场景 3：最低保证 2+3，余量按等权分。
    flows_m = [
        Flow("m1", ["L"], weight=1, min_rate=2, max_rate=100),
        Flow("m2", ["L"], weight=1, min_rate=3, max_rate=100),
    ]
    show("场景3 最低保证 2/3 (C=10)", compute_allocation(links, flows_m))

    # 场景 4：最低保证本身超额 -> 列出具体端口。
    bad = [
        Link("P1", 5),
        Link("P2", 10),
    ]
    bad_flows = [
        Flow("x1", ["P1"], weight=1, min_rate=3, max_rate=10),
        Flow("x2", ["P1"], weight=1, min_rate=3, max_rate=10),
        Flow("x3", ["P2"], weight=1, min_rate=8, max_rate=20),
    ]
    show("场景4 最低保证超额", compute_allocation(bad, bad_flows))

    # 场景 5：共享链路 L，f1 上限 4 先冻结，f2 取剩余 6；
    #         L 扩容到 20 后 f1 不变、f2 升到 16。
    shared_links = [Link("L", 10)]
    shared_flows = [
        Flow("f1", ["L"], weight=1, min_rate=0, max_rate=4),
        Flow("f2", ["L"], weight=1, min_rate=0, max_rate=100),
    ]
    engine = AllocationEngine(shared_links, shared_flows)
    show("场景5a 共享链路 C=10（f1 受上限）", engine.solve())
    show("场景5b L 扩容到 20 后重算（f1 不加速）",
         engine.update_link_capacity("L", 20))

    # 场景 6：双链路交错。A 同时经过 L1/L2，B 只经过 L1，C 只经过 L2；
    #         初始两链路均为 10，三者同水位 5；L1 扩容到 20 后
    #         只有 B 加速到 15，A 仍被 L2 钉在 5。
    topo_links = [Link("L1", 10), Link("L2", 10)]
    topo_flows = [
        Flow("A", ["L1", "L2"], weight=1, min_rate=0, max_rate=100),
        Flow("B", ["L1"], weight=1, min_rate=0, max_rate=100),
        Flow("C", ["L2"], weight=1, min_rate=0, max_rate=100),
    ]
    topo = AllocationEngine(topo_links, topo_flows)
    show("场景6a 双链路交错 L1=L2=10", topo.solve())
    show("场景6b 仅释放 L1 到 20（A 不加速，B 5->15）",
         topo.update_link_capacity("L1", 20))
    show("场景6c 再释放 L2 到 20（A 5->10）",
         topo.update_link_capacity("L2", 20))

    # 场景 7：并列饱和同一水位（两条互不相交链路，事件水位均为 5）。
    para_links = [Link("L1", 10), Link("L2", 20)]
    para_flows = [
        Flow("a", ["L1"], weight=1, min_rate=0, max_rate=100),
        Flow("b", ["L1"], weight=1, min_rate=0, max_rate=100),
        Flow("c", ["L2"], weight=2, min_rate=0, max_rate=100),
        Flow("d", ["L2"], weight=2, min_rate=0, max_rate=100),
    ]
    result = compute_allocation(para_links, para_flows)
    show("场景7 并列饱和同水位 λ=5", result)
    levels = {a.flow_id: a.water_level for a in result.allocations.values()}
    assert all(level == Fraction(5) for level in levels.values()), levels
    print("\n断言通过：场景7 所有受限流水位均为", Fraction(5))


if __name__ == "__main__":
    main()
