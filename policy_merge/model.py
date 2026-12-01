"""合并问题的输入/输出数据模型与校验。

引用约定（Ref）用三元侧别区分标签来源：

* ``("L", name)``：左侧偏序中的原有标签；
* ``("R", name)``：右侧偏序中的原有标签；
* ``("M", name)``：题目允许引入的中间等级。

旧体系的“双文件合并标签”通过 ``recognize`` 中的可互认标签对表达；
``distinguish`` 给出明确禁止互认（必须保持区分）的标签对。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

from .poset import Poset

# Ref 的侧别字面量。
SIDE_L = "L"
SIDE_R = "R"
SIDE_M = "M"
Ref = Tuple[str, str]


def L(name: str) -> Ref:
    """构造左侧标签引用。"""
    return (SIDE_L, name)


def R(name: str) -> Ref:
    """构造右侧标签引用。"""
    return (SIDE_R, name)


def M(name: str) -> Ref:
    """构造可引入中间等级引用。"""
    return (SIDE_M, name)


@dataclass(frozen=True)
class PosetSpec:
    """单侧档案单位的保密级别偏序。"""

    name: str
    labels: Tuple[str, ...]
    order: Tuple[Tuple[str, str], ...]

    def build(self) -> Poset:
        return Poset(self.labels, self.order)


@dataclass(frozen=True)
class MergeSpec:
    """一次策略合并的完整输入。

    Attributes
    ----------
    left, right:
        两侧有限偏序（可流向关系 ``a <= b`` 表示信息可由 a 流向 b）。
    recognize:
        可互认标签对；只允许跨侧引用。求解器可在这些对中挑选若干进行等同，
        且等同关系必须取等价闭包。
    distinguish:
        明确禁止互认的区分对；两端在共同体系中必须落在不同等级。
    intermediates:
        允许引入的少量中间等级名称（取自侧别 ``M``）。
    allowed_relations:
        允许新增的关系（Ref 有序对 ``(a, b)``，表示可令 ``a <= b``）。
        只能引用左右原有标签或给定中间等级；共同体系闭包里任何不属于
        两侧原始流向的可达有序对，都必须能由这些允许关系（及其传递组合）
        产生。
    max_levels:
        合并后体系的最大级数（元素数），题目上限为 8。
    """

    left: PosetSpec
    right: PosetSpec
    recognize: Tuple[Tuple[Ref, Ref], ...] = ()
    distinguish: Tuple[Tuple[Ref, Ref], ...] = ()
    intermediates: Tuple[str, ...] = ()
    allowed_relations: Tuple[Tuple[Ref, Ref], ...] = ()
    max_levels: int = 8

    def validate(self) -> None:
        if not isinstance(self.left, PosetSpec) or not isinstance(
            self.right, PosetSpec
        ):
            raise TypeError("left/right 必须是 PosetSpec")
        if self.max_levels < 1:
            raise ValueError("max_levels 必须 >= 1")
        if len(set(self.intermediates)) != len(self.intermediates):
            raise ValueError("中间等级名称重复")

        left_names = set(self.left.labels)
        right_names = set(self.right.labels)

        def check_ref(ref: Ref, what: str) -> None:
            side, name = ref
            if side == SIDE_L and name not in left_names:
                raise ValueError(f"{what} 引用了左侧未知标签: {ref}")
            if side == SIDE_R and name not in right_names:
                raise ValueError(f"{what} 引用了右侧未知标签: {ref}")
            if side == SIDE_M and name not in set(self.intermediates):
                raise ValueError(
                    f"{what} 引用了未在 intermediates 中声明的中间等级: {ref}"
                )

        def cross_side(a: Ref, b: Ref) -> bool:
            return {a[0], b[0]} == {SIDE_L, SIDE_R}

        for a, b in self.recognize:
            check_ref(a, "recognize")
            check_ref(b, "recognize")
            if not cross_side(a, b):
                raise ValueError(
                    f"可互认标签对必须是跨侧 (L, R) 引用: {(a, b)}"
                )
        for a, b in self.distinguish:
            check_ref(a, "distinguish")
            check_ref(b, "distinguish")
            if not cross_side(a, b):
                raise ValueError(
                    f"区分对必须是跨侧 (L, R) 引用: {(a, b)}"
                )
        # 同一对标签不得同时要求互认与禁止互认。
        rec_norm = {
            tuple(sorted((a, b))) for a, b in self.recognize
        }
        dis_norm = {
            tuple(sorted((a, b))) for a, b in self.distinguish
        }
        clash = rec_norm & dis_norm
        if clash:
            raise ValueError(f"标签对同时出现在 recognize 与 distinguish: {clash}")
        for a, b in self.allowed_relations:
            check_ref(a, "allowed_relations")
            check_ref(b, "allowed_relations")
            if a == b:
                raise ValueError("allowed_relations 不接受自反对")
        if len(rec_norm) != len(self.recognize):
            raise ValueError("recognize 中存在重复标签对")
        if len(dis_norm) != len(self.distinguish):
            raise ValueError("distinguish 中存在重复标签对")


@dataclass(frozen=True)
class MergeTableRow:
    """合并表中的一行，可对任意元素逐对复算。"""

    a: str
    b: str
    relation: str  # "a<b" | "b<a" | "a=b" | "incomparable"
    lub: str
    glb: str


@dataclass(frozen=True)
class ConflictCore:
    """无解时给出的极小冲突组（逐条移除即可核验）。

    Attributes
    ----------
    constraint_ids:
        极小不可满足核：全部启用时无解；移除其中任意一条后即有解。
    description:
        每条约束的人类可读描述，按 id 稳定排列。
    removal_witnesses:
        对核中每条约束 c，记录“移除 c 后可满足”的复算证据，
        含禁用的约束 id、产生的费用与新增闭包有序对。
    full_set_ids:
        输入展开后的全部约束 id（移除核验的全集）。
    """

    constraint_ids: Tuple[str, ...]
    descriptions: Tuple[Tuple[str, str], ...]
    removal_witnesses: Tuple[dict, ...]
    full_set_ids: Tuple[str, ...]


@dataclass(frozen=True)
class MergeResult:
    """求解结果。

    feasible 为 ``True`` 时填充共同体系字段；为 ``False`` 时填充
    :attr:`conflict`。
    """

    feasible: bool
    spec: MergeSpec
    # ---- 有解时的产物 ----
    elements: Tuple[str, ...] = ()
    element_refs: Tuple[Tuple[Ref, ...], ...] = ()
    closure_pairs: Tuple[Tuple[str, str], ...] = ()
    new_closure_pairs: Tuple[Tuple[str, str], ...] = ()
    table: Tuple[MergeTableRow, ...] = ()
    mapping: Tuple[Tuple[Ref, str], ...] = ()
    new_level_count: int = 0
    new_relation_count: int = 0
    total_closure_pairs: int = 0
    cost: Tuple[int, int] = (0, 0)
    # ---- 无解时的产物 ----
    conflict: ConflictCore | None = None
    limit_reached: bool = False


class SearchLimitError(RuntimeError):
    """搜索节点预算耗尽（只意味着该次调用未能证毕，不代表无解）。"""


# 循环导入规避：solve 的实现在 solver 模块。
def solve(spec: MergeSpec, *, node_budget: int = 2_000_000) -> MergeResult:
    """求解合并问题，见 :mod:`policy_merge.solver`。"""
    from .solver import solve as _solve

    return _solve(spec, node_budget=node_budget)
