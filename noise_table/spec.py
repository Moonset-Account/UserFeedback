"""输入规格：目标有理分布、最大取位深度、逐类误差上限。

所有概率与误差在库内部一律使用 :class:`fractions.Fraction` 精确表示，
避免浮点误差影响边界判定与最优成本复算。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Sequence, Union

NumberLike = Union[int, str, Fraction, float, tuple[int, int]]


def to_fraction(value: NumberLike, *, name: str = "value") -> Fraction:
    """把多种常见输入精确转换为 :class:`Fraction`。

    支持：``Fraction``、``int``、``bool``、``(分子, 分母)`` 二元组、
    字符串（``"1/7"``、``"0.001"``、``"1e-3"`` 均可），以及 ``float``。

    注意：传入 ``float`` 时得到的是该二进制浮点的精确有理值
    （例如 ``0.1 -> 3602879701896397/36028797018963968``）。
    需要十进语义时请传字符串或 ``(a, b)``。
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        return Fraction(int(value))
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, tuple):
        if len(value) != 2:
            raise ValueError(f"{name}: 元组必须是 (分子, 分母)，收到 {value!r}")
        num, den = value
        if not isinstance(num, int) or not isinstance(den, int):
            raise ValueError(f"{name}: (分子, 分母) 必须都是整数，收到 {value!r}")
        return Fraction(num, den)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name}: 空字符串不能解释为有理数")
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{name}: 无法把 {value!r} 解释为有理数") from exc
    if isinstance(value, float):
        return Fraction(value)
    raise TypeError(f"{name}: 不支持的类型 {type(value).__name__}: {value!r}")


class InfeasibleSpecError(RuntimeError):
    """给定深度与误差上限下不存在满足全部约束的决策树。"""

    def __init__(self, message: str, *, diagnostics: dict[str, Any] | None = None):
        super().__init__(message)
        self.diagnostics = diagnostics or {}


@dataclass(frozen=True)
class Spec:
    """一次构造任务的完整输入。

    Parameters
    ----------
    targets:
        目标分布 ``p_i``，每个分量为精确有理数，且必须恰好求和为 1。
    tolerances:
        每类结果的绝对误差上限 ``eps_i``，要求
        ``|P_i - p_i| <= eps_i``（闭区间，等号允许）。
    max_depth:
        每条根到叶路径允许消耗的最大公平随机位数 ``L``（>=0）。
    name:
        可选的任务名，仅用于报告与序列化。
    allow_retry:
        是否允许重试叶。为 ``False`` 时只接受无重试的完整树
        （等价于强制 ``N = 2**L``），用于复现“只能靠重试”的对照。
    """

    targets: tuple[Fraction, ...]
    tolerances: tuple[Fraction, ...]
    max_depth: int
    name: str = ""
    allow_retry: bool = True

    def __post_init__(self) -> None:
        targets = tuple(to_fraction(p, name=f"targets[{i}]") for i, p in enumerate(self.targets))
        tolerances = tuple(
            to_fraction(e, name=f"tolerances[{i}]") for i, e in enumerate(self.tolerances)
        )
        if not targets:
            raise ValueError("targets 至少需要一个类别")
        if len(tolerances) != len(targets):
            raise ValueError(
                f"tolerances 长度 {len(tolerances)} 与类别数 {len(targets)} 不一致"
            )
        if any(p < 0 or p > 1 for p in targets):
            raise ValueError(f"目标概率必须落在 [0, 1]，收到 {list(targets)}")
        total = sum(targets, Fraction(0))
        if total != 1:
            raise ValueError(
                f"目标有理分布必须恰好求和为 1（精确分数和 = {total}）；"
                "若只有各类计数，请使用 make_spec(counts=...) 自动归一化"
            )
        if any(e < 0 for e in tolerances):
            raise ValueError("误差上限不允许为负数")
        if not isinstance(self.max_depth, int) or isinstance(self.max_depth, bool):
            raise TypeError("max_depth 必须是整数")
        if self.max_depth < 0:
            raise ValueError("max_depth 不能为负")
        if not isinstance(self.allow_retry, bool):
            raise TypeError("allow_retry 必须是 bool")
        # frozen dataclass 需要 object.__setattr__ 写回规范化后的值
        object.__setattr__(self, "targets", targets)
        object.__setattr__(self, "tolerances", tolerances)

    @property
    def num_categories(self) -> int:
        return len(self.targets)

    @property
    def num_labels(self) -> int:
        """叶子标签数：类别数 + 一个重试标签。"""
        return self.num_categories + 1

    @property
    def retry_label(self) -> int:
        """抽象标签编号中重试所占的下标。"""
        return self.num_categories

    @property
    def grid_size(self) -> int:
        """深度 L 的叶子网格槽位数 ``2**L``。"""
        return 1 << self.max_depth

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "targets": [str(p) for p in self.targets],
            "tolerances": [str(e) for e in self.tolerances],
            "max_depth": self.max_depth,
            "allow_retry": self.allow_retry,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Spec":
        # 统一走 make_spec，使标量 tolerance 广播、字符串分数解析等规则一致
        if data.get("counts") is not None:
            return make_spec(
                counts=data["counts"],
                max_depth=int(data["max_depth"]),
                tolerances=data.get("tolerances"),
                name=data.get("name", ""),
                allow_retry=bool(data.get("allow_retry", True)),
            )
        return make_spec(
            targets=data["targets"],
            max_depth=int(data["max_depth"]),
            tolerances=data.get("tolerances"),
            name=data.get("name", ""),
            allow_retry=bool(data.get("allow_retry", True)),
        )


def make_spec(
    targets: Sequence[NumberLike] | None = None,
    max_depth: int = 4,
    tolerances: NumberLike | Sequence[NumberLike] | None = None,
    *,
    counts: Sequence[int] | None = None,
    name: str = "",
    allow_retry: bool = True,
) -> Spec:
    """构造 :class:`Spec` 的便捷工厂。

    - 传 ``targets=[...]``：每个分量按 :func:`to_fraction` 解析，必须求和为 1。
    - 传 ``counts=[c1, c2, ...]``：按计数归一化为 ``c_i / sum(c)``。
    - ``tolerances`` 传单个数值时广播到所有类别；传序列时逐类对应；
      为 ``None`` 时取全 0（即要求精确命中）。
    """
    if counts is not None:
        counts = tuple(int(c) for c in counts)
        if not counts or any(c < 0 for c in counts) or sum(counts) == 0:
            raise ValueError("counts 必须是非负整数序列且总和为正")
        total = sum(counts)
        target_fractions = [Fraction(c, total) for c in counts]
        k = len(counts)
    else:
        if targets is None:
            raise ValueError("必须提供 targets 或 counts 之一")
        target_fractions = [to_fraction(p, name=f"targets[{i}]") for i, p in enumerate(targets)]
        k = len(target_fractions)

    if tolerances is None:
        tol_fractions = [Fraction(0)] * k
    elif isinstance(tolerances, bool):
        raise TypeError("tolerances 不能是 bool")
    elif isinstance(tolerances, (Fraction, str, int, float)):
        # 单个标量误差上限，广播到所有类别；
        # 想用 (分子, 分母) 表示单个分数请传 Fraction(a, b) 或 "a/b"。
        tol_fractions = [to_fraction(tolerances, name="tolerances")] * k
    else:
        seq = list(tolerances)  # type: ignore[arg-type]
        if len(seq) != k:
            raise ValueError(f"tolerances 序列长度 {len(seq)} 与类别数 {k} 不一致")
        tol_fractions = [to_fraction(e, name=f"tolerances[{i}]") for i, e in enumerate(seq)]

    return Spec(
        targets=tuple(target_fractions),
        tolerances=tuple(tol_fractions),
        max_depth=max_depth,
        name=name,
        allow_retry=allow_retry,
    )
