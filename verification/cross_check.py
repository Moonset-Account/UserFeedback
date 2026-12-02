"""独立参考实现与随机对拍、规模性能验证（合成数据，本地运行）。

参考实现刻意采用最直白的集合运算，不共用 memory_reclaim 内部的位掩码逻辑，
用于交叉验证规划结果的正确性。

运行：python3 verification/cross_check.py
"""

from __future__ import annotations

import itertools
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from memory_reclaim import InfeasibleTargetError, ReclaimPlanner  # noqa: E402
from memory_reclaim.model import Node, PageMapping, Process  # noqa: E402


def naive_plan(root: Node, target: int, external: set):
    """朴素枚举：纯集合运算的参考实现，返回 (选中id元组, 释放页集合, 损失, 活跃叶)。"""
    nodes = root.iter_nodes()
    leaves = [n for n in nodes if n.is_leaf]
    selectables = sorted(
        [n for n in nodes if n.abort_cost is not None], key=lambda n: n.node_id
    )

    # 页 -> 持有它的叶子 id 集合（去重：同页多进程只计一次）
    page_holders: dict = {}
    locked: set = set()
    for lf in leaves:
        for proc in lf.processes:
            for m in proc.mappings:
                page_holders.setdefault(m.page_id, set()).add(lf.node_id)
                if m.locked:
                    locked.add(m.page_id)

    def subtree_leaves(node):
        if node.is_leaf:
            return {node.node_id}
        out = set()
        for c in node.children:
            out |= subtree_leaves(c)
        return out

    best = None
    max_freeable = 0
    for r in range(len(selectables) + 1):
        for combo in itertools.combinations(selectables, r):
            killed_leaves: set = set()
            loss = 0.0
            for node in combo:
                killed_leaves |= subtree_leaves(node)
                loss += float(node.abort_cost)
            # 约束
            ok = True
            for node in nodes:
                if node.min_active_leaves:
                    alive = len(subtree_leaves(node) - killed_leaves)
                    if alive < node.min_active_leaves:
                        ok = False
                        break
            if not ok:
                continue
            freed = set()
            for page, holders in page_holders.items():
                if page in locked or page in external:
                    continue
                if holders <= killed_leaves:
                    freed.add(page)
            max_freeable = max(max_freeable, len(freed))
            if len(freed) < target:
                continue
            active = len(leaves) - len(killed_leaves)
            ids = tuple(n.node_id for n in combo)
            key = (loss, -active, ids)
            if best is None or key < best[0]:
                best = (key, ids, freed, loss, active)
    if best is None:
        return None, max_freeable
    return best[1:], max_freeable


def random_tree(rng: random.Random):
    """随机生成 2~3 层、3~8 个叶子的树，随机共享页、锁页、约束、损失。"""
    n_leaves = rng.randint(3, 8)
    page_pool = list(range(100, 100 + rng.randint(n_leaves, n_leaves * 3)))
    external = set(rng.sample(page_pool, k=rng.randint(0, 1)))

    children = []
    leaf_id = 0
    groups = rng.randint(1, min(3, n_leaves))
    for g in range(groups):
        size = max(1, n_leaves // groups + (1 if g < n_leaves % groups else 0))
        sub = []
        for _ in range(size):
            leaf_id += 1
            pages = rng.sample(page_pool, k=rng.randint(1, min(4, len(page_pool))))
            mappings = [
                PageMapping(
                    page_id=p,
                    generation=rng.randint(0, 5),
                    locked=(rng.random() < 0.12 and p not in external),
                )
                for p in pages
            ]
            sub.append(
                Node(
                    leaf_id,
                    processes=[Process(f"p{leaf_id}", tuple(mappings))],
                    abort_cost=rng.choice([1, 2, 3, 5, 8, 13]),
                )
            )
        gnode = Node(
            100 + g,
            children=sub,
            abort_cost=(rng.choice([None, 4, 10, 20])),
            min_active_leaves=rng.choice([0, 0, 1]),
        )
        children.append(gnode)
    root = Node(
        1000,
        children=children,
        min_active_leaves=rng.choice([0, 0, 1]),
    )
    return root, external, page_pool


def main() -> int:
    rng = random.Random(20261203)
    trials = 400
    mismatches = 0
    for t in range(trials):
        root, external, page_pool = random_tree(rng)
        planner = ReclaimPlanner(
            root, external_holders={p: "ext" for p in external}
        )
        target = rng.randint(0, max(1, len(page_pool)))
        naive, max_free = naive_plan(root, target, external)
        try:
            plan = planner.plan(target)
        except InfeasibleTargetError as exc:
            if naive is not None:
                print(f"trial {t}: 规划器误判不可行，参考实现可行 target={target}")
                mismatches += 1
            else:
                assert exc.max_freeable == max_free, (
                    f"trial {t}: max_freeable 不一致 {exc.max_freeable} != {max_free}"
                )
            continue
        if naive is None:
            print(f"trial {t}: 规划器给出方案但参考实现认为不可行")
            mismatches += 1
            continue
        ids, freed, loss, active = naive
        if plan.selected_node_ids != ids:
            print(f"trial {t}: 选中节点不一致 {plan.selected_node_ids} != {ids}")
            mismatches += 1
        elif set(plan.freed_page_ids) != freed:
            print(f"trial {t}: 释放页不一致 {set(plan.freed_page_ids)} != {freed}")
            mismatches += 1
        elif abs(plan.business_loss - loss) > 1e-9:
            print(f"trial {t}: 损失不一致 {plan.business_loss} != {loss}")
            mismatches += 1
        elif plan.active_leaf_count != active:
            print(f"trial {t}: 活跃叶不一致 {plan.active_leaf_count} != {active}")
            mismatches += 1
        # 各级剩余叶数之和的不变量：所有节点剩余叶之和 == 按深度分组之和
        s_node = sum(plan.remaining_leaves_by_node.values())
        s_level = sum(plan.remaining_leaves_by_level.values())
        assert s_node == s_level, "剩余叶统计口径不一致"

    print(f"对拍 {trials} 组随机合成树，不一致数：{mismatches}")

    # 规模性能：18 个可选叶子，最坏情况全枚举。
    leaves = [
        Node(
            i,
            processes=[
                Process(f"p{i}", (PageMapping(1000 + i), PageMapping(2000 + i)))
            ],
            abort_cost=i,
        )
        for i in range(1, 19)
    ]
    planner = ReclaimPlanner(Node(0, children=leaves))
    start = time.perf_counter()
    plan = planner.plan(15)
    elapsed = time.perf_counter() - start
    print(
        f"18 可选节点全枚举（2^18={1 << 18} 子集）耗时 {elapsed:.3f}s，"
        f"选中 {len(plan.selected_node_ids)} 个节点，释放 {plan.freed_count} 页"
    )
    # 每叶独占 2 页：目标 15 页至少杀 8 个叶，选损失最小的 1..8。
    assert plan.selected_node_ids == tuple(range(1, 9))
    assert plan.freed_count == 16

    # 最坏情况：没有任何组合满足目标，必须扫完全部子集。
    start = time.perf_counter()
    infeasible_exc = None
    try:
        planner.plan(999)
    except InfeasibleTargetError as caught:
        infeasible_exc = caught
    elapsed_full = time.perf_counter() - start
    assert infeasible_exc is not None, "目标 999 理应不可行"
    print(
        f"不可行目标强制完整枚举耗时 {elapsed_full:.3f}s，"
        f"max_freeable={infeasible_exc.max_freeable}"
    )
    assert infeasible_exc.max_freeable == 36

    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
