"""装订复核问题的领域模型。

领域规则（题面形式化）
----------------------

1. 一叠纸先被打齐，然后按工序统一打孔。每道工序给出：
   - 独有孔标 ``mark``；
   - 当时连续页段的规模 ``stack_size``（或显式页集合 ``pages``，二选一）；
   - 允许的新页插入端 ``side``（仅左、仅右、两端均可）。
2. 后来加入的纸只能出现在当时叠放范围的一端：
   - 工序 ``t`` 之后到工序 ``t+1`` 之前加入的新页构成一个“批次”，
     整体放在当前叠放段的左端或右端；因此各工序对应的页段在最终页序
     中是逐层向外扩张的嵌套连续区间。
3. 观测规则（逐页逐孔标）：
   - :data:`MarkStatus.PRESENT`：页面完整且可见该孔标 → 打孔时该页必须在段内；
   - :data:`MarkStatus.ABSENT`：页面完整且未见该孔标 → 打孔时该页必须在段外；
   - :data:`MarkStatus.UNKNOWN`：破损遮挡，该孔标不作约束。
4. 从未进入任何打孔页段的页（“未叠放页”）在最终页序中只能位于整叠的最外端
   （左端前缀与/或右端后缀），因为任何插入都只能发生在叠放段的端头上。
5. 已知页序先后 ``precedence`` 给出必须满足的 (a, b)：最终页序中 a 在 b 之前。

同批关系（题面“同批打过孔”的两种可核查口径，均在结果中给出）
---------------------------------------------------------------

- ``same_entry_batch``：两页在同一次插入中进入叠放段（同一入批工序）。
  它们在该工序及其后每一道工序中都同时位于打孔页段内。
- ``co_punched``：两页至少在某一道工序中同时位于打孔页段内
  （先进入的页等待后进入的页，后续工序一起被打孔）。

“必然同批”页对 = 在**全部**可行解释中都满足对应关系的页对。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, FrozenSet, Mapping, Optional, Tuple


class MarkStatus(str, Enum):
    """单页单孔标的观测状态。"""

    PRESENT = "present"
    ABSENT = "absent"
    UNKNOWN = "unknown"

    @classmethod
    def normalize(cls, value: "MarkStatus | str") -> "MarkStatus":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise ValueError(f"非法孔标状态: {value!r}")
        try:
            return cls(value.lower())
        except ValueError as exc:
            raise ValueError(f"非法孔标状态: {value!r}") from exc


class InsertSide(str, Enum):
    """工序间允许的插入端。"""

    LEFT = "left"
    RIGHT = "right"
    EITHER = "either"

    @property
    def allows_left(self) -> bool:
        return self is InsertSide.LEFT or self is InsertSide.EITHER

    @property
    def allows_right(self) -> bool:
        return self is InsertSide.RIGHT or self is InsertSide.EITHER

    @classmethod
    def normalize(cls, value: "InsertSide | str") -> "InsertSide":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise ValueError(f"非法插入端: {value!r}")
        try:
            return cls(value.lower())
        except ValueError as exc:
            raise ValueError(f"非法插入端: {value!r}") from exc


@dataclass(frozen=True)
class Operation:
    """一道打孔工序。

    ``stack_size`` 与 ``pages`` 恰好给出一个：
    - 给 ``stack_size``：工序 ``t`` 时叠放段含多少页（页身份由求解决定）；
    - 给 ``pages``：工序 ``t`` 时叠放段的显式页集合（嵌套与端规则仍须成立）。
    """

    mark: str
    side: InsertSide
    stack_size: Optional[int] = None
    pages: Optional[FrozenSet[str]] = None

    def __post_init__(self) -> None:
        if not isinstance(self.mark, str) or not self.mark:
            raise ValueError("工序孔标必须是非空字符串")
        if (self.stack_size is None) == (self.pages is None):
            raise ValueError(
                f"工序 {self.mark!r} 必须且只能给出 stack_size 或 pages 之一"
            )
        if self.stack_size is not None and self.stack_size < 1:
            raise ValueError(f"工序 {self.mark!r} 的 stack_size 必须 >= 1")
        if self.pages is not None and not self.pages:
            raise ValueError(f"工序 {self.mark!r} 的 pages 不能为空")

    @property
    def explicit(self) -> bool:
        return self.pages is not None


@dataclass(frozen=True)
class Case:
    """一个装订复核实例。"""

    pages: Tuple[str, ...]
    operations: Tuple[Operation, ...]
    observations: Mapping[str, Mapping[str, MarkStatus]]
    precedence: Tuple[Tuple[str, str], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if len(self.pages) < 1:
            raise ValueError("至少需要一页")
        if len(set(self.pages)) != len(self.pages):
            raise ValueError("页 ID 必须唯一")
        if len(self.operations) < 1:
            raise ValueError("至少需要一道工序")
        marks = [op.mark for op in self.operations]
        if len(set(marks)) != len(marks):
            raise ValueError("每道工序的孔标必须独有")
        explicit_flags = [op.pages is not None for op in self.operations]
        if any(explicit_flags) and not all(explicit_flags):
            raise ValueError(
                "所有工序必须统一使用 stack_size 或统一使用 pages"
            )

        page_set = set(self.pages)
        normalized: Dict[str, Dict[str, MarkStatus]] = {}
        for pid, obs_map in self.observations.items():
            if pid not in page_set:
                raise ValueError(f"观测引用了未知页: {pid!r}")
            normalized[pid] = {}
            for mark, status in obs_map.items():
                if mark not in marks:
                    raise ValueError(f"观测引用了未知孔标: {mark!r}")
                normalized[pid][mark] = MarkStatus.normalize(status)
        for a, b in self.precedence:
            if a not in page_set or b not in page_set:
                raise ValueError(f"页序约束引用了未知页: {(a, b)!r}")
            if a == b:
                raise ValueError(f"页序约束不能自指: {a!r}")
        for op in self.operations:
            if op.pages is not None and not op.pages <= page_set:
                raise ValueError(f"工序 {op.mark!r} 的 pages 含未知页")

    @property
    def page_set(self) -> FrozenSet[str]:
        return frozenset(self.pages)

    @property
    def marks(self) -> Tuple[str, ...]:
        return tuple(op.mark for op in self.operations)

    def status_of(self, page: str, mark: str) -> MarkStatus:
        return MarkStatus.normalize(
            self.observations.get(page, {}).get(mark, MarkStatus.UNKNOWN)
        )


@dataclass(frozen=True)
class StepReplay:
    """单道工序的重放记录。"""

    step: int
    mark: str
    side_used: Optional[InsertSide]
    segment: Tuple[str, ...]
    inserted_batch: Tuple[str, ...]
    cumulative_left: Tuple[str, ...]
    cumulative_right: Tuple[str, ...]


@dataclass(frozen=True)
class Replay:
    """带最终页序的完整工序重放。"""

    final_order: Tuple[str, ...]
    entry_step: Mapping[str, Optional[int]]
    steps: Tuple[StepReplay, ...]

    def render_text(self) -> str:
        lines = ["最终页序: " + " | ".join(self.final_order)]
        for st in self.steps:
            side = "初始" if st.side_used is None else st.side_used.value
            lines.append(
                f"  工序{st.step} 孔标={st.mark} 端={side} "
                f"新批=[{', '.join(st.inserted_batch) or '—'}] "
                f"段=[{', '.join(st.segment)}]"
            )
        never = sorted(
            p for p, e in self.entry_step.items() if e is None
        )
        lines.append("未叠放页: " + (", ".join(never) if never else "—"))
        return "\n".join(lines)


@dataclass(frozen=True)
class Interpretation:
    """一个可行解释。"""

    final_order: Tuple[str, ...]
    entry_step: Mapping[str, Optional[int]]
    entry_side: Mapping[str, Optional[InsertSide]]
    segments: Tuple[FrozenSet[str], ...]
    replay: Replay


@dataclass(frozen=True)
class SolveResult:
    """求解结果。

    - ``feasible``：是否存在可行解释；
    - ``interpretations``：找到的可行解释（受枚举上限约束）；
    - ``necessary_same_entry_batch`` / ``necessary_co_punched``：
      在已枚举的全部可行解释中必然成立的页对（未穷尽时仅在所枚举集合内必然）；
    - ``ambiguous_pairs``：在部分（而非全部）解释中同批的页对；
    - ``pair_replays``：歧义页对的两份对照重放（同批 vs 不同批）；
    - ``entry_exhaustive``：入批分配是否枚举穷尽；
    - ``order_exhaustive``：页序解释是否枚举穷尽。
    """

    feasible: bool
    interpretations: Tuple[Interpretation, ...]
    necessary_same_entry_batch: FrozenSet[Tuple[str, str]]
    necessary_co_punched: FrozenSet[Tuple[str, str]]
    ambiguous_pairs: FrozenSet[Tuple[str, str]]
    pair_replays: Mapping[Tuple[str, str], Tuple[Replay, Replay]]
    entry_exhaustive: bool
    order_exhaustive: bool

    @property
    def exhaustive(self) -> bool:
        return self.entry_exhaustive and self.order_exhaustive
