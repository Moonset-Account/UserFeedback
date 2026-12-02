"""cardjoin 核心引擎：统计校验、可行实例枚举、空值感知联接与极值搜索。

枚举策略（题面规模内是精确且可解释的）：

* 一张表有 K 个允许整行组合、总行数 N，则一个实例就是非负整数向量
  ``m=(m_0,...,m_{K-1})`` 且 ``sum m_i = N``；
* 这样的向量总数为 C(N+K-1, K-1)，题面轮廓 N<=9、K<=6 时最多 2002 个；
* 对每个向量逐条核对全部选定频数等式，得到全部可行实例；
* 每个实例经双侧过滤与联接键归一化后得到“联接键计数签名”；
* 最小/最大结果行数 = 两侧可行签名两两做点积的严格极值，同时保留达到极值
  的签名所对应的实例，用于生成带重数样表。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional

from .model import (
    MAX_COMPOSITION_VECTORS,
    Endpoint,
    InfeasibleStatsError,
    JoinGroup,
    JoinRequest,
    JoinResult,
    JoinSpec,
    Marginal,
    Predicate,
    SampleRow,
    SampleTable,
    SpecError,
    TableStats,
    ScaleLimitError,
)

# ---------------------------------------------------------------------------
# 运行期类型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TableInstance:
    """一个具体的可行表实例：在 ``stats.allowed_rows`` 上的重数向量。"""

    stats: TableStats
    multiplicities: tuple[int, ...]

    def sample_table(self, side: str) -> SampleTable:
        rows = tuple(
            SampleRow(values=row, multiplicity=mult)
            for row, mult in zip(self.stats.allowed_rows, self.multiplicities)
            if mult > 0
        )
        return SampleTable(
            side=side,
            table_name=self.stats.name,
            columns=self.stats.column_names,
            rows=rows,
            total_rows=self.stats.total_rows,
        )


@dataclass(frozen=True)
class FeasibilityReport:
    """单表统计的可行性校验报告。"""

    stats: TableStats
    feasible: bool
    solution_count: int
    instances: tuple[TableInstance, ...]
    unsat_core: tuple[Marginal, ...]
    messages: tuple[str, ...]

    def require_feasible(self, side: str) -> None:
        if not self.feasible:
            raise InfeasibleStatsError(side, self)


# ---------------------------------------------------------------------------
# 规格校验
# ---------------------------------------------------------------------------

def validate_table(stats: TableStats) -> list[str]:
    """返回表规格的结构性问题列表；空列表表示结构合法（不代表频数可满足）。"""
    problems: list[str] = []

    if not isinstance(stats.name, str) or not stats.name.strip():
        problems.append("表名 name 必须是非空字符串")

    n = stats.total_rows
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        problems.append(f"total_rows 必须是非负整数，得到 {n!r}")

    columns = stats.columns
    if not columns:
        problems.append("每张表至少需要定义一列")

    names: list[str] = []
    for col in columns:
        if not isinstance(col.name, str) or not col.name:
            problems.append(f"存在无名列: {col!r}")
            continue
        if col.name in names:
            problems.append(f"列名重复: {col.name!r}")
        names.append(col.name)
        values = col.values
        if len(values) == 0:
            problems.append(f"列 {col.name!r} 的有限取值 values 不能为空")
        seen: set[Any] = set()
        for v in values:
            if v is None:
                problems.append(
                    f"列 {col.name!r} 的 values 不能包含 None；NULL 请通过 "
                    "allowed_rows / Marginal.key 中的 None 表示"
                )
            elif not isinstance(v, (str, int, float, bool)):
                problems.append(f"列 {col.name!r} 的取值只支持标量，得到 {v!r}")
            try:
                if v in seen:
                    problems.append(f"列 {col.name!r} 的取值重复: {tuple(values)!r}")
                seen.add(v)
            except TypeError:
                problems.append(f"列 {col.name!r} 的取值不可哈希: {v!r}")

    col_map = stats.column_map()

    seen_rows: set[tuple[Any, ...]] = set()
    for idx, row in enumerate(stats.allowed_rows):
        if len(row) != len(columns):
            problems.append(
                f"allowed_rows[{idx}] 长度为 {len(row)}，与列数 {len(columns)} 不一致"
            )
            continue
        try:
            if row in seen_rows:
                problems.append(f"allowed_rows 存在重复的整行组合: {list(row)!r}")
            seen_rows.add(row)
        except TypeError:
            problems.append(f"allowed_rows[{idx}] 含不可哈希值: {list(row)!r}")
        for j, value in enumerate(row):
            if value is None:
                continue
            col = columns[j]
            try:
                in_domain = value in col.values
            except TypeError:
                in_domain = False
            if not in_domain:
                problems.append(
                    f"allowed_rows[{idx}] 的第 {j} 列 {col.name!r} 取值 {value!r} "
                    f"不在有限取值域 {list(col.values)!r} 内"
                )

    for mi, marg in enumerate(stats.marginals):
        prefix = f"marginals[{mi}]"
        for cn in marg.columns:
            if cn not in col_map:
                problems.append(f"{prefix} 引用了不存在的列 {cn!r}")
        for cn, key_value in zip(marg.columns, marg.key):
            if key_value is None:
                continue
            col = col_map.get(cn)
            if col is not None:
                try:
                    ok = key_value in col.values
                except TypeError:
                    ok = False
                if not ok:
                    problems.append(
                        f"{prefix} 的键 ({cn}={key_value!r}) 不在该列取值域 "
                        f"{list(col.values)!r} 内"
                    )
        if isinstance(marg.count, bool) or not isinstance(marg.count, int):
            problems.append(f"{prefix} count 必须是整数，得到 {marg.count!r}")
        elif marg.count < 0:
            problems.append(f"{prefix} count 不能为负: {marg.count}")

    return problems


def validate_filters(stats: TableStats, filters: tuple[Predicate, ...], side: str) -> list[str]:
    problems: list[str] = []
    col_map = stats.column_map()
    for i, pred in enumerate(filters):
        if pred.column not in col_map:
            problems.append(f"{side} 过滤条件[{i}] 引用不存在的列 {pred.column!r}")
        if pred.op in ("in", "not_in"):
            value = pred.value
            if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple, set, frozenset)):
                problems.append(
                    f"{side} 过滤条件[{i}] 的 {pred.op} 需要序列形式的 value，"
                    f"得到 {value!r}"
                )
        if pred.op in ("lt", "le", "gt", "ge") and pred.value is None:
            problems.append(f"{side} 过滤条件[{i}] 的 {pred.op} 需要非 None 的比较值")
    return problems


def validate_request(request: JoinRequest) -> list[str]:
    problems: list[str] = []
    problems.extend(validate_table(request.left))
    problems.extend(validate_table(request.right))
    join = request.join
    lmap = request.left.column_map()
    rmap = request.right.column_map()
    for cn in join.left_columns:
        if cn not in lmap:
            problems.append(f"联接规格引用左表不存在的列 {cn!r}")
    for cn in join.right_columns:
        if cn not in rmap:
            problems.append(f"联接规格引用右表不存在的列 {cn!r}")
    problems.extend(validate_filters(request.left, request.left_filters, "left"))
    problems.extend(validate_filters(request.right, request.right_filters, "right"))
    return problems


def _raise_if_problems(problems: list[str]) -> None:
    if problems:
        raise SpecError("输入规格不合法:\n  - " + "\n  - ".join(problems))


# ---------------------------------------------------------------------------
# 重数向量枚举与频数核对
# ---------------------------------------------------------------------------


def composition_count(total: int, k: int) -> int:
    """非负整数解 x_0+...+x_{k-1}=total 的数量 C(total+k-1, k-1)。"""
    if k <= 0:
        return 1 if total == 0 else 0
    return math.comb(total + k - 1, k - 1)


def iter_compositions(total: int, k: int):
    """生成 ``k`` 个非负整数且和为 ``total`` 的全部元组。"""
    if k == 0:
        if total == 0:
            yield ()
        return
    if k == 1:
        yield (total,)
        return
    for first in range(total + 1):
        for tail in iter_compositions(total - first, k - 1):
            yield (first,) + tail


def marginal_match_indices(stats: TableStats, marg: Marginal) -> tuple[int, ...]:
    """返回 allowed_rows 中与某条频数键完全匹配（含 NULL 坐标）的行下标。"""
    name_to_pos = {name: i for i, name in enumerate(stats.column_names)}
    coords = [name_to_pos[cn] for cn in marg.columns]
    indices: list[int] = []
    for ri, row in enumerate(stats.allowed_rows):
        if all(row[ci] == key_value for ci, key_value in zip(coords, marg.key)):
            indices.append(ri)
    return tuple(indices)


def _check_vector(
    mult: tuple[int, ...],
    marginals: Sequence[Marginal],
    match_sets: Sequence[tuple[int, ...]],
) -> bool:
    for marg, indices in zip(marginals, match_sets):
        observed = 0
        for i in indices:
            observed += mult[i]
        if observed != marg.count:
            return False
    return True


def enumerate_instances(stats: TableStats) -> list[TableInstance]:
    """枚举满足全部频数约束的全部可行实例（结构非法时抛 :class:`SpecError`）。"""
    problems = validate_table(stats)
    _raise_if_problems(problems)

    k = len(stats.allowed_rows)
    total = stats.total_rows
    n_vectors = composition_count(total, k)
    if n_vectors > MAX_COMPOSITION_VECTORS:
        raise ScaleLimitError(
            f"重数向量数 {n_vectors} 超过安全上限 {MAX_COMPOSITION_VECTORS}；"
            "题面轮廓为 total_rows<=9 且 allowed_rows<=6（最多 2002 个向量），"
            "请收窄 allowed_rows 或行数。"
        )

    match_sets = [marginal_match_indices(stats, m) for m in stats.marginals]
    instances: list[TableInstance] = []
    for mult in iter_compositions(total, k):
        if _check_vector(mult, stats.marginals, match_sets):
            instances.append(TableInstance(stats=stats, multiplicities=mult))
    return instances


def has_solution(stats: TableStats, marginal_indices: Optional[Sequence[int]] = None) -> bool:
    """只判断指定频数子集（默认全部）下是否存在可行重数向量，找到即返回。"""
    if marginal_indices is None:
        marginals = stats.marginals
    else:
        marginals = tuple(stats.marginals[i] for i in marginal_indices)
    k = len(stats.allowed_rows)
    match_sets = [marginal_match_indices(stats, m) for m in marginals]
    for mult in iter_compositions(stats.total_rows, k):
        if _check_vector(mult, marginals, match_sets):
            return True
    return False


def find_unsat_core(stats: TableStats) -> tuple[Marginal, ...]:
    """删除式极小不可满足核（MUS 的一个包含极小子集）。

    从全部频数约束出发，逐条尝试删除：若删除后仍不可行则永久删除，否则保留。
    小规模下每个可行性判定只是一次至多 2002 向量的枚举。
    """
    n = len(stats.marginals)
    remaining = list(range(n))
    for idx in range(n):
        trial = [i for i in remaining if i != idx]
        if not has_solution(stats, trial):
            remaining = trial
    return tuple(stats.marginals[i] for i in remaining)


def build_diagnosis(stats: TableStats, core: Sequence[Marginal]) -> tuple[str, ...]:
    messages: list[str] = []
    for m in stats.marginals:
        if m.count > stats.total_rows:
            messages.append(
                f"频数约束 {_brief(m)} 要求 {m.count} 行，但表总行数只有 "
                f"{stats.total_rows}，单看“合理区间”外即不可能。"
            )
        if not marginal_match_indices(stats, m) and m.count > 0:
            messages.append(
                f"频数约束 {_brief(m)} 在给定的 {len(stats.allowed_rows)} 种允许整行组合中"
                "没有任何匹配行，因此该计数无法由这些组合拼出。"
            )
    if core:
        messages.append(
            "以下频数约束互相冲突（删除其中任一条后即可行）: "
            + "；".join(_brief(m) for m in core)
        )
    else:
        messages.append("未找到约束核；请检查规格结构或允许组合集合。")
    return tuple(messages)


def _brief(m: Marginal) -> str:
    cols = ",".join(m.columns)
    key = ",".join("NULL" if k is None else repr(k) for k in m.key)
    return f"({cols})=({key}) 精确 {m.count} 行"


def check_table(stats: TableStats) -> FeasibilityReport:
    """校验一张表并返回可行性报告（不可行时不抛异常，报告中给出冲突核）。"""
    problems = validate_table(stats)
    _raise_if_problems(problems)
    instances = tuple(enumerate_instances(stats))
    if instances:
        return FeasibilityReport(
            stats=stats,
            feasible=True,
            solution_count=len(instances),
            instances=instances,
            unsat_core=(),
            messages=(),
        )
    core = find_unsat_core(stats)
    messages = build_diagnosis(stats, core)
    return FeasibilityReport(
        stats=stats,
        feasible=False,
        solution_count=0,
        instances=(),
        unsat_core=core,
        messages=messages,
    )


# ---------------------------------------------------------------------------
# 过滤、联接键归一化与签名
# ---------------------------------------------------------------------------


def row_passes_filters(row: dict[str, Any], filters: Sequence[Predicate]) -> bool:
    return all(pred.matches(row) for pred in filters)


def make_join_key(
    row: dict[str, Any],
    join_columns: Sequence[str],
    null_equal: Sequence[bool],
) -> Optional[tuple[Scalar, ...]]:
    """把一行投影为联接键。

    任一联接坐标为 NULL 且该列未声明 ``null_equal`` 时，返回 ``None`` 表示
    该行按普通等值联接规则被跳过；否则返回键元组（声明可相等的 NULL 以
    ``None`` 作为键的一部分，两侧用同一哨兵自然匹配）。
    """
    key: list[Any] = []
    for col, can_null_equal in zip(join_columns, null_equal):
        value = row[col]
        if value is None and not can_null_equal:
            return None
        key.append(value)
    return tuple(key)


def build_signature(
    instance: TableInstance,
    join_columns: Sequence[str],
    null_equal: Sequence[bool],
    filters: Sequence[Predicate],
) -> dict[tuple[Any, ...], int]:
    """把一个表实例压缩为“可参与联接的键 -> 行数”签名。"""
    rows = instance.stats.row_dicts()
    signature: dict[tuple[Any, ...], int] = {}
    for pattern_index, multiplicity in enumerate(instance.multiplicities):
        if multiplicity == 0:
            continue
        row = rows[pattern_index]
        if filters and not row_passes_filters(row, filters):
            continue
        key = make_join_key(row, join_columns, null_equal)
        if key is None:
            continue
        signature[key] = signature.get(key, 0) + multiplicity
    return signature


def join_cardinality(sig_left: dict[tuple[Any, ...], int],
                     sig_right: dict[tuple[Any, ...], int]) -> int:
    """两个键计数签名的等值联接结果行数 = Σ_k L[k]·R[k]。"""
    if len(sig_left) > len(sig_right):
        sig_left, sig_right = sig_right, sig_left
    total = 0
    for key, left_count in sig_left.items():
        right_count = sig_right.get(key)
        if right_count:
            total += left_count * right_count
    return total


def join_groups(
    sig_left: dict[tuple[Any, ...], int],
    sig_right: dict[tuple[Any, ...], int],
) -> tuple[JoinGroup, ...]:
    keys = set(sig_left) | set(sig_right)
    ordered = sorted(keys, key=lambda k: tuple(_sort_token(v) for v in k))
    groups: list[JoinGroup] = []
    for key in ordered:
        lc = sig_left.get(key, 0)
        rc = sig_right.get(key, 0)
        if lc and rc:
            groups.append(
                JoinGroup(key=key, left_count=lc, right_count=rc, result_count=lc * rc)
            )
    return tuple(groups)


def _sort_token(value: Any) -> tuple[int, str]:
    # 混合类型（str/int/None）也能稳定排序，仅用于明细展示顺序。
    if value is None:
        return (0, "None")
    return (1, f"{type(value).__name__}:{value!r}")


# ---------------------------------------------------------------------------
# 顶层分析
# ---------------------------------------------------------------------------


@dataclass
class _SignatureEntry:
    signature: dict[tuple[Any, ...], int]
    instance: TableInstance


def _distinct_signature_entries(
    report: FeasibilityReport,
    join_columns: Sequence[str],
    null_equal: Sequence[bool],
    filters: Sequence[Predicate],
) -> list[_SignatureEntry]:
    dedup: dict[frozenset[tuple[tuple[Any, ...], int]], _SignatureEntry] = {}
    for instance in report.instances:
        sig = build_signature(instance, join_columns, null_equal, filters)
        fingerprint = frozenset(sig.items())
        if fingerprint not in dedup:
            dedup[fingerprint] = _SignatureEntry(signature=sig, instance=instance)
    return list(dedup.values())


def analyze_join(request: JoinRequest | dict[str, Any]) -> JoinResult:
    """计算双侧统计下三列（可推广到任意列数）等值联接的最小/最大结果行数。

    参数可以是 :class:`JoinRequest`，也可以是与其 ``from_dict`` 格式一致的
    JSON 风格字典。任一侧统计无可行实例时抛 :class:`InfeasibleStatsError`，
    其 ``side`` 属性指明 ``"left"`` / ``"right"``。
    """
    if isinstance(request, dict):
        request = JoinRequest.from_dict(request)
    problems = validate_request(request)
    _raise_if_problems(problems)

    left_report = check_table(request.left)
    if not left_report.feasible:
        left_report.require_feasible("left")
    right_report = check_table(request.right)
    if not right_report.feasible:
        right_report.require_feasible("right")

    join: JoinSpec = request.join
    left_entries = _distinct_signature_entries(
        left_report, join.left_columns, join.null_equal, request.left_filters
    )
    right_entries = _distinct_signature_entries(
        right_report, join.right_columns, join.null_equal, request.right_filters
    )

    min_count: Optional[int] = None
    max_count = -1
    min_left = min_right = max_left = max_right = None
    evaluated = 0

    for left_entry in left_entries:
        sl = left_entry.signature
        for right_entry in right_entries:
            evaluated += 1
            count = join_cardinality(sl, right_entry.signature)
            if min_count is None or count < min_count:
                min_count = count
                min_left, min_right = left_entry, right_entry
            if count > max_count:
                max_count = count
                max_left, max_right = left_entry, right_entry

    assert min_count is not None and min_left is not None and min_right is not None
    assert max_left is not None and max_right is not None

    minimum = Endpoint(
        kind="min",
        join_rows=min_count,
        left_sample=min_left.instance.sample_table("left"),
        right_sample=min_right.instance.sample_table("right"),
        groups=join_groups(min_left.signature, min_right.signature),
    )
    maximum = Endpoint(
        kind="max",
        join_rows=max_count,
        left_sample=max_left.instance.sample_table("left"),
        right_sample=max_right.instance.sample_table("right"),
        groups=join_groups(max_left.signature, max_right.signature),
    )

    return JoinResult(
        min_rows=min_count,
        max_rows=max_count,
        minimum=minimum,
        maximum=maximum,
        left_solution_count=left_report.solution_count,
        right_solution_count=right_report.solution_count,
        left_signature_count=len(left_entries),
        right_signature_count=len(right_entries),
        evaluated_signature_pairs=evaluated,
    )


def analyze(
    left: TableStats,
    right: TableStats,
    left_join_columns: Sequence[str],
    right_join_columns: Optional[Sequence[str]] = None,
    null_equal: Optional[Sequence[bool]] = None,
    left_filters: Sequence[Predicate] = (),
    right_filters: Sequence[Predicate] = (),
) -> JoinResult:
    """关键词式便捷入口；左右联接列默认同名，``null_equal`` 缺省全 False。"""
    if right_join_columns is None:
        right_join_columns = tuple(left_join_columns)
    join = JoinSpec(
        left_columns=tuple(left_join_columns),
        right_columns=tuple(right_join_columns),
        null_equal=tuple(null_equal) if null_equal is not None else (),
    )
    request = JoinRequest(
        left=left,
        right=right,
        join=join,
        left_filters=tuple(left_filters),
        right_filters=tuple(right_filters),
    )
    return analyze_join(request)
