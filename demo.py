"""端到端演示：同一拓扑在不同内存上限与 IO 定价下的最优规划。

运行：python3 demo.py
"""

from batch_planner import Graph, Node, plan


def build_graph(write_cost, read_cost):
    w, r = write_cost, read_cost
    # 顺序复用拓扑：X 被 V、Y 共享，W 汇聚 V/Y，U 同时依赖 W 与 X。
    return Graph([
        Node("X", size=2, exec_cost=5, write_cost=w, read_cost=r),
        Node("V", size=2, exec_cost=1, write_cost=w, read_cost=r,
             parents=("X",)),
        Node("Y", size=1, exec_cost=1, write_cost=w, read_cost=r,
             parents=("X",)),
        Node("W", size=2, exec_cost=1, write_cost=w, read_cost=r,
             parents=("V", "Y")),
        Node("U", size=1, exec_cost=1, write_cost=w, read_cost=r,
             parents=("W", "X")),
    ])


def show(title, result):
    print(title)
    if not result.feasible:
        print(f"  不可执行：blocker={result.blocker}；{result.reason}")
        print()
        return
    print(f"  总耗时={result.total_cost:g}，动作数={len(result.actions)}，"
          f"峰值驻留={result.peak_resident:g}/{result.memory_limit:g}")
    for record in result.replay:
        print(f"    {record.index:2d}. {record.action.kind:7s} "
              f"{record.action.node:2s} 峰值={record.peak_resident:4.1f} "
              f"累计={record.cumulative_cost:5.1f} "
              f"驻留={list(record.resident_after)}")
    print()


if __name__ == "__main__":
    # 1) 廉价 IO：落盘 X 再读回。
    show("廉价 IO（写=读=1），M=5，written 目标：",
         plan(build_graph(1, 1), memory_limit=5, outputs=("U",),
              goal="written"))

    # 2) 昂贵 IO：改为重算 X。
    show("昂贵 IO（写=读=10），M=5，written 目标：",
         plan(build_graph(10, 10), memory_limit=5, outputs=("U",),
              goal="written"))

    # 3) 内存充裕：无中间落盘、无读回。
    show("内存充裕 M=100，written 目标：",
         plan(build_graph(10, 10), memory_limit=100, outputs=("U",),
              goal="written"))

    # 4) 结构性不可执行：计算 V 需要 X(2)+V(2)=4 > M=3。
    show("容量不足 M=3（不可执行，而非代价高）：",
         plan(build_graph(1, 1), memory_limit=3, outputs=("V",),
              goal="written"))
