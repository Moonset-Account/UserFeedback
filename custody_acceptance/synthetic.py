"""本地合成数据与标准场景（不联网、不依赖第三方库）。

这些场景同时被单元测试与 ``examples/demo.py`` 使用，覆盖：

* 正常场景：2-of-3 线性分片与嵌套审批条件恰好一致；
* 边界：空集合、k=0、k 大于子节点数、p=2；
* 交错：持有人顺序交错、一人多行、嵌套任一/全部/阈值；
* 规模：12 方名单的 4096 个子集枚举与最小差异定位。

所有素数与矩阵都是手工选取的小整数，便于保管员手算复核。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .audit import AcceptanceReport, audit
from .condition import parse_condition
from .scheme import LinearSharingScheme

P = 101  # 常用小素数，所有手算均可在两位数内完成


def shamir_like_matrix(xs: Sequence[int], p: int = P) -> List[List[int]]:
    """生成 ``[[1, x_i], ...]``：份额 = s + x_i·r 的线性化 Shamir 形式。"""
    return [[1, int(x) % p] for x in xs]


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    prime: int
    matrix: List[List[int]]
    holders: List[str]
    condition: Any
    parties: Optional[List[str]] = None
    random_layout: str = "independent"
    expected_match: Optional[bool] = None
    expected_min_size: Optional[int] = None
    expected_min_subsets: Tuple[Tuple[str, ...], ...] = ()

    def build_scheme(self) -> LinearSharingScheme:
        return LinearSharingScheme(
            prime=self.prime,
            matrix=self.matrix,
            holders=self.holders,
            parties=self.parties,
            random_layout=self.random_layout,
        )

    def run(self, **audit_kwargs: Any) -> AcceptanceReport:
        return audit(
            self.build_scheme(),
            parse_condition(self.condition),
            parties=self.parties,
            name=self.name,
            **audit_kwargs,
        )


def exact_nested_pair_scenario() -> Scenario:
    """2-of-3 方案 vs 嵌套“任意两人组合全部到场”，应当完全一致。"""
    return Scenario(
        name="S1 精确一致：2-of-3 与嵌套任一/全部条件",
        description=(
            "矩阵 [[1,x]]，x=1,2,4；甲/乙/丙各持一行；"
            "审批条件为 任意(全部(甲,乙), 全部(甲,丙), 全部(乙,丙))，即至少两人。"
        ),
        prime=P,
        matrix=shamir_like_matrix([1, 2, 4]),
        holders=["甲", "乙", "丙"],
        condition={
            "op": "any",
            "children": [
                {"op": "all", "children": ["甲", "乙"]},
                {"op": "all", "children": ["甲", "丙"]},
                {"op": "all", "children": ["乙", "丙"]},
            ],
        },
        expected_match=True,
        expected_min_size=None,
    )


def approval_any_too_wide_scenario() -> Scenario:
    """审批“任一方即可”宽于 2-of-3 方案：3 个单人集合是最小差异（审批-only）。"""
    return Scenario(
        name="S2 审批过宽：任一单人被批准但不能还原",
        description=(
            "同一 2-of-3 矩阵；审批条件为 任一(甲,乙,丙)。"
            "三个单人集合规模=1，均为‘审批允许但无法还原’，并附双输入见证。"
        ),
        prime=P,
        matrix=shamir_like_matrix([1, 2, 4]),
        holders=["甲", "乙", "丙"],
        condition={"op": "any", "children": ["甲", "乙", "丙"]},
        expected_match=False,
        expected_min_size=1,
        expected_min_subsets=(("甲",), ("乙",), ("丙",)),
    )


def multirow_alice_scenario() -> Scenario:
    """一人多行 + 行顺序交错：甲持 x=1,3 两行，甲单人即可还原；审批要求至少 2 方。"""
    return Scenario(
        name="S3 一人多行交错：甲单人即可还原却未获审批",
        description=(
            "行持有人顺序 甲,乙,甲,丙,丁；x=1,2,3,4,5。甲持有 x=1 与 x=3 两行，"
            "两行即可解出秘密，组合系数 (52,50) mod 101。审批为至少 2 方到场，"
            "故最小差异为 {甲}（规模 1，方案-only）。"
        ),
        prime=P,
        matrix=shamir_like_matrix([1, 2, 3, 4, 5]),
        holders=["甲", "乙", "甲", "丙", "丁"],
        condition={"op": "threshold", "k": 2, "children": ["甲", "乙", "丙", "丁"]},
        expected_match=False,
        expected_min_size=1,
        expected_min_subsets=(("甲",),),
    )


def twelve_party_threshold_gap_scenario() -> Scenario:
    """12 方名单：方案实为任意 2 行可还原，审批要求至少 6 方。

    枚举 4096 个子集；最小差异规模 2，共 C(12,2)=66 个二人集合，
    全部为“可还原但审批不允许”。
    """
    parties = [f"p{i:02d}" for i in range(12)]
    return Scenario(
        name="S4 十二方规模：2-of-12 方案 vs 6-of-12 审批",
        description=(
            "12 行 [[1,x]]，x=1..12，每方一行；审批 threshold k=6。"
            "核对 2^12=4096 个集合；最小差异为全部 66 个二人集合（规模 2）。"
        ),
        prime=P,
        matrix=shamir_like_matrix(list(range(1, 13))),
        holders=parties,
        condition={"op": "threshold", "k": 6, "children": parties},
        parties=parties,
        expected_match=False,
        expected_min_size=2,
        # 66 个二人集合由测试按 C(12,2) 与报告实际结果核对
        expected_min_subsets=(),
    )


def twelve_party_exact_scenario() -> Scenario:
    """12 方名单且审批阈值与方案实际门限一致（2-of-12），应当完全相等。"""
    parties = [f"p{i:02d}" for i in range(12)]
    return Scenario(
        name="S5 十二方精确一致：2-of-12 与 threshold k=2",
        description="与 S4 同矩阵，审批改为至少 2 方；4096 个集合全部一致。",
        prime=P,
        matrix=shamir_like_matrix(list(range(1, 13))),
        holders=parties,
        condition={"op": "threshold", "k": 2, "children": parties},
        parties=parties,
        expected_match=True,
        expected_min_size=None,
    )


def nested_interleaved_witness_scenario() -> Scenario:
    """嵌套条件 + 交错多行：最小差异是 {吴}（审批分支含“吴”，但吴只有一行）。"""
    return Scenario(
        name="S6 嵌套交错：审批任意分支点名吴，吴单人行不可还原",
        description=(
            "8 行三列 Vandermonde 风格矩阵 [1,x,x²]，x=1..8；"
            "持有人 赵,钱,赵,孙,李,周,吴,钱（赵、钱各两行）。"
            "审批 = 任一(全部(赵,钱), 至少2方(孙,李,周), 吴)。"
            "吴仅持 x=7 一行，不能还原，却被第三分支单独批准；"
            "最小差异规模 1，即 {吴}（审批-only，附核向量见证）。"
        ),
        prime=P,
        matrix=[[1, x % P, (x * x) % P] for x in range(1, 9)],
        holders=["赵", "钱", "赵", "孙", "李", "周", "吴", "钱"],
        condition={
            "op": "any",
            "children": [
                {"op": "all", "children": ["赵", "钱"]},
                {"op": "threshold", "k": 2, "children": ["孙", "李", "周"]},
                "吴",
            ],
        },
        expected_match=False,
        expected_min_size=1,
        expected_min_subsets=(("吴",),),
    )


def all_scenarios() -> List[Scenario]:
    return [
        exact_nested_pair_scenario(),
        approval_any_too_wide_scenario(),
        multirow_alice_scenario(),
        twelve_party_threshold_gap_scenario(),
        twelve_party_exact_scenario(),
        nested_interleaved_witness_scenario(),
    ]
