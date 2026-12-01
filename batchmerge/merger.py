"""窗口分数归并。

每个位置记录声明覆盖它的窗口数（依赖数），只有全部依赖窗口的分数都到达后，
该位置才具备流出资格；并且严格按位置原顺序流出——前面的位置未就绪时，
后面即使已就绪也必须等待。重叠位置按版本声明的聚合规则合并。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from .specs import OverlapRule, ScoreChunk, Window


class Aggregator:
    """重叠位置聚合器接口。"""

    def __init__(self) -> None:
        self._values: List[float] = []

    def add(self, value: float) -> None:
        self._values.append(value)

    def result(self) -> float:
        raise NotImplementedError

    @staticmethod
    def create(rule: OverlapRule) -> "Aggregator":
        mapping: Dict[OverlapRule, Callable[[], Aggregator]] = {
            OverlapRule.FIRST: FirstAggregator,
            OverlapRule.LAST: LastAggregator,
            OverlapRule.MEAN: MeanAggregator,
            OverlapRule.MAX: MaxAggregator,
            OverlapRule.SUM: SumAggregator,
        }
        return mapping[rule]()


class FirstAggregator(Aggregator):
    def result(self) -> float:
        return self._values[0]


class LastAggregator(Aggregator):
    def result(self) -> float:
        return self._values[-1]


class MeanAggregator(Aggregator):
    def result(self) -> float:
        return sum(self._values) / len(self._values)


class MaxAggregator(Aggregator):
    def result(self) -> float:
        return max(self._values)


class SumAggregator(Aggregator):
    def result(self) -> float:
        return sum(self._values)


@dataclass
class _PositionState:
    dependency_count: int
    received: int = 0
    aggregator: Optional[Aggregator] = None


class Merger:
    """单请求的位置级归并器。"""

    def __init__(self, request_id: str, token_count: int,
                 windows: List[Window], rule: OverlapRule):
        self.request_id = request_id
        self.token_count = token_count
        self.rule = rule
        self._positions: Dict[int, _PositionState] = {}
        self._received_windows: set[str] = set()
        self._next_to_emit = 0
        self.emissions: List[Tuple[int, float]] = []

        for p in range(token_count):
            self._positions[p] = _PositionState(
                dependency_count=0,
                aggregator=Aggregator.create(rule),
            )
        for w in windows:
            for p in range(w.start, w.end):
                self._positions[p].dependency_count += 1

    def receive(self, chunk: ScoreChunk) -> None:
        """接收一个窗口的分数块；重复窗口将被拒绝。"""
        if chunk.request_id != self.request_id:
            raise ValueError("分数块不属于该归并器")
        if chunk.window_id in self._received_windows:
            raise AssertionError(f"窗口 {chunk.window_id} 的分数重复到达")
        if len(chunk.positions) != len(chunk.scores):
            raise ValueError("positions 与 scores 长度不一致")
        self._received_windows.add(chunk.window_id)
        for pos, score in zip(chunk.positions, chunk.scores):
            state = self._positions.get(pos)
            if state is None:
                raise ValueError(f"位置 {pos} 超出请求范围 [0, {self.token_count})")
            state.aggregator.add(score)
            state.received += 1
            if state.received > state.dependency_count:
                raise AssertionError(
                    f"位置 {pos} 收到的分数超过声明依赖数 {state.dependency_count}"
                )

    def _ready(self, pos: int) -> bool:
        state = self._positions[pos]
        return state.received == state.dependency_count

    def drain(self) -> List[Tuple[int, float]]:
        """从下一个待流出位置开始，按原顺序流出所有连续就绪位置。"""
        out: List[Tuple[int, float]] = []
        while (
            self._next_to_emit < self.token_count
            and self._ready(self._next_to_emit)
        ):
            pos = self._next_to_emit
            value = self._positions[pos].aggregator.result()
            out.append((pos, value))
            self.emissions.append((pos, value))
            self._next_to_emit += 1
        return out

    @property
    def complete(self) -> bool:
        return self._next_to_emit >= self.token_count

    @property
    def emitted_count(self) -> int:
        return len(self.emissions)
