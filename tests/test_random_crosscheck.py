"""随机合成小域上的独立预言机交叉复核。

库内求值器/枚举器与本文件中的“朴素列表语义”参考实现相互独立：

* 参考实现把每个向量展开成带重复行的 Python 列表，用最直接的嵌套循环
  实现连接/左外连接、用 ``dict.fromkeys`` 实现去重、用列表拼接实现并集，
  再用 ``collections.Counter`` 数重数；
* 参考枚举用 ``itertools.product`` 遍历全部向量并按
  ``(sum(v), v)`` 手工取最小反例；唯一约束判定也在本文件内独立重写。

固定随机种子，保证可复现；若库的求值、约束过滤或最小性选择有任何偏差，
这里都会失败。
"""

import random
import unittest
from collections import Counter
from itertools import product

from bagquery import (
    Distinct,
    EquiJoin,
    LeftOuterJoin,
    Project,
    QueryDomain,
    Scan,
    TableSpec,
    Union,
    check_equivalence,
)

SEED = 20261202
VALUE_POOL = [0, 1, 2, "a", "b"]
CASE_COUNT = 160


# ---------------------------------------------------------------------------
# 随机输入生成
# ---------------------------------------------------------------------------

def random_domain(rng: random.Random) -> QueryDomain:
    tables = []
    for t_index in range(rng.randint(1, 2)):
        n_cols = rng.randint(1, 3)
        columns = tuple(f"c{j}" for j in range(n_cols))
        nullable = frozenset(c for c in columns if rng.random() < 0.35)

        candidates = []
        for _ in range(rng.randint(1, 3)):
            row = []
            for column in columns:
                if column in nullable and rng.random() < 0.3:
                    row.append(None)
                else:
                    row.append(rng.choice(VALUE_POOL))
            candidates.append(tuple(row))

        caps = tuple(rng.randint(0, 2) for _ in candidates)

        unique_keys = ()
        if rng.random() < 0.6:
            key_size = rng.randint(1, min(2, n_cols))
            unique_keys = (tuple(rng.sample(list(columns), key_size)),)

        tables.append(
            TableSpec(
                name=f"T{t_index}",
                columns=columns,
                candidates=tuple(candidates),
                caps=caps,
                nullable=nullable,
                unique_keys=unique_keys,
            )
        )
    return QueryDomain(tuple(tables))


def gen_tree(domain: QueryDomain, rng: random.Random, depth: int = 0):
    """生成一棵形状合法的随机树，返回 ``(node, 输出元数)``。"""
    names = [table.name for table in domain.tables]
    if depth >= 3:
        kind = "scan"
    else:
        kind = rng.choice(
            ["scan", "project", "join", "left", "distinct", "union"]
        )

    if kind == "scan":
        name = rng.choice(names)
        return Scan(name), len(domain.table(name).columns)

    if kind == "project":
        child, arity = gen_tree(domain, rng, depth + 1)
        width = rng.randint(1, min(arity, 3))
        columns = tuple(rng.randrange(arity) for _ in range(width))
        return Project(child, columns), len(columns)

    if kind in ("join", "left"):
        left, left_arity = gen_tree(domain, rng, depth + 1)
        right, right_arity = gen_tree(domain, rng, depth + 1)
        pair_count = rng.randint(1, 2)
        on = tuple(
            (rng.randrange(left_arity), rng.randrange(right_arity))
            for _ in range(pair_count)
        )
        if kind == "join":
            return EquiJoin(left, right, on), left_arity + right_arity
        return LeftOuterJoin(left, right, on), left_arity + right_arity

    if kind == "distinct":
        child, arity = gen_tree(domain, rng, depth + 1)
        return Distinct(child), arity

    # union：两侧各自先投影成相同宽度，保证元数一致
    left_child, left_arity = gen_tree(domain, rng, depth + 1)
    right_child, right_arity = gen_tree(domain, rng, depth + 1)
    width = rng.randint(1, min(left_arity, right_arity, 3))
    left_proj = Project(left_child, tuple(rng.sample(range(left_arity), width)))
    right_proj = Project(right_child, tuple(rng.sample(range(right_arity), width)))
    return Union(left_proj, right_proj), width


# ---------------------------------------------------------------------------
# 独立参考实现（朴素列表语义）
# ---------------------------------------------------------------------------

def ref_eval(node, db: dict[str, list[tuple]], domain: QueryDomain):
    if isinstance(node, Scan):
        return list(db[node.table]), len(domain.table(node.table).columns)

    if isinstance(node, Project):
        rows, _ = ref_eval(node.child, db, domain)
        return [tuple(row[i] for i in node.columns) for row in rows], len(node.columns)

    if isinstance(node, (EquiJoin, LeftOuterJoin)):
        left_rows, left_arity = ref_eval(node.left, db, domain)
        right_rows, right_arity = ref_eval(node.right, db, domain)
        output = []
        for left_row in left_rows:
            matched_right = []
            for right_row in right_rows:
                if all(
                    left_row[li] is not None
                    and right_row[ri] is not None
                    and left_row[li] == right_row[ri]
                    for li, ri in node.on
                ):
                    matched_right.append(right_row)
            if isinstance(node, EquiJoin):
                output.extend(left_row + right_row for right_row in matched_right)
            elif matched_right:
                output.extend(left_row + right_row for right_row in matched_right)
            else:
                output.append(left_row + (None,) * right_arity)
        return output, left_arity + right_arity

    if isinstance(node, Distinct):
        rows, arity = ref_eval(node.child, db, domain)
        return list(dict.fromkeys(rows)), arity

    if isinstance(node, Union):
        left_rows, left_arity = ref_eval(node.left, db, domain)
        right_rows, right_arity = ref_eval(node.right, db, domain)
        assert left_arity == right_arity
        return left_rows + right_rows, left_arity

    raise AssertionError(f"未知节点 {type(node)}")


def ref_valid_vector(domain: QueryDomain, vector: tuple[int, ...]) -> bool:
    offset = 0
    for table in domain.tables:
        table_vector = vector[offset : offset + len(table.candidates)]
        offset += len(table.candidates)
        for key in table.unique_keys:
            indexes = [table.columns.index(column) for column in key]
            totals: dict[tuple, int] = {}
            for row, multiplicity in zip(table.candidates, table_vector):
                if multiplicity == 0:
                    continue
                key_value = tuple(row[i] for i in indexes)
                if any(value is None for value in key_value):
                    continue
                totals[key_value] = totals.get(key_value, 0) + multiplicity
            if any(total > 1 for total in totals.values()):
                return False
    return True


def expand_instance(domain: QueryDomain, vector: tuple[int, ...]):
    db = {table.name: [] for table in domain.tables}
    offset = 0
    for table in domain.tables:
        table_vector = vector[offset : offset + len(table.candidates)]
        offset += len(table.candidates)
        for row, multiplicity in zip(table.candidates, table_vector):
            db[table.name].extend([tuple(row)] * multiplicity)
    return db


def brute_force(domain: QueryDomain, q1, q2):
    """返回 ``(最佳反例键或 None, 合法向量数, 最佳向量两侧 Counter)``。"""
    caps = domain.caps_vector()
    best_key = None
    best_vector = None
    best_c1 = best_c2 = None
    valid_count = 0
    for vector in product(*[range(cap + 1) for cap in caps]):
        vector = tuple(vector)
        if not ref_valid_vector(domain, vector):
            continue
        valid_count += 1
        db = expand_instance(domain, vector)
        c1 = Counter(ref_eval(q1, db, domain)[0])
        c2 = Counter(ref_eval(q2, db, domain)[0])
        if c1 != c2:
            key = (sum(vector), vector)
            if best_key is None or key < best_key:
                best_key = key
                best_vector = vector
                best_c1, best_c2 = c1, c2
    return best_vector, valid_count, best_c1, best_c2


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------

class TestRandomCrossCheck(unittest.TestCase):
    def test_library_matches_independent_oracle(self):
        rng = random.Random(SEED)
        non_equivalent_cases = 0
        equivalent_cases = 0

        for case_index in range(CASE_COUNT):
            case_rng = random.Random(SEED + case_index * 7919)
            domain = random_domain(case_rng)
            q1, _ = gen_tree(domain, case_rng)
            q2, _ = gen_tree(domain, case_rng)

            expected_ce, valid_count, exp_c1, exp_c2 = brute_force(domain, q1, q2)
            report = check_equivalence(domain, q1, q2)

            self.assertEqual(
                report.boundary.valid_vector_count,
                valid_count,
                msg=f"case {case_index}: 合法向量数不一致",
            )

            if expected_ce is None:
                equivalent_cases += 1
                self.assertTrue(
                    report.equivalent,
                    msg=(
                        f"case {case_index}: 预言机认为等价，但库报告差异 "
                        f"vector={report.counterexample.vector if report.counterexample else None}"
                    ),
                )
                self.assertIsNone(report.counterexample)
            else:
                non_equivalent_cases += 1
                self.assertFalse(
                    report.equivalent,
                    msg=f"case {case_index}: 预言机找到反例 {expected_ce}，库却报告等价",
                )
                ce = report.counterexample
                self.assertEqual(
                    ce.vector,
                    expected_ce,
                    msg=(
                        f"case {case_index}: 最小反例不一致 "
                        f"library={ce.vector} oracle={expected_ce} "
                        f"domain={domain.tables!r}"
                    ),
                )
                # 两侧输出袋的完整计数必须与独立实现一致
                self.assertEqual(ce.q1_bag.as_dict(), dict(exp_c1))
                self.assertEqual(ce.q2_bag.as_dict(), dict(exp_c2))
                # diff 条目内容一致（顺序由库保证确定性）
                oracle_diff = {
                    row: (exp_c1.get(row, 0), exp_c2.get(row, 0))
                    for row in set(exp_c1) | set(exp_c2)
                    if exp_c1.get(row, 0) != exp_c2.get(row, 0)
                }
                library_diff = {
                    entry.row: (entry.q1_count, entry.q2_count) for entry in ce.diff
                }
                self.assertEqual(library_diff, oracle_diff)

        # 确保随机复核确实大量走到了“有差异”路径（否则交叉验证力度不足）
        print(
            f"\n[random-crosscheck] {CASE_COUNT} cases: "
            f"{non_equivalent_cases} non-equivalent, {equivalent_cases} equivalent"
        )
        self.assertGreaterEqual(non_equivalent_cases, 40)


if __name__ == "__main__":
    unittest.main()
