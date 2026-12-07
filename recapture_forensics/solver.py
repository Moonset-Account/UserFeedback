"""翻拍序列枚举与争议像素分析。

判定口径（防御性、纯离线）：

* 一条设备序列对某个卡格可行，当且仅当卡格已知原始亮度依次经过序列
  中每台设备的“映射后立即取整”后，落入该卡格的观测读数（确定值或
  闭区间）；
* 所有卡格必须共用同一条设备序列（逐序列取交集，而非逐格各算各的）；
* 设备先后限制按偏序解释：约束 ``(a, b)`` 要求序列中一旦出现 ``b``，
  其之前必须已经出现过 ``a``；
* 没有任何可行序列 ⇒ 证物不符（``Verdict.INCONSISTENT``）；存在多个
  不同代数的可行序列 ⇒ 代数无法确定（``Verdict.GENERATION_AMBIGUOUS``），
  这不是不符，不得误报。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence, Union

from .model import (
    LEVELS,
    Cell,
    Device,
    DeviceOrdering,
    Reading,
    Verdict,
    _validate_level,
)


@dataclass(frozen=True)
class Explanation:
    """争议像素的一条完整解释。

    :param origin: 候选原始灰阶。
    :param generation: 翻拍代数（序列长度，0 表示未翻拍）。
    :param sequence: 设备名序列。
    :param trajectory: 逐代灰阶，长度为 ``generation + 1``，
        ``trajectory[0] == origin``，末位为当前读数。
    """

    origin: int
    generation: int
    sequence: tuple[str, ...]
    trajectory: tuple[int, ...]


@dataclass(frozen=True)
class CaseResult:
    """阶梯卡核对结果。"""

    feasible_generations: tuple[int, ...]
    sequences_by_generation: Mapping[int, tuple[tuple[str, ...], ...]]
    feasible_sequences: tuple[tuple[str, ...], ...]

    @property
    def consistent(self) -> bool:
        """是否至少存在一条可行序列（证物未出现不符）。"""

        return bool(self.feasible_sequences)

    @property
    def determined_generation(self) -> int | None:
        """仅当可行代数唯一时返回该代数，否则返回 ``None``。"""

        if len(self.feasible_generations) == 1:
            return self.feasible_generations[0]
        return None


@dataclass(frozen=True)
class PixelReport:
    """争议像素在全部卡格认可序列上的分析报告。"""

    reading: Reading
    explanations: tuple[Explanation, ...]
    verdict: Verdict

    @property
    def possible_origins(self) -> tuple[int, ...]:
        """原始灰阶的可能集合（升序去重）。"""

        return tuple(sorted({e.origin for e in self.explanations}))

    @property
    def feasible_generations(self) -> tuple[int, ...]:
        """能解释该像素的代数集合（升序去重）。"""

        return tuple(sorted({e.generation for e in self.explanations}))

    @property
    def feasible_sequences(self) -> tuple[tuple[str, ...], ...]:
        """能解释该像素的设备序列集合（字典序去重）。"""

        return tuple(sorted({e.sequence for e in self.explanations}))

    @property
    def generation_determined(self) -> bool:
        """代数是否唯一确定。"""

        return len(self.feasible_generations) == 1

    @property
    def sequence_determined(self) -> bool:
        """设备序列是否唯一确定。"""

        return len(self.feasible_sequences) == 1


@dataclass(frozen=True)
class ForensicsCase:
    """一次完整的翻拍取证核对。

    :param devices: 候选设备（保留传入顺序，名称必须唯一）。
    :param cells: 阶梯卡卡格，至少一格；所有卡格共用一条设备序列。
    :param max_recaptures: 最多翻拍次数（含），必须 >= 0。
    :param ordering: 已确认的设备先后限制。
    """

    devices: tuple[Device, ...]
    cells: tuple[Cell, ...]
    max_recaptures: int
    ordering: DeviceOrdering = field(default_factory=DeviceOrdering)
    _by_name: Mapping[str, Device] = field(init=False, repr=False, compare=False)
    _prereq: Mapping[str, frozenset[str]] = field(
        init=False, repr=False, compare=False
    )

    def __init__(
        self,
        devices: Sequence[Device],
        cells: Sequence[Cell],
        max_recaptures: int,
        ordering: DeviceOrdering | None = None,
    ) -> None:
        devs = tuple(devices)
        if not devs:
            raise ValueError("至少需要一台候选设备")
        names = [d.name for d in devs]
        if len(set(names)) != len(names):
            raise ValueError("设备名必须唯一")
        by_name = {d.name: d for d in devs}

        if not isinstance(max_recaptures, int) or isinstance(max_recaptures, bool):
            raise TypeError("max_recaptures 必须为 int")
        if max_recaptures < 0:
            raise ValueError("max_recaptures 必须 >= 0")

        order = ordering if ordering is not None else DeviceOrdering()
        if not isinstance(order, DeviceOrdering):
            raise TypeError("ordering 必须为 DeviceOrdering 实例")
        prereq: dict[str, set[str]] = {name: set() for name in names}
        for a, b in order.pairs:
            if a not in by_name or b not in by_name:
                raise ValueError(f"先后限制引用了未知设备: {(a, b)}")
            prereq[b].add(a)

        cs = tuple(cells)
        if not cs:
            raise ValueError("至少需要一个阶梯卡卡格")
        for cell in cs:
            if not isinstance(cell, Cell):
                raise TypeError("cells 元素必须为 Cell 实例")

        object.__setattr__(self, "devices", devs)
        object.__setattr__(self, "cells", cs)
        object.__setattr__(self, "max_recaptures", max_recaptures)
        object.__setattr__(self, "ordering", order)
        object.__setattr__(self, "_by_name", by_name)
        object.__setattr__(
            self, "_prereq", {k: frozenset(v) for k, v in prereq.items()}
        )

    # ------------------------------------------------------------------
    # 序列枚举与卡格可行性
    # ------------------------------------------------------------------
    def _enumerate_sequences(self, k: int) -> list[tuple[str, ...]]:
        """枚举长度为 k 且满足先后限制的全部设备名序列。"""

        names = [d.name for d in self.devices]
        results: list[tuple[str, ...]] = []
        prefix: list[str] = []
        placed: set[str] = set()

        def dfs() -> None:
            if len(prefix) == k:
                results.append(tuple(prefix))
                return
            for name in names:
                if self._prereq[name] <= placed:
                    prefix.append(name)
                    is_new = name not in placed
                    placed.add(name)
                    dfs()
                    prefix.pop()
                    if is_new:
                        placed.discard(name)

        dfs()
        return results

    def _sequence_fits_cells(self, sequence: tuple[str, ...]) -> bool:
        """所有卡格是否都能被同一条序列解释。

        每一步都对“当前”灰阶应用下一台设备（映射后立即取整），
        而不是重复应用首步结果。
        """

        for cell in self.cells:
            level = cell.original
            for name in sequence:
                level = self._by_name[name].apply(level)
            if not cell.reading.contains(level):
                return False
        return True

    def solve(self) -> CaseResult:
        """枚举 0..max_recaptures 内所有可行代数与序列。"""

        by_gen: dict[int, tuple[tuple[str, ...], ...]] = {}
        all_sequences: list[tuple[str, ...]] = []
        for k in range(self.max_recaptures + 1):
            fitting = [
                seq
                for seq in self._enumerate_sequences(k)
                if self._sequence_fits_cells(seq)
            ]
            if fitting:
                fitting.sort()
                by_gen[k] = tuple(fitting)
                all_sequences.extend(fitting)
        all_sequences = sorted(set(all_sequences))
        return CaseResult(
            feasible_generations=tuple(sorted(by_gen)),
            sequences_by_generation=by_gen,
            feasible_sequences=tuple(all_sequences),
        )

    # ------------------------------------------------------------------
    # 争议像素
    # ------------------------------------------------------------------
    def _trajectory(
        self, origin: int, sequence: tuple[str, ...]
    ) -> tuple[int, ...]:
        """给定原始灰阶与设备序列，计算逐代（每步立即取整的）灰阶。"""

        trajectory = [origin]
        level = origin
        for name in sequence:
            level = self._by_name[name].apply(level)
            trajectory.append(level)
        return tuple(trajectory)

    def possible_origins(
        self,
        pixel_reading: Union[Reading, int],
        result: CaseResult | None = None,
    ) -> tuple[int, ...]:
        """计算争议像素原始灰阶的可能集合（升序）。

        只考虑卡格共同认可的设备序列；在任一可行序列下能落入读数的
        原始灰阶都计入集合。
        """

        reading = _coerce_reading(pixel_reading)
        case_result = result if result is not None else self.solve()
        origins: set[int] = set()
        for sequence in case_result.feasible_sequences:
            for origin in LEVELS:
                trajectory = self._trajectory(origin, sequence)
                if reading.contains(trajectory[-1]):
                    origins.add(origin)
        return tuple(sorted(origins))

    def explain_pixel(
        self,
        pixel_reading: Union[Reading, int],
        candidate_origins: Iterable[int],
        result: CaseResult | None = None,
    ) -> PixelReport:
        """对候选原色（候选原始灰阶）分别给出逐代灰阶解释。

        每个候选原色在每条卡格认可序列上独立检验；只要某条序列下末代
        读数吻合，就生成一条 :class:`Explanation`。候选原色无法被任何
        序列解释时，它只是不出现在解释中，不会把“代数无法确定”误报
        为证物不符——仅当没有任何解释时才判定 ``INCONSISTENT``。
        """

        reading = _coerce_reading(pixel_reading)
        origins = [_validate_level(int(o), "候选原始灰阶") for o in candidate_origins]
        if len(origins) != len(set(origins)):
            raise ValueError("候选原始灰阶必须互不相同")
        case_result = result if result is not None else self.solve()

        explanations: list[Explanation] = []
        for sequence in case_result.feasible_sequences:
            for origin in origins:
                trajectory = self._trajectory(origin, sequence)
                if reading.contains(trajectory[-1]):
                    explanations.append(
                        Explanation(
                            origin=origin,
                            generation=len(sequence),
                            sequence=sequence,
                            trajectory=trajectory,
                        )
                    )
        explanations.sort(key=lambda e: (e.origin, e.generation, e.sequence))

        generations = {e.generation for e in explanations}
        if not explanations:
            verdict = Verdict.INCONSISTENT
        elif len(generations) == 1:
            verdict = Verdict.CONSISTENT
        else:
            verdict = Verdict.GENERATION_AMBIGUOUS
        return PixelReport(
            reading=reading,
            explanations=tuple(explanations),
            verdict=verdict,
        )


def _coerce_reading(value: Union[Reading, int]) -> Reading:
    if isinstance(value, Reading):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return Reading.exact(value)
    raise TypeError("读数必须为 int 或 Reading 实例")


# ----------------------------------------------------------------------
# 模块级便捷 API
# ----------------------------------------------------------------------
def solve(
    devices: Sequence[Device],
    cells: Sequence[Cell],
    max_recaptures: int,
    ordering: DeviceOrdering | None = None,
) -> CaseResult:
    """构造 :class:`ForensicsCase` 并立即求解。"""

    return ForensicsCase(devices, cells, max_recaptures, ordering).solve()


def possible_origins(
    devices: Sequence[Device],
    cells: Sequence[Cell],
    max_recaptures: int,
    pixel_reading: Union[Reading, int],
    ordering: DeviceOrdering | None = None,
) -> tuple[int, ...]:
    """模块级便捷封装：求解后反推争议像素原始灰阶的可能集合。"""

    case = ForensicsCase(devices, cells, max_recaptures, ordering)
    return case.possible_origins(pixel_reading)


def explain_pixel(
    devices: Sequence[Device],
    cells: Sequence[Cell],
    max_recaptures: int,
    pixel_reading: Union[Reading, int],
    candidate_origins: Iterable[int],
    ordering: DeviceOrdering | None = None,
) -> PixelReport:
    """模块级便捷封装：求解并解释争议像素的候选原色。"""

    case = ForensicsCase(devices, cells, max_recaptures, ordering)
    return case.explain_pixel(pixel_reading, candidate_origins)
