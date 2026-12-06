"""离线端到端演示（合成数据）：连接 + 投影的来源溯源与撤回复算。

运行：python3 demo.py
"""

from ralgebra import Base, Database, EquiJoin, Project, explain


def main() -> None:
    db = Database({"R": ["a", "b"], "S": ["b", "c"]})
    r1 = db.insert("R", (1, 10))
    db.insert("R", (1, 10))  # 同值、不同永久编号
    db.insert("S", (10, 90))

    plan = Project(EquiJoin(Base("R"), Base("S"), ["b"]), ["a", "c"])
    res = explain(plan, db, (1, 90))
    print("multiplicity:", res.multiplicity)
    print("minimal_witnesses:", [sorted(w) for w in res.minimal_witnesses])
    print("minimal_deletions:", [sorted(d) for d in res.minimal_deletions])
    print(
        "witness_counts:",
        {tuple(sorted(k)): v for k, v in res.witness_counts.items()},
    )

    db.delete("R", r1)  # 撤回一行，编号不复用
    res2 = explain(plan, db, (1, 90))
    print(
        "after delete r1 -> multiplicity:",
        res2.multiplicity,
        "witness:",
        [sorted(w) for w in res2.minimal_witnesses],
    )


if __name__ == "__main__":
    main()
