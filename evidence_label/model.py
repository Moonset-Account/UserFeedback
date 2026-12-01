"""复核模型：配置对象、校验同余式与合成游程生成器。

游程约定
--------
一条标签的理想结构为::

    START [SEP DATA] ... [SEP DATA] SEP STOP

其中：

* 每个码字（含起止标）是奇数长度的条/空宽度元组，第一个元素永远是黑条；
* 码字之间的 ``SEP`` 是一个白色分隔空，宽度为 ``separator_width``；
* 所有理想宽度（模块数）乘以同一个缩放比例 ``s`` 得到物理宽度；
* 分隔符可能在弯折处丢失：丢失的白空消失，它两侧同色（黑）的游程合并成一段。
  连续丢失 k 个分隔符会让 k+1 个黑色理想游程连同中间的白空一起合成一段。

``build_runs`` 按此规则合成观测游程，供本地验证使用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence, Tuple


@dataclass(frozen=True)
class ModularChecksum:
    """校验同余式：``sum(w_i * v_i) % modulus == residue``。

    对数据码字（不含起止标）按编号顺序取值 ``v_i``（由
    ``value_map`` 给出，缺省取码字本身——通常码字就是字符），乘以对应权重
    后求和。权重按 ``weights`` 循环使用。
    """

    modulus: int
    residue: int
    weights: Sequence[int]
    value_map: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.modulus <= 0:
            raise ValueError("modulus 必须为正整数")
        if not (0 <= self.residue < self.modulus):
            raise ValueError("residue 必须落在 [0, modulus) 内")
        if not self.weights:
            raise ValueError("weights 不能为空")
        if any(w < 0 for w in self.weights):
            raise ValueError("weights 不能含负数")

    def value_of(self, char: str) -> int:
        if char in self.value_map:
            return self.value_map[char]
        if len(char) == 1 and char.isdigit():
            return int(char)
        raise KeyError(f"码字 {char!r} 没有可用的数值映射")

    def accepts(self, message: Sequence[str]) -> bool:
        total = 0
        for i, char in enumerate(message):
            total += self.weights[i % len(self.weights)] * self.value_of(char)
        return total % self.modulus == self.residue


@dataclass(frozen=True)
class LabelSpec:
    """一次复核所需的全部静态参数。

    Attributes:
        codewords: 码字 -> 条空宽度（模块数）元组；元组为奇数长度、首元素是黑条。
        start_mark: 起始标码字（必须在 ``codewords`` 中）。
        stop_mark: 终止标码字（必须在 ``codewords`` 中）。
        tolerance: 宽度允许的相对误差，物理宽度必须落在
            ``s*w*(1±tolerance)`` 内（tolerance >= 0，一般 < 1）。
        max_lost_separators: 最多允许丢失的分隔数（缺口数上界）。
        separator_width: 分隔白空的模块宽度。
        checksum: 校验同余式；为 ``None`` 时不做校验。
    """

    codewords: Mapping[str, Tuple[int, ...]]
    start_mark: str
    stop_mark: str
    tolerance: float = 0.05
    max_lost_separators: int = 0
    separator_width: int = 1
    checksum: Optional[ModularChecksum] = None

    def __post_init__(self) -> None:
        if not isinstance(self.codewords, Mapping) or not self.codewords:
            raise ValueError("codewords 必须是非空映射")
        for name, pattern in self.codewords.items():
            if (
                not isinstance(pattern, tuple)
                or len(pattern) == 0
                or len(pattern) % 2 == 0
                or any(w <= 0 for w in pattern)
            ):
                raise ValueError(
                    f"码字 {name!r} 的图案必须是非空、奇数长度、宽度均为正的元组"
                )
        if self.start_mark not in self.codewords:
            raise ValueError("起始标不在 codewords 中")
        if self.stop_mark not in self.codewords:
            raise ValueError("终止标不在 codewords 中")
        if self.tolerance < 0:
            raise ValueError("tolerance 不能为负")
        if self.max_lost_separators < 0:
            raise ValueError("max_lost_separators 不能为负")
        if self.separator_width <= 0:
            raise ValueError("separator_width 必须为正")

    @property
    def data_chars(self) -> Tuple[str, ...]:
        """除起止标之外的全部数据码字。"""
        return tuple(
            c for c in self.codewords if c not in (self.start_mark, self.stop_mark)
        )


@dataclass(frozen=True)
class EvidenceMatch:
    """一条合法复核结果。

    Attributes:
        evidence_id: 证物编号（数据码字按正向顺序拼成的字符串）。
        direction: 扫描方向，``"forward"`` 或 ``"reverse"``。
        gaps: 缺口位置元组，元素为丢失分隔符在正向编号中的 0 基下标
            （分隔符 i 位于第 i 个与第 i+1 个 token 之间，token 顺序含起始标）。
        scale: 整串统一使用的合法缩放比例代表值。
        scale_low / scale_high: 该解允许的缩放比例闭区间（由全部宽度约束交出）。
        lost_separators: 丢失分隔符个数，等于 ``len(gaps)``。
    """

    evidence_id: str
    direction: str
    gaps: Tuple[int, ...]
    scale: float
    scale_low: float
    scale_high: float
    lost_separators: int


def build_runs(
    spec: LabelSpec,
    message: Sequence[str],
    *,
    lost: Sequence[int] = (),
    scale: float = 1.0,
    noise: float = 0.0,
) -> Tuple[float, ...]:
    """按理想结构合成观测游程（本地验证用，不参与复核判定）。

    Args:
        spec: 标签参数。
        message: 数据码字序列（不含起止标）。
        lost: 丢失分隔符的 0 基下标序列（下标范围为 0..len(message)，
            即 START 之后的每一个分隔符，含 STOP 前的最后一个）。
        scale: 统一缩放比例。
        noise: 每个输出游程附加的相对扰动幅度；最终宽度乘上
            ``1 + noise``（可正可负），用于误差边界验证。
    """

    n_sep = len(message) + 1
    lost_set = set(lost)
    if lost_set - set(range(n_sep)):
        raise ValueError("丢失分隔符下标越界")
    if len(lost_set) != len(list(lost)):
        raise ValueError("丢失分隔符下标重复")

    tokens = (spec.start_mark, *message, spec.stop_mark)
    # 构造带颜色的理想元素流：(模块宽度, is_black)
    elements: list[Tuple[int, bool]] = []
    sep_index = 0
    for ti, token in enumerate(tokens):
        if ti > 0:
            if sep_index not in lost_set:
                elements.append((spec.separator_width, False))
            sep_index += 1
        for j, width in enumerate(spec.codewords[token]):
            elements.append((width, j % 2 == 0))
    # 丢失的分隔符已从流中删除；现在合并相邻同色游程。
    merged: list[Tuple[float, bool]] = []
    for width, is_black in elements:
        if merged and merged[-1][1] == is_black:
            prev_w, color = merged[-1]
            merged[-1] = (prev_w + width, color)
        else:
            merged.append((float(width), is_black))

    if not merged or not merged[0][1]:
        raise ValueError("合成结果必须以黑条开头")
    factor = 1.0 + noise
    return tuple(w * scale * factor for w, _ in merged)
