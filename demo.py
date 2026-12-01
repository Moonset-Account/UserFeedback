"""端到端演示（合成数据，不触网）。"""
from policy_merge import L, R, M, MergeSpec, PosetSpec, solve


def main() -> None:
    left = PosetSpec(
        name="甲馆",
        labels=("公开", "内部", "机密"),
        order=(("公开", "内部"), ("内部", "机密")),
    )
    right = PosetSpec(
        name="乙馆",
        labels=("open", "secret"),
        order=(("open", "secret"),),
    )
    spec = MergeSpec(
        left=left,
        right=right,
        recognize=((L("公开"), R("open")),),
        distinguish=((L("机密"), R("secret")),),
        intermediates=(),
        allowed_relations=(
            (L("内部"), R("secret")),
            (R("secret"), L("内部")),
        ),
        max_levels=8,
    )
    result = solve(spec)
    print("== 有解场景 ==")
    print("feasible:", result.feasible)
    print("elements:", result.elements)
    print("element_refs:", result.element_refs)
    print("cost (新增等级, 新增闭包对):", result.cost)
    print("mapping:")
    for ref, elem in result.mapping:
        print(f"  {ref} -> {elem}")
    print("new_closure_pairs:", result.new_closure_pairs)
    print("table (前 6 行):")
    for row in result.table[:6]:
        print(" ", row)

    # 无解场景
    bad = MergeSpec(
        left=PosetSpec("A", ("p", "q"), ()),
        right=PosetSpec("B", ("r",), ()),
        allowed_relations=(
            (L("p"), R("r")), (R("r"), L("p")),
            (L("q"), R("r")), (R("r"), L("q")),
        ),
    )
    res2 = solve(bad)
    print("\n== 无解场景 ==")
    print("feasible:", res2.feasible)
    print("conflict core:", res2.conflict.constraint_ids)
    for cid, desc in res2.conflict.descriptions:
        print(f"  {cid}: {desc}")
    print("removal witnesses:")
    for w in res2.conflict.removal_witnesses:
        print(f"  remove {w['removed']} -> feasible, cost={w['cost']}")


if __name__ == "__main__":
    main()
