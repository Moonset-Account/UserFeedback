"""数据模型：刻度、候选原稿、复印机、候选复印路径、页面观测。

所有坐标与倍率都用 :class:`fractions.Fraction` 表示，避免浮点误差。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Iterable, Sequence

from .rounding import coerce_fraction

__all__ = [
    "Tick",
    "CandidateOriginal",
    "Machine",
    "MachineSequence",
    "Booklet",
    "Offset",
    "CandidatePath",
    "Page",
]


def _as_int(value: object, name: str) -> int:
    if isinstance(value, bool):
        raise TypeError(f"{name} 不接受 bool: {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, Fraction) and value.denominator == 1:
        return value.numerator
    raise ValueError(f"{name} 必须是整数: {value!r}")


@dataclass(frozen=True)
class Tick:
    """一个刻度：页内坐标 (x, y) 与可选的刻度编号。

    ``label=None`` 表示编号不可辨认。坐标可以是任意有理数，但经复印变换后
    的落点一定是整数点。
    """

    x: Fraction
    y: Fraction
    label: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", coerce_fraction(self.x, "tick.x"))
        object.__setattr__(self, "y", coerce_fraction(self.y, "tick.y"))
        if self.label is not None:
            object.__setattr__(self, "label", _as_int(self.label, "tick.label"))

    def __repr__(self) -> str:  # pragma: no cover - 调试输出
        return f"Tick({self.x}, {self.y}, label={self.label})"


def _coerce_ticks(ticks: Iterable[Tick], name: str) -> tuple[Tick, ...]:
    result = tuple(ticks)
    for tick in result:
        if not isinstance(tick, Tick):
            raise TypeError(f"{name} 只能包含 Tick，收到 {type(tick).__name__}")
    return result


def _validate_unique_labels(ticks: Sequence[Tick], name: str) -> None:
    seen: set[int] = set()
    for tick in ticks:
        if tick.label is None:
            continue
        if tick.label in seen:
            raise ValueError(f"{name} 中刻度编号 {tick.label} 重复出现")
        seen.add(tick.label)


@dataclass(frozen=True)
class CandidateOriginal:
    """候选原稿：一份可能原稿上标尺刻度的精确位置。

    原稿刻度通常都带编号；编号是刻度的身份，匹配时以它为准。
    """

    original_id: str
    ticks: tuple[Tick, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.original_id, str) or not self.original_id:
            raise ValueError("original_id 必须是非空字符串")
        object.__setattr__(self, "ticks", _coerce_ticks(self.ticks, "original.ticks"))
        if not self.ticks:
            raise ValueError(f"候选原稿 {self.original_id} 至少需要一个刻度")
        _validate_unique_labels(self.ticks, f"候选原稿 {self.original_id}")


@dataclass(frozen=True)
class Machine:
    """一代复印机：对横、纵分别按有理倍率缩放。"""

    name: str
    scale_x: Fraction
    scale_y: Fraction

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("machine.name 必须是非空字符串")
        object.__setattr__(self, "scale_x", coerce_fraction(self.scale_x, "scale_x"))
        object.__setattr__(self, "scale_y", coerce_fraction(self.scale_y, "scale_y"))
        if self.scale_x <= 0 or self.scale_y <= 0:
            raise ValueError(f"复印机 {self.name} 的倍率必须为正")


@dataclass(frozen=True)
class Offset:
    """整数平移（裁边偏移）。"""

    dx: int = 0
    dy: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "dx", _as_int(self.dx, "offset.dx"))
        object.__setattr__(self, "dy", _as_int(self.dy, "offset.dy"))


@dataclass(frozen=True)
class CandidatePath:
    """候选复印路径：从原稿到成品页的机器序列。

    ``offsets`` 若给出，长度必须与 ``machines`` 相同，表示每一代舍入之后
    施加的整数平移；若留空则每一代都不平移。页面自身的裁边偏移不在此处
    指定，而由匹配阶段作为未知整数求解。
    """

    path_id: str
    machines: tuple[Machine, ...] = field(default_factory=tuple)
    offsets: tuple[Offset, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.path_id, str) or not self.path_id:
            raise ValueError("path_id 必须是非空字符串")
        machines = tuple(self.machines)
        if not machines:
            raise ValueError(f"路径 {self.path_id} 至少需要一代机器")
        for machine in machines:
            if not isinstance(machine, Machine):
                raise TypeError("machines 只能包含 Machine")
        object.__setattr__(self, "machines", machines)
        offsets = tuple(self.offsets)
        for offset in offsets:
            if not isinstance(offset, Offset):
                raise TypeError("offsets 只能包含 Offset")
        if offsets and len(offsets) != len(machines):
            raise ValueError(
                f"路径 {self.path_id} 的 offsets 长度 {len(offsets)} "
                f"与机器代数 {len(machines)} 不一致"
            )
        if not offsets:
            object.__setattr__(self, "offsets", ())
        else:
            object.__setattr__(self, "offsets", offsets)

    def steps(self) -> tuple[tuple[Machine, Offset], ...]:
        """按代返回 (机器, 平移)；缺省平移为零。"""

        zero = Offset()
        if self.offsets:
            return tuple(zip(self.machines, self.offsets))
        return tuple((machine, zero) for machine in self.machines)


@dataclass(frozen=True)
class MachineSequence:
    """一册共用的机器序列：逐代给出该代允许的机器设置集合。

    每个元素是该代若干台 ``Machine``。所有页面必须逐代选中同一台机器——
    也就是说，册级“共用”约束落在“实际实现的整条序列”上，而不是各页各取
    一台。``steps`` 的长度就是复印代数。
    """

    steps: tuple[tuple[Machine, ...], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        steps = tuple(tuple(step) for step in self.steps)
        if not steps:
            raise ValueError("机器序列至少需要一代")
        for index, step in enumerate(steps):
            if not step:
                raise ValueError(f"机器序列第 {index + 1} 代没有任何机器")
            for machine in step:
                if not isinstance(machine, Machine):
                    raise TypeError("机器序列只能包含 Machine")
        object.__setattr__(self, "steps", steps)

    def __len__(self) -> int:
        return len(self.steps)


@dataclass(frozen=True)
class Booklet:
    """一册：册内所有页面必须共用同一条机器序列。"""

    booklet_id: str
    machine_sequence: MachineSequence

    def __post_init__(self) -> None:
        if not isinstance(self.booklet_id, str) or not self.booklet_id:
            raise ValueError("booklet_id 必须是非空字符串")
        if not isinstance(self.machine_sequence, MachineSequence):
            raise TypeError("machine_sequence 必须是 MachineSequence")


@dataclass(frozen=True)
class Page:
    """一页的观测：所属册、候选复印路径、可见刻度与部分可辨认的编号。"""

    page_id: str
    booklet_id: str
    candidate_paths: tuple[CandidatePath, ...] = field(default_factory=tuple)
    ticks: tuple[Tick, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        for attr in ("page_id", "booklet_id"):
            value = getattr(self, attr)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{attr} 必须是非空字符串")
        paths = tuple(self.candidate_paths)
        for path in paths:
            if not isinstance(path, CandidatePath):
                raise TypeError("candidate_paths 只能包含 CandidatePath")
        if not paths:
            raise ValueError(f"页面 {self.page_id} 至少需要一条候选复印路径")
        ids = [path.path_id for path in paths]
        if len(ids) != len(set(ids)):
            raise ValueError(f"页面 {self.page_id} 的候选路径 id 重复")
        object.__setattr__(self, "candidate_paths", paths)
        object.__setattr__(self, "ticks", _coerce_ticks(self.ticks, "page.ticks"))
        if not self.ticks:
            raise ValueError(f"页面 {self.page_id} 至少需要一个可见刻度")
        _validate_unique_labels(self.ticks, f"页面 {self.page_id}")


def tick_from_specs(specs: Iterable[Sequence[object]]) -> tuple[Tick, ...]:
    """把 ``(x, y[, label])`` 序列转成刻度元组，便于构造测试数据。"""

    ticks = []
    for spec in specs:
        if len(spec) == 2:
            ticks.append(Tick(spec[0], spec[1]))
        elif len(spec) == 3:
            ticks.append(Tick(spec[0], spec[1], spec[2]))
        else:
            raise ValueError(f"刻度规格必须是 (x, y) 或 (x, y, label): {spec!r}")
    return tuple(ticks)
