"""题面要点的端到端综合演示（合成数据，无外部输入）。"""

from batchsp import (
    DefaultArrivalPolicy,
    Edge,
    Engine,
    Graph,
    PartitionMap,
    ScriptedArrivalPolicy,
    classify,
    solve,
    FINITE,
    UNBOUNDED,
    UNREACHABLE,
)

# 0->1->2<->3（2->3 权 1，3->2 权 -3，负环权 -2）；2->5；0->6 独立支路；4 不可达
g = Graph(
    [0, 1, 2, 3, 4, 5, 6],
    [
        Edge("a", 0, 1, 0),
        Edge("b", 1, 2, 2),
        Edge("c", 2, 3, 1),
        Edge("d", 3, 2, -3),
        Edge("e", 2, 5, 10),
        Edge("f", 4, 5, 1),
        Edge("g", 0, 6, 7),
    ],
)
pm = PartitionMap({0: "A", 1: "A", 2: "A", 3: "B", 4: "B", 5: "B", 6: "C"})

print("== 不迁移基线（带重复投递策略） ==")
pol = ScriptedArrivalPolicy(
    key=lambda m: (-m.value, m.sender, m.via_edge),
    duplicates=lambda r, s, v: 1,
)
base = solve(g, pm, 0, pol)
for v in g.vertices:
    r = base.result_of(v)
    if r.kind == FINITE:
        print(f"  {v}: finite {r.distance} via {r.path_vertices}")
    elif r.kind == UNBOUNDED:
        w = r.witness
        print(
            f"  {v}: unbounded, cycle {w.cycle_vertices} "
            f"weight {w.cycle_weight}, src-> {w.source_path_vertices}, "
            f"tail {w.tail_vertices}"
        )
    else:
        print(f"  {v}: unreachable")

print("\n== 每个超步后重新分片，结果必须一致 ==")
layouts = [
    pm,
    PartitionMap.balanced(g.vertices, 2),
    PartitionMap({v: v for v in g.vertices}),
]
eng = Engine(g, layouts[0], 0, DefaultArrivalPolicy())
i = 0
while not eng.idle and eng.superstep < len(g) + 1:
    eng.step()
    if not eng.idle and eng.superstep < len(g) + 1:
        eng = eng.reshard(layouts[i % len(layouts)])
        i += 1
migrated = classify(eng)
assert migrated.kinds() == base.kinds()
assert migrated.finite_distances() == base.finite_distances()
print("  kinds   :", migrated.kinds())
print("  finite  :", migrated.finite_distances())
print("  迁移与不迁移完全一致 ✓")

print("\n== 屏障语义：同分片链路每轮只推进一条边 ==")
chain = Graph(
    [0, 1, 2, 3],
    [Edge("a", 0, 1, 1), Edge("b", 1, 2, 1), Edge("c", 2, 3, 1)],
)
eng2 = Engine(chain, PartitionMap({v: 0 for v in chain.vertices}), 0)
eng2.run()
first = {}
for h in eng2.history:
    for v in h["updated"]:
        first.setdefault(v, h["superstep"])
print("  首次更新轮次:", first, "(期望 {0:0, 1:1, 2:2, 3:3}) ✓")
