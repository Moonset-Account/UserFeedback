"""诊断问题的数据模型与输入校验。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import FrozenSet, Mapping, Sequence


class Result(str, Enum):
    """只读检查的三值结果。

    ``UNKNOWN`` 表示依赖服务异常时检查无法给出结论，它与
    :attr:`OK` 是不同的观测，绝不能被当成正常结果：分区时未知只会
    和未知归在一起。
    """

    OK = "ok"
    BAD = "bad"
    UNKNOWN = "unknown"

    @classmethod
    def coerce(cls, value: "Result | str") -> "Result":
        if isinstance(value, Result):
            return value
        if not isinstance(value, str):
            raise TypeError(f"结果必须是 Result 或字符串，收到 {type(value)!r}")
        try:
            return cls(value)
        except ValueError as exc:
            raise ValueError(
                f"非法结果 {value!r}，允许值: "
                f"{', '.join(r.value for r in cls)}"
            ) from exc


@dataclass(frozen=True)
class Check:
    """一条只读检查。

    属性:
        check_id: 检查的唯一标识。
        duration: 执行耗时（非负数），同一批并行检查只按最大耗时计费。
        requires: 必须已完成（由上一步解锁）的检查 id 集合。
        parallel_with: 可与本检查并行的检查 id 集合，构造时会被对称化。
    """

    check_id: str
    duration: float
    requires: FrozenSet[str] = frozenset()
    parallel_with: FrozenSet[str] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.check_id, str) or not self.check_id:
            raise ValueError("check_id 必须是非空字符串")
        if isinstance(self.duration, bool) or not isinstance(
            self.duration, (int, float)
        ):
            raise TypeError(f"duration 必须是数值，收到 {type(self.duration)!r}")
        if self.duration < 0:
            raise ValueError(f"检查 {self.check_id!r} 的耗时不能为负")
        if not isinstance(self.requires, frozenset) or not all(
            isinstance(x, str) and x for x in self.requires
        ):
            raise TypeError("requires 必须是字符串的 frozenset")
        if self.check_id in self.requires:
            raise ValueError(f"检查 {self.check_id!r} 不能把自己声明为前置")
        if not isinstance(self.parallel_with, frozenset) or not all(
            isinstance(x, str) and x for x in self.parallel_with
        ):
            raise TypeError("parallel_with 必须是字符串的 frozenset")


@dataclass(frozen=True)
class Problem:
    """一个离线诊断问题实例。

    属性:
        scenario_ids: 候选故障组合（假设）的 id。
        checks: 检查定义，按 id 索引。
        results: ``results[scenario_id][check_id]`` 为该组合下的检查结果。
    """

    scenario_ids: FrozenSet[str]
    checks: Mapping[str, Check]
    results: Mapping[str, Mapping[str, Result]]

    def result_of(self, scenario_id: str, check_id: str) -> Result:
        """取某故障组合下某条检查的三值结果。"""
        return self.results[scenario_id][check_id]


def make_problem(
    scenarios: Sequence[str],
    checks: Sequence[Check],
    results: Mapping[str, Mapping[str, "Result | str"]],
) -> Problem:
    """从普通 Python 容器构造 :class:`Problem`，并完成全部输入校验。

    ``results`` 的值可以是 :class:`Result`，也可以是 ``"ok"``、
    ``"bad"``、``"unknown"`` 字符串。
    """

    if not isinstance(scenarios, (list, tuple, frozenset, set)):
        raise TypeError("scenarios 必须是字符串序列")
    scenario_list = list(scenarios)
    if not scenario_list:
        raise ValueError("至少需要一个候选故障组合")
    if any(not isinstance(s, str) or not s for s in scenario_list):
        raise ValueError("故障组合 id 必须是非空字符串")
    if len(set(scenario_list)) != len(scenario_list):
        raise ValueError("故障组合 id 不能重复")
    scenario_ids = frozenset(scenario_list)

    if not isinstance(checks, (list, tuple)):
        raise TypeError("checks 必须是 Check 序列")
    if not checks:
        raise ValueError("至少需要一条检查定义")
    check_map: dict[str, Check] = {}
    for check in checks:
        if not isinstance(check, Check):
            raise TypeError(f"期望 Check，收到 {type(check)!r}")
        if check.check_id in check_map:
            raise ValueError(f"检查 id 重复: {check.check_id!r}")
        check_map[check.check_id] = check

    # 对称化并行关系。
    symmetric: dict[str, set[str]] = {cid: set() for cid in check_map}
    for cid, check in check_map.items():
        for other in check.parallel_with:
            if other not in check_map:
                raise ValueError(
                    f"检查 {cid!r} 声明了不存在的并行检查 {other!r}"
                )
            symmetric[cid].add(other)
            symmetric[other].add(cid)
    normalized_checks = {
        cid: Check(
            check_id=cid,
            duration=check.duration,
            requires=check.requires,
            parallel_with=frozenset(symmetric[cid]),
        )
        for cid, check in check_map.items()
    }

    for cid, check in normalized_checks.items():
        unknown_requires = [r for r in check.requires if r not in check_map]
        if unknown_requires:
            raise ValueError(
                f"检查 {cid!r} 声明了不存在的前置检查 "
                f"{sorted(unknown_requires)!r}"
            )

    # 前置依赖必须构成有向无环图，否则存在永远无法解锁的检查。
    _assert_acyclic(normalized_checks)

    if not isinstance(results, Mapping):
        raise TypeError("results 必须是映射")
    normalized_results: dict[str, dict[str, Result]] = {}
    for scenario_id in scenario_list:
        if scenario_id not in results:
            raise ValueError(f"故障组合 {scenario_id!r} 缺少检查结果表")
        table = results[scenario_id]
        if not isinstance(table, Mapping):
            raise TypeError(f"{scenario_id!r} 的结果表必须是映射")
        missing = [cid for cid in check_map if cid not in table]
        if missing:
            raise ValueError(
                f"故障组合 {scenario_id!r} 缺少检查结果: {sorted(missing)!r}"
            )
        extra = [cid for cid in table if cid not in check_map]
        if extra:
            raise ValueError(
                f"故障组合 {scenario_id!r} 含未知检查的结果: {sorted(extra)!r}"
            )
        normalized_results[scenario_id] = {
            cid: Result.coerce(table[cid]) for cid in check_map
        }

    return Problem(
        scenario_ids=scenario_ids,
        checks=normalized_checks,
        results=normalized_results,
    )


def _assert_acyclic(check_map: Mapping[str, Check]) -> None:
    """对 requires 关系做 DFS 环检测。"""

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {cid: WHITE for cid in check_map}

    def visit(node: str, stack: list[str]) -> None:
        color[node] = GRAY
        stack.append(node)
        for nxt in sorted(check_map[node].requires):
            if color[nxt] == GRAY:
                cycle = stack[stack.index(nxt):] + [nxt]
                raise ValueError(f"前置依赖存在环: {' -> '.join(cycle)}")
            if color[nxt] == WHITE:
                visit(nxt, stack)
        stack.pop()
        color[node] = BLACK

    for cid in sorted(check_map):
        if color[cid] == WHITE:
            visit(cid, [])
