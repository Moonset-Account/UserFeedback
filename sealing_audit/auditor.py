"""封后串封核对求解器。

思路（材料上限 10 张实体页）：

1. 把"不能拆开的连续折页束"预聚合成不可拆单元（单元 = 单页或整束），
   单元内部顺序固定，单元必须整体进入同一个封套。
2. 用记忆化深度优先搜索枚举每个封套在以下约束下的全部单元排列：
   总张数、前/后可见页签、同文件页序、单元不可拆、每张实体页全批只用一次。
3. 上层记忆化 DP 把各封套的可行排列拼接成全部"相容装封"，并同时聚合：
   相容装封总数、与应有页序完全一致的装封数、每个封套每个页签位置在所有
   相容装封中可能对应的实体页集合。
4. 按题面给出三种结论；无任何相容装封时单列冲突记录。

输出只含不透明编号与封内位置序号，不含正文或收件人姓名。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Mapping

from .models import (
    AuditResult,
    ConflictRecord,
    EnvelopePosition,
    Page,
    Problem,
    RecipientPlan,
)
from .constants import ALL_CORRECT, ALL_MISINSERTED, INSUFFICIENT_EVIDENCE, CONFLICT

_NEG_INF = -(10**18)


@dataclass(frozen=True)
class _Unit:
    """装封枚举的最小原子：单页或不可拆折页束。"""

    unit_id: str
    pages: tuple[str, ...]
    document_id: str
    first_index: int
    last_index: int

    @property
    def size(self) -> int:
        return len(self.pages)


@dataclass
class _LocalAgg:
    """单个封套局部枚举的聚合值。"""

    count: int = 0
    exact: int = 0
    pos_pages: dict[int, set[str]] = field(default_factory=dict)

    def clone(self) -> "_LocalAgg":
        return _LocalAgg(
            self.count,
            self.exact,
            {pos: set(pages) for pos, pages in self.pos_pages.items()},
        )


@dataclass
class _Agg:
    """跨封套 DP 的聚合值。"""

    count: int = 0
    exact: int = 0
    # envelope_id -> position -> 可能实体页集合
    positions: dict[str, dict[int, set[str]]] = field(default_factory=dict)


class _Solver:
    def __init__(self, problem: Problem) -> None:
        self.problem = problem
        self.pages: dict[str, Page] = {p.page_id: p for p in problem.pages}
        self.units: tuple[_Unit, ...] = self._build_units()
        self.unit_by_id = {u.unit_id: u for u in self.units}
        self.page_to_unit: dict[str, _Unit] = {}
        for unit in self.units:
            for page_id in unit.pages:
                self.page_to_unit[page_id] = unit

        docs = sorted({p.document_id for p in problem.pages})
        self.doc_slot = {doc: i for i, doc in enumerate(docs)}
        self.all_units_fs = frozenset(u.unit_id for u in self.units)
        self.initial_doc_state = tuple(_NEG_INF for _ in docs)

        self.envelopes = problem.envelopes
        self.expected_units: list[tuple[_Unit, ...] | None] = [
            self._expand_expected(plan) for plan in problem.recipients
        ]

        self.front_units: list[frozenset[str]] = []
        self.back_units: list[frozenset[str]] = []
        for scan in problem.envelopes:
            self.front_units.append(self._tab_end_units(scan.front_tab, is_front=True))
            self.back_units.append(self._tab_end_units(scan.back_tab, is_front=False))

    # ------------------------------------------------------------------ 预处理
    def _build_units(self) -> tuple[_Unit, ...]:
        bundled: set[str] = set()
        units: list[_Unit] = []
        for bundle in self.problem.bundles:
            docs = {self.pages[pid].document_id for pid in bundle.page_ids}
            assert len(docs) == 1  # 校验层已保证
            indices = [self.pages[pid].doc_index for pid in bundle.page_ids]
            units.append(
                _Unit(
                    unit_id=f"bundle:{bundle.bundle_id}",
                    pages=bundle.page_ids,
                    document_id=next(iter(docs)),
                    first_index=indices[0],
                    last_index=indices[-1],
                )
            )
            bundled.update(bundle.page_ids)
        for page in self.problem.pages:
            if page.page_id not in bundled:
                units.append(
                    _Unit(
                        unit_id=f"page:{page.page_id}",
                        pages=(page.page_id,),
                        document_id=page.document_id,
                        first_index=page.doc_index,
                        last_index=page.doc_index,
                    )
                )
        units.sort(key=lambda u: u.unit_id)
        return tuple(units)

    def _expand_expected(self, plan: RecipientPlan) -> tuple[_Unit, ...] | None:
        """把应有页序展开为单元序列；若折页束在应有页序中被隔开则无法精确匹配。"""
        seq: list[_Unit] = []
        i = 0
        pages = plan.expected_page_ids
        while i < len(pages):
            unit = self.page_to_unit[pages[i]]
            if tuple(pages[i : i + unit.size]) != unit.pages:
                return None
            seq.append(unit)
            i += unit.size
        return tuple(seq)

    def _tab_end_units(self, tab_id: str, is_front: bool) -> frozenset[str]:
        candidates = self.problem.tab_candidates[tab_id]
        result: set[str] = set()
        for page_id in candidates:
            unit = self.page_to_unit[page_id]
            endpoint = unit.pages[0] if is_front else unit.pages[-1]
            if endpoint == page_id:
                result.add(unit.unit_id)
        return frozenset(result)

    # ----------------------------------------------------------- 单封套局部枚举
    def _enumerate_envelope(
        self, env_index: int, initial_remaining: frozenset[str]
    ) -> dict[frozenset[str], _LocalAgg]:
        scan = self.envelopes[env_index]
        n = scan.sheet_count
        expected_seq = self.expected_units[env_index]
        front_allowed = self.front_units[env_index]
        back_allowed = self.back_units[env_index]
        units = self.units
        unit_by_id = self.unit_by_id
        doc_slot = self.doc_slot

        def matches_expected(pos: int, unit: _Unit) -> bool:
            return (
                expected_seq is not None
                and pos < len(expected_seq)
                and expected_seq[pos] is unit
            )

        @lru_cache(maxsize=None)
        def local(
            pos: int,
            remaining: frozenset[str],
            doc_state: tuple[int, ...],
            exact_prefix: bool,
        ) -> dict[frozenset[str], _LocalAgg]:
            if pos == n:
                return {
                    remaining: _LocalAgg(
                        1, 1 if exact_prefix else 0, {}
                    )
                }
            capacity = n - pos
            out: dict[frozenset[str], _LocalAgg] = {}
            for unit_id in sorted(remaining):
                unit = unit_by_id[unit_id]
                if unit.size > capacity:
                    continue
                slot = doc_slot[unit.document_id]
                if unit.first_index <= doc_state[slot]:
                    continue  # 同一份文件的页必须保持页序
                if pos == 0 and unit.unit_id not in front_allowed:
                    continue
                if pos + unit.size == n and unit.unit_id not in back_allowed:
                    continue
                new_state = list(doc_state)
                new_state[slot] = max(new_state[slot], unit.last_index)
                sub = local(
                    pos + unit.size,
                    remaining - {unit_id},
                    tuple(new_state),
                    exact_prefix and matches_expected(pos, unit),
                )
                for leftover, agg in sub.items():
                    # 当前单元占据 pos..pos+size-1，先把这些页并入该分支自身
                    # 的位置映射，再与同一 leftover 的其他分支做并集
                    branch = agg.clone()
                    for offset, page_id in enumerate(unit.pages):
                        branch.pos_pages.setdefault(pos + offset, set()).add(page_id)
                    merged = out.get(leftover)
                    if merged is None:
                        out[leftover] = branch
                    else:
                        merged.count += branch.count
                        merged.exact += branch.exact
                        for p, page_set in branch.pos_pages.items():
                            merged.pos_pages.setdefault(p, set()).update(page_set)
            return out

        # 页序约束只在单个封套内部生效，每个封套从空白页序状态开始
        result = local(0, initial_remaining, self.initial_doc_state, True)
        local.cache_clear()
        return result

    # ------------------------------------------------------------- 跨封套 DP
    def solve(self) -> _Agg:
        envelopes = self.envelopes
        cached_enumerate = lru_cache(maxsize=None)(self._enumerate_envelope)

        @lru_cache(maxsize=None)
        def dp(
            env_index: int, remaining: frozenset[str]
        ) -> _Agg:
            if env_index == len(envelopes):
                return _Agg(1, 1, {}) if not remaining else _Agg(0, 0, {})

            local_options = cached_enumerate(env_index, remaining)
            out = _Agg(0, 0, {})
            envelope_id = envelopes[env_index].envelope_id
            for leftover, lagg in sorted(
                local_options.items(), key=lambda item: sorted(item[0])
            ):
                suffix = dp(env_index + 1, leftover)
                if suffix.count == 0:
                    continue
                out.count += lagg.count * suffix.count
                out.exact += lagg.exact * suffix.exact
                bucket = out.positions.setdefault(envelope_id, {})
                for pos, pages in lagg.pos_pages.items():
                    bucket.setdefault(pos, set()).update(pages)
                for later_env, later_positions in suffix.positions.items():
                    later_bucket = out.positions.setdefault(later_env, {})
                    for pos, pages in later_positions.items():
                        later_bucket.setdefault(pos, set()).update(pages)
            return out

        root = dp(0, self.all_units_fs)
        dp.cache_clear()
        cached_enumerate.cache_clear()
        return root


def problem_from_dict(data: Mapping[str, Any]) -> Problem:
    """从纯字典数据构造并校验 :class:`Problem`。"""
    return Problem.from_dict(data)


def audit_problem(problem: Problem) -> AuditResult:
    """对已校验的 :class:`Problem` 执行封后核对，返回 :class:`AuditResult`。"""
    solver = _Solver(problem)
    agg = solver.solve()

    envelope_positions: dict[str, tuple[EnvelopePosition, ...]] = {}
    rescan: dict[str, tuple[int, ...]] = {}

    if agg.count == 0:
        conflict = ConflictRecord(
            reason_code="no_compatible_packing",
            detail=(
                "在总张数、前后可见页签、同文件页序、折页束不可拆且每张实体页"
                "全批只用一次的约束下，不存在任何相容装封"
            ),
            envelope_ids=tuple(scan.envelope_id for scan in problem.envelopes),
        )
        return AuditResult(
            verdict=CONFLICT,
            compatible_packing_count=0,
            correct_packing_count=0,
            misinserted_packing_count=0,
            rescan_positions={},
            envelope_positions={},
            conflict=conflict,
        )

    for scan in problem.envelopes:
        positions = agg.positions.get(scan.envelope_id, {})
        items: list[EnvelopePosition] = []
        need_rescan: list[int] = []
        for pos in range(scan.sheet_count):
            possible = tuple(sorted(positions.get(pos, set())))
            observed: str | None = None
            if pos == 0:
                observed = scan.front_tab
            if pos == scan.sheet_count - 1:
                observed = (
                    scan.back_tab
                    if observed is None
                    else f"{observed}|{scan.back_tab}"
                )
            items.append(
                EnvelopePosition(
                    envelope_id=scan.envelope_id,
                    position=pos + 1,
                    possible_page_ids=possible,
                    observed_tab=observed,
                )
            )
            # 首尾页签已经可见，不能要求补扫；只列内部且归属不确定的位置
            if (
                0 < pos < scan.sheet_count - 1
                and len(set(possible)) > 1
            ):
                need_rescan.append(pos + 1)
        envelope_positions[scan.envelope_id] = tuple(items)
        rescan[scan.envelope_id] = tuple(need_rescan)

    if agg.exact == agg.count:
        verdict = ALL_CORRECT
    elif agg.exact == 0:
        verdict = ALL_MISINSERTED
    else:
        verdict = INSUFFICIENT_EVIDENCE

    if verdict != INSUFFICIENT_EVIDENCE:
        rescan = {scan.envelope_id: () for scan in problem.envelopes}

    return AuditResult(
        verdict=verdict,
        compatible_packing_count=agg.count,
        correct_packing_count=agg.exact,
        misinserted_packing_count=agg.count - agg.exact,
        rescan_positions=rescan,
        envelope_positions=envelope_positions,
        conflict=None,
    )


def audit_dict(data: Mapping[str, Any]) -> AuditResult:
    """便捷入口：校验字典输入并执行核对。"""
    return audit_problem(problem_from_dict(data))
