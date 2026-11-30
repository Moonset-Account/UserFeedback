"""随机化交叉验证：用独立的朴素子集枚举作预言机对照引擎结果。

预言机不共享引擎的位掩码实现，而是对每个子集直接过滤基表、重新连接、
重新聚合成包，再按请求判定可行性与最优解。
"""

import itertools
import random
import unittest

from viewupdater import (
    BaseTable,
    DeleteRequest,
    DeletableRow,
    JoinCondition,
    ProjectionColumn,
    plan_view_deletion,
)
from viewupdater.engine import build_witnesses


def _naive_bag(tables, joins, projections, removed):
    """removed: set[(table_name, key_tuple)]；过滤后完整重算视图包。"""
    kept = []
    for tbl in tables:
        rows = [
            row
            for row in tbl.rows
            if (tbl.name, tuple(row[c] for c in tbl.key_columns)) not in removed
        ]
        kept.append(BaseTable(tbl.name, rows, tbl.key_columns))
    bag: dict[tuple, int] = {}
    for w in build_witnesses(kept, joins, projections):
        bag[w.projected_value] = bag.get(w.projected_value, 0) + 1
    return bag


def _naive_solve(tables, joins, projections, requests, deletable):
    """完全独立的朴素枚举，返回 (feasible, chosen_qualified_ids, bag)。"""
    ordered = sorted(deletable, key=lambda d: d.qualified_id)
    original = _naive_bag(tables, joins, projections, set())
    req = {r.value: r.eliminate for r in requests}
    best = None
    best_bag = None
    for r in range(len(ordered) + 1):
        for combo in itertools.combinations(range(len(ordered)), r):
            removed = {(ordered[i].table, ordered[i].key) for i in combo}
            bag = _naive_bag(tables, joins, projections, removed)
            ok = True
            for value, want in req.items():
                removed_count = original.get(value, 0) - bag.get(value, 0)
                # 删除只能摧毁已存在的见证：消去量必须恰好等于请求量且非负。
                if removed_count != want or removed_count < 0:
                    ok = False
                    break
            if not ok:
                continue
            for value, old in original.items():
                if value not in req and bag.get(value, 0) != old:
                    ok = False
                    break
            if not ok:
                continue
            cost = sum(ordered[i].cost for i in combo)
            signature = tuple(ordered[i].qualified_id for i in combo)
            rank = (cost, len(combo), signature)
            if best is None or rank < best:
                best = rank
                best_bag = bag
    if best is None:
        return False, None, None
    return True, best[2], best_bag


def _random_problem(rng, n_deletable):
    """生成两表等值连接的随机小问题，保证连接图连通。"""
    domain = [0, 1, 2]
    r_rows = []
    r_keys = list(range(1, 7))
    rng.shuffle(r_keys)
    for i, key in enumerate(r_keys):
        r_rows.append({"k1": key, "a": rng.choice(domain)})
    s_rows = []
    s_keys = list(range(10, 16))
    rng.shuffle(s_keys)
    for key in s_keys:
        s_rows.append({"k2": key, "b": rng.choice(domain)})
    r = BaseTable("R", r_rows, ("k1",))
    s = BaseTable("S", s_rows, ("k2",))
    joins = [JoinCondition("R", "a", "S", "b")]
    projections = [
        ProjectionColumn("R", "a", "a"),
        ProjectionColumn("S", "b", "b"),
    ]
    witnesses = build_witnesses([r, s], joins, projections)
    if not witnesses:
        return None

    # 可删行从实际参与见证的行里挑，保证覆盖度随机。
    participating = sorted(
        {(tbl, idx) for w in witnesses for tbl, idx in w.rows.items()}
    )
    rng.shuffle(participating)
    chosen = participating[: min(n_deletable, len(participating))]
    table_by_name = {"R": r, "S": s}
    deletable = [
        DeletableRow(
            tbl,
            table_by_name[tbl].row_key(idx),
            rng.choice([0, 1, 1, 2, 5]),
        )
        for tbl, idx in chosen
    ]

    # 请求值从实际见证投影值里挑 1~2 个，消去量在 1..重数 之间随机，
    # 偶尔故意超过重数以产生无解场景。
    bag: dict[tuple, int] = {}
    for w in witnesses:
        bag[w.projected_value] = bag.get(w.projected_value, 0) + 1
    values = list(bag)
    rng.shuffle(values)
    requests = []
    for value in values[: rng.randint(1, min(2, len(values)))]:
        if rng.random() < 0.25:
            eliminate = bag[value] + rng.randint(1, 2)  # 故意超限
        else:
            eliminate = rng.randint(1, bag[value])
        requests.append(DeleteRequest(value, eliminate))
    return [r, s], joins, projections, requests, deletable, bag


class CrossValidationTest(unittest.TestCase):
    def test_engine_matches_naive_oracle_on_60_random_problems(self):
        rng = random.Random(20261201)
        checked = 0
        feasible_count = 0
        for _ in range(60):
            problem = _random_problem(rng, rng.randint(1, 12))
            if problem is None:
                continue
            tables, joins, projections, requests, deletable, original_bag = problem
            checked += 1

            plan = plan_view_deletion(
                tables, joins, projections, requests, deletable
            )
            feasible, oracle_ids, oracle_bag = _naive_solve(
                tables, joins, projections, requests, deletable
            )
            self.assertEqual(plan.feasible, feasible)

            if feasible:
                feasible_count += 1
                engine_ids = tuple(
                    (d.table, d.key) for d in plan.deletions
                )
                # 预言机按同样的 (代价, 规模, 限定主键序列) 规则选最优；
                # qualified_id 是 (表名, *主键分量)，与引擎 DeletionItem 的
                # (table, key) 在单列主键下形状一致地按规范化元组比较。
                oracle_norm = tuple((qid[0], tuple(qid[1:])) for qid in oracle_ids)
                self.assertEqual(engine_ids, oracle_norm)
                # 引擎重算对照的新重数必须与朴素重算包逐值一致。
                for row in plan.recomputed:
                    self.assertEqual(
                        row.new_multiplicity, oracle_bag.get(row.value, 0)
                    )
                removed = set(engine_ids)
                direct_bag = _naive_bag(tables, joins, projections, removed)
                self.assertEqual(direct_bag, oracle_bag)
                # 精确性：请求值差值恰为请求量，其余值不变。
                for req in requests:
                    self.assertEqual(
                        original_bag.get(req.value, 0)
                        - direct_bag.get(req.value, 0),
                        req.eliminate,
                    )
            else:
                assert plan.infeasibility is not None
                # 无解时最近尝试必须是真实子集，且差异统计自洽。
                closest = plan.infeasibility.closest_attempt
                removed = set(closest.selected)
                # selected 是限定主键（表名+主键），去掉表名后与朴素接口对齐。
                removed_pairs = {(qid[0], tuple(qid[1:])) for qid in removed}
                direct_bag = _naive_bag(
                    tables, joins, projections, removed_pairs
                )
                deficit = 0
                side = 0
                req_map = {r.value: r.eliminate for r in requests}
                for value, old in original_bag.items():
                    new = direct_bag.get(value, 0)
                    if value in req_map:
                        gone = old - new
                        if gone < req_map[value]:
                            deficit += req_map[value] - gone
                        elif gone > req_map[value]:
                            side += gone - req_map[value]
                    elif new != old:
                        side += old - new
                for value, want in req_map.items():
                    if value not in original_bag:
                        deficit += want
                self.assertEqual(closest.remaining_deficit, deficit)
                self.assertEqual(closest.side_effects, side)

        self.assertGreaterEqual(checked, 40)
        self.assertGreater(feasible_count, 5)

    def test_full_sixteen_row_enumeration_matches_oracle(self):
        rng = random.Random(424242)
        problem = _random_problem(rng, 16)
        self.assertIsNotNone(problem)
        tables, joins, projections, requests, deletable, _bag = problem
        # 若随机问题没凑满 16 个可删行，补齐为不参与见证的可删行。
        if len(deletable) < 16:
            existing = {(d.table, d.key) for d in deletable}
            for tbl in tables:
                for idx in range(len(tbl.rows)):
                    key = tbl.row_key(idx)
                    if (tbl.name, key) not in existing and len(deletable) < 16:
                        deletable.append(DeletableRow(tbl.name, key, rng.randint(0, 3)))
                        existing.add((tbl.name, key))
        plan = plan_view_deletion(tables, joins, projections, requests, deletable)
        feasible, oracle_ids, _bag = _naive_solve(
            tables, joins, projections, requests, deletable
        )
        self.assertEqual(plan.feasible, feasible)
        if feasible:
            oracle_norm = tuple((qid[0], tuple(qid[1:])) for qid in oracle_ids)
            self.assertEqual(
                tuple((d.table, d.key) for d in plan.deletions), oracle_norm
            )


if __name__ == "__main__":
    unittest.main()
