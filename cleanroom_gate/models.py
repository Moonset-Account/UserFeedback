"""准入库的输入输出数据模型。

变量空间由两类未知量组成：

- **业务列**：净室中的虚构业务列，名字为普通字符串（如 ``"c1"``）；
- **掩码未知量**：由测量式的 ``(batch_id, mask_tag)`` 唯一确定，内部命名为
  ``"mask::<batch_id>::<mask_tag>"``。同一批次同一标签在所有发布里代表同一个未知量；
  重开批次（新的 ``batch_id``）即产生新的未知量。
"""

from __future__ import annotations

from dataclasses import dataclass, field

MASK_PREFIX = "mask::"


def mask_var(batch_id: str, mask_tag: str) -> str:
    """批次掩码的内部变量名。"""
    return f"{MASK_PREFIX}{batch_id}::{mask_tag}"


def is_mask_var(name: str) -> bool:
    return name.startswith(MASK_PREFIX)


@dataclass(frozen=True)
class LinEqn:
    """线性等式 ``sum(coeff[name] * name) = value (mod p)``。

    公开约束中 ``terms`` 只允许出现业务列名；测量式允许出现掩码变量。
    系数可以是任意整数，构造准入库时会统一归约到 F_p 并丢弃零系数。
    """

    terms: dict[str, int]
    value: int = 0


@dataclass(frozen=True)
class Measurement:
    """一条（已发布或拟追加的）线性测量式。

    - ``eqn``：测量式本体；
    - ``batch_id`` / ``mask_tag``：掩码在 ``eqn`` 中出现时的批次归属，仅用于变量命名
      与校验，实际掩码变量名必须与 ``eqn.terms`` 中的 ``mask::...`` 键一致；
    - ``receivers``：能看到该式的协作方标识列表；
    - ``cost``：隔离（撤回）该式的成本，默认 1；
    - ``release_tag``：``"seen"`` 表示协作方已见的历史发布，``"proposed"`` 表示本轮拟追加。
    """

    eqn: LinEqn
    receivers: tuple[str, ...]
    batch_id: str = ""
    mask_tag: str = ""
    cost: int = 1
    release_tag: str = "proposed"


@dataclass(frozen=True)
class ProtectedCombo:
    """一组明确受保护的列组合。

    两种构造方式等价：

    - 给出 ``columns``：保护这些列的联合取值（有序元组）；
    - 给出 ``forms``：保护若干线性式的联合取值，每个形式为 ``{列名: 系数}``。
    """

    name: str
    columns: tuple[str, ...] = ()
    forms: tuple[dict[str, int], ...] = ()

    @staticmethod
    def of_columns(name: str, columns: list[str] | tuple[str, ...]) -> "ProtectedCombo":
        return ProtectedCombo(name=name, columns=tuple(columns))

    @staticmethod
    def of_forms(name: str, forms: list[dict[str, int]]) -> "ProtectedCombo":
        return ProtectedCombo(name=name, forms=tuple(dict(f) for f in forms))


@dataclass(frozen=True)
class MergeGroup:
    """一组允许合并记录的接收方。

    ``min_usable`` 给出隔离后每个协作方要求保留的最低可用测量数
    （该协作方能看到的 seen + 未撤回 proposed 测量总数）。
    """

    name: str
    members: tuple[str, ...]
    min_usable: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class GateInput:
    """准入库的完整输入。"""

    prime: int
    columns: tuple[str, ...]
    public_constraints: tuple[LinEqn, ...]
    measurements: tuple[Measurement, ...]
    protected_combos: tuple[ProtectedCombo, ...]
    merge_groups: tuple[MergeGroup, ...]
