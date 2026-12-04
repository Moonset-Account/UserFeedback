"""输入数据模型与基础校验。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Reservation:
    """一次功能单元占用。

    unit      : 功能单元标识（整数或字符串）
    offset    : 相对操作起始拍的拍段（非负整数），可以跨 II 周期尾
    capacity  : 该单元每拍可并行接受的占用数，默认 1
    """

    unit: object
    offset: int
    capacity: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.offset, int) or isinstance(self.offset, bool):
            raise TypeError("Reservation.offset 必须是整数")
        if self.offset < 0:
            raise ValueError("Reservation.offset 必须非负")
        if not isinstance(self.capacity, int) or isinstance(self.capacity, bool):
            raise TypeError("Reservation.capacity 必须是整数")
        if self.capacity <= 0:
            raise ValueError("Reservation.capacity 必须为正整数")


@dataclass(frozen=True)
class Operation:
    """循环体中的一个操作。

    name         : 操作名
    latency      : 操作延迟（正整数），作为依赖边默认需要的拍数
    reservations : 相对起始拍的功能单元占用段列表
    """

    name: str
    latency: int
    reservations: tuple[Reservation, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("Operation.name 必须是非空字符串")
        if not isinstance(self.latency, int) or isinstance(self.latency, bool):
            raise TypeError("Operation.latency 必须是整数")
        if self.latency <= 0:
            raise ValueError("Operation.latency 必须为正整数")
        for r in self.reservations:
            if not isinstance(r, Reservation):
                raise TypeError("Operation.reservations 必须是 Reservation 列表")


@dataclass(frozen=True)
class Dependence:
    """依赖边 src -> dst，跨越 distance 次迭代。

    distance : 依赖跨越的迭代数（非负）。distance=0 表示同一次迭代内依赖，
               distance>=1 表示循环携带（loop-carried）依赖。
    latency  : 数据就绪需要的拍数；None 表示取 src 操作自身的 latency。
    """

    src: str
    dst: str
    distance: int = 0
    latency: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.src, str) or not self.src:
            raise ValueError("Dependence.src 必须是非空字符串")
        if not isinstance(self.dst, str) or not self.dst:
            raise ValueError("Dependence.dst 必须是非空字符串")
        if not isinstance(self.distance, int) or isinstance(self.distance, bool):
            raise TypeError("Dependence.distance 必须是整数")
        if self.distance < 0:
            raise ValueError("Dependence.distance 必须非负")
        if self.latency is not None:
            if not isinstance(self.latency, int) or isinstance(self.latency, bool):
                raise TypeError("Dependence.latency 必须是整数或 None")
            if self.latency <= 0:
                raise ValueError("Dependence.latency 必须为正整数")


@dataclass(frozen=True)
class Problem:
    """一次模数调度问题实例。

    operations  : 至多 8 个操作
    dependences : 依赖边
    window      : 有限发射窗口大小，每个操作的起始拍 s_i 满足 0 <= s_i < window
    min_ii      : 启动间隔搜索下界（含）
    max_ii      : 启动间隔搜索上界（含）
    """

    operations: tuple[Operation, ...]
    dependences: tuple[Dependence, ...] = ()
    window: int = 0
    min_ii: int = 1
    max_ii: int = 1

    def __post_init__(self) -> None:
        # 兼容调用方传入 list 的情况（frozen dataclass 用 object.__setattr__ 规整）。
        ops = tuple(self.operations)
        deps = tuple(self.dependences)
        object.__setattr__(self, "operations", ops)
        object.__setattr__(self, "dependences", deps)

        if not 1 <= len(ops) <= 8:
            raise ValueError("操作数量必须在 1 到 8 之间")
        names = [op.name for op in ops]
        if len(set(names)) != len(names):
            raise ValueError("操作名必须唯一")
        # 容量是功能单元的固有属性：同一单元在所有占用段中的 capacity 必须一致
        unit_capacity: dict[object, int] = {}
        for op in ops:
            for r in op.reservations:
                if r.unit in unit_capacity and unit_capacity[r.unit] != r.capacity:
                    raise ValueError(
                        f"单元 {r.unit!r} 的容量声明不一致: "
                        f"{unit_capacity[r.unit]} 与 {r.capacity}"
                    )
                unit_capacity[r.unit] = r.capacity
        name_set = set(names)
        for d in deps:
            if not isinstance(d, Dependence):
                raise TypeError("dependences 必须是 Dependence 列表")
            if d.src not in name_set or d.dst not in name_set:
                raise ValueError(f"依赖边引用了不存在的操作: {d.src} -> {d.dst}")
        for attr in ("window", "min_ii", "max_ii"):
            value = getattr(self, attr)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"{attr} 必须是整数")
            if value <= 0:
                raise ValueError(f"{attr} 必须为正整数")
        if self.min_ii > self.max_ii:
            raise ValueError("min_ii 不能大于 max_ii")
        if self.window < 1:
            raise ValueError("window 必须为正整数")

    @property
    def op_index(self) -> dict[str, int]:
        return {op.name: i for i, op in enumerate(self.operations)}

    def edge_latency(self, edge: Dependence) -> int:
        """依赖边实际要求的就绪拍数。"""
        if edge.latency is not None:
            return edge.latency
        return self.operations[self.op_index[edge.src]].latency
