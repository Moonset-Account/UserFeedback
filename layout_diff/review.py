"""静态差异审查核心。

方法:在共同兼容声明界定的报文集合上穷举,逐条解码两版布局、
检查取值域与条件约束、比较许可结论。由于样例取值域均已枚举且
每个取值不超过 16 位,穷举是精确(非近似)的静态分析:

  * 字段复用:两版字段可覆盖相同物理位,各自独立解码;
  * 零长选段:不覆盖物理位,解码恒为 0,精确参与判定;
  * 跨整数边界:提取用任意精度位移,跨字节/字边界无截断误差;
  * 局部差异抵消:只比较最终许可结论,字段值不同但结论相同
    (例如求和型判定中两字段互换)不视为分歧。

报告:分歧发生的字段取值区间、被触发/被违反的约束分支,以及
应收紧的兼容声明(按字段投影的取值区间,从声明域中剔除所有
分歧取值;该收紧是可靠的——收紧后的声明域内不存在分歧报文)。
"""
from __future__ import annotations

from dataclasses import dataclass, field as _dc_field
from itertools import product
from typing import Dict, Iterator, List, Mapping, Optional, Set, Tuple

from .model import CompatDecl, Field, Layout

DEFAULT_ENUM_LIMIT = 2_000_000


class ReviewLimitError(RuntimeError):
    """共同兼容范围的枚举规模超过上限。"""


def intervals_of(values) -> List[Tuple[int, int]]:
    """把整数集合压缩为有序闭区间列表,如 {1,2,3,5} -> [(1,3),(5,5)]。"""
    vals = sorted(set(values))
    if not vals:
        return []
    out: List[Tuple[int, int]] = []
    lo = hi = vals[0]
    for v in vals[1:]:
        if v == hi + 1:
            hi = v
        else:
            out.append((lo, hi))
            lo = hi = v
    out.append((lo, hi))
    return out


@dataclass(frozen=True)
class DivergenceCase:
    """一条结论分歧的报文实例。"""

    message: int
    values: Mapping[str, Mapping[str, int]]      # layout 名 -> 字段环境
    conclusions: Mapping[str, bool]              # layout 名 -> 许可结论
    triggered: Mapping[str, Tuple[str, ...]]     # layout 名 -> 被触发的约束分支
    violated: Mapping[str, Tuple[str, ...]]      # layout 名 -> 被违反的约束分支


@dataclass
class ReviewReport:
    """差异审查报告,结果以区间和字段标识表示。"""

    layout_a: str
    layout_b: str
    examined: int                                  # 共同兼容范围内的报文数
    compatible: bool                               # 两版是否处处结论一致
    common_range_empty: bool                       # 共同兼容范围是否为空(空则一致是空虚的)
    divergences: Tuple[DivergenceCase, ...] = ()
    # layout 名 -> 字段名 -> 分歧取值区间
    divergent_fields: Mapping[str, Mapping[str, Tuple[Tuple[int, int], ...]]] = _dc_field(default_factory=dict)
    # layout 名 -> 分歧实例中被触发/被违反的约束分支标识
    triggered_branches: Mapping[str, Tuple[str, ...]] = _dc_field(default_factory=dict)
    violated_branches: Mapping[str, Tuple[str, ...]] = _dc_field(default_factory=dict)
    # layout 名 -> 字段名 -> 建议收紧后的允许区间
    tightening: Mapping[str, Mapping[str, Tuple[Tuple[int, int], ...]]] = _dc_field(default_factory=dict)

    def format(self) -> str:
        lines = [
            f"review: {self.layout_a} vs {self.layout_b}",
            f"common-range messages examined: {self.examined}",
        ]
        if self.common_range_empty:
            lines.append("WARNING: common compatibility range is EMPTY; "
                         "agreement is vacuous")
        lines.append(f"compatible: {'YES' if self.compatible else 'NO'}")
        if self.divergences:
            lines.append(f"divergent messages: {len(self.divergences)}")
            for lname, fmap in self.divergent_fields.items():
                for fname, ivs in fmap.items():
                    rng = ", ".join(f"[{lo},{hi}]" for lo, hi in ivs)
                    lines.append(f"  divergent values {lname}.{fname}: {rng}")
            for lname, labels in self.violated_branches.items():
                if labels:
                    lines.append(
                        f"  violated constraint branches in {lname}: "
                        + ", ".join(labels)
                    )
            for lname, labels in self.triggered_branches.items():
                if labels:
                    lines.append(
                        f"  triggered constraint branches in {lname}: "
                        + ", ".join(labels)
                    )
            lines.append("suggested tightening of compatibility declarations:")
            for lname, fmap in self.tightening.items():
                for fname, ivs in fmap.items():
                    if ivs:
                        rng = ", ".join(f"[{lo},{hi}]" for lo, hi in ivs)
                    else:
                        rng = "(no allowable value)"
                    lines.append(f"  {lname}.{fname} <- {rng}")
        return "\n".join(lines)


def _scatter(value: int, positions: List[int]) -> int:
    """把 value 的低位依次撒到 positions 指定的物理位上。"""
    msg = 0
    for i, pos in enumerate(positions):
        if (value >> i) & 1:
            msg |= 1 << pos
    return msg


def _candidate_messages(
    layout_a: Layout,
    layout_b: Layout,
    compat: CompatDecl,
    enum_limit: int,
) -> Iterator[int]:
    """枚举可能落在共同兼容范围内的全部物理报文。

    先按 A 版各字段的(掩码后)声明域展开,再枚举仅被 B 版覆盖的
    自由物理位;未声明域的 A 字段按其完整位宽展开。
    """
    covered_a: Set[int] = set()
    for f in layout_a.fields:
        covered_a.update(f.bit_positions())
    covered_b: Set[int] = set()
    for f in layout_b.fields:
        covered_b.update(f.bit_positions())
    free_positions = sorted(covered_b - covered_a)

    per_field: List[Tuple[Field, Tuple[int, ...]]] = []
    for f in layout_a.fields:
        if f.bit_length == 0:
            per_field.append((f, (0,)))
            continue
        eff = compat.effective_domain(layout_a.name, f)
        if eff is None:
            values = tuple(range(1 << f.bit_length))
        else:
            values = tuple(sorted(eff))
        per_field.append((f, values))

    total = 1 << len(free_positions)
    for _, values in per_field:
        total *= max(1, len(values))
    if total > enum_limit:
        raise ReviewLimitError(
            f"candidate space {total} exceeds enum limit {enum_limit}; "
            "narrow the compatibility declarations or raise enum_limit"
        )

    for combo in product(*[values for _, values in per_field]):
        base = 0
        for (f, _), v in zip(per_field, combo):
            base |= (v & f.mask) << f.bit_offset
        for free in range(1 << len(free_positions)):
            yield base | _scatter(free, free_positions)


def _within_domains(layout: Layout, env: Mapping[str, int], compat: CompatDecl) -> bool:
    for f in layout.fields:
        eff = compat.effective_domain(layout.name, f)
        if eff is not None and env[f.name] not in eff:
            return False
    return True


def _conclusion(layout: Layout, env: Mapping[str, int]):
    triggered: List[str] = []
    violated: List[str] = []
    for c in layout.constraints:
        if c.condition(env):
            triggered.append(c.label)
            if not c.requirement(env):
                violated.append(c.label)
    ok = not violated and bool(layout.decision(env))
    return ok, tuple(triggered), tuple(violated)


def review(
    layout_a: Layout,
    layout_b: Layout,
    compat: CompatDecl,
    enum_limit: int = DEFAULT_ENUM_LIMIT,
) -> ReviewReport:
    """比较两版布局在共同兼容范围内的许可结论是否处处一致。"""
    divergences: List[DivergenceCase] = []
    examined = 0
    for msg in _candidate_messages(layout_a, layout_b, compat, enum_limit):
        env_a = layout_a.decode(msg)
        env_b = layout_b.decode(msg)
        if not _within_domains(layout_a, env_a, compat):
            continue
        if not _within_domains(layout_b, env_b, compat):
            continue
        examined += 1
        ok_a, trig_a, viol_a = _conclusion(layout_a, env_a)
        ok_b, trig_b, viol_b = _conclusion(layout_b, env_b)
        if ok_a != ok_b:
            divergences.append(
                DivergenceCase(
                    message=msg,
                    values={layout_a.name: env_a, layout_b.name: env_b},
                    conclusions={layout_a.name: ok_a, layout_b.name: ok_b},
                    triggered={layout_a.name: trig_a, layout_b.name: trig_b},
                    violated={layout_a.name: viol_a, layout_b.name: viol_b},
                )
            )

    # 分歧字段取值 -> 区间(按 layout/字段投影)
    div_values: Dict[str, Dict[str, Set[int]]] = {
        layout_a.name: {}, layout_b.name: {}
    }
    triggered: Dict[str, Set[str]] = {layout_a.name: set(), layout_b.name: set()}
    violated: Dict[str, Set[str]] = {layout_a.name: set(), layout_b.name: set()}
    for case in divergences:
        for lname, env in case.values.items():
            for fname, v in env.items():
                div_values[lname].setdefault(fname, set()).add(v)
        for lname in triggered:
            triggered[lname].update(case.triggered[lname])
            violated[lname].update(case.violated[lname])

    divergent_fields = {
        lname: {f: tuple(intervals_of(vs)) for f, vs in fmap.items()}
        for lname, fmap in div_values.items()
    }

    # 应收紧的兼容声明:声明域(未声明则取完整位宽)剔除全部分歧取值。
    # 可靠性:任何分歧报文的每个字段取值都属于对应投影,剔除投影后
    # 的声明域乘积中不可能再出现分歧报文。
    tightening: Dict[str, Dict[str, Tuple[Tuple[int, int], ...]]] = {}
    for layout in (layout_a, layout_b):
        for f in layout.fields:
            dvals = div_values[layout.name].get(f.name)
            if not dvals:
                continue
            eff = compat.effective_domain(layout.name, f)
            if eff is None:
                base = set(range(1 << f.bit_length)) if f.bit_length else {0}
            else:
                base = set(eff)
            suggested = base - dvals
            tightening.setdefault(layout.name, {})[f.name] = tuple(
                intervals_of(suggested)
            )

    return ReviewReport(
        layout_a=layout_a.name,
        layout_b=layout_b.name,
        examined=examined,
        compatible=not divergences,
        common_range_empty=examined == 0,
        divergences=tuple(divergences),
        divergent_fields=divergent_fields,
        triggered_branches={k: tuple(sorted(v)) for k, v in triggered.items()},
        violated_branches={k: tuple(sorted(v)) for k, v in violated.items()},
        tightening=tightening,
    )
