"""观测刻度与模型刻度的对位求解。

模型刻度是某候选原稿沿某条路径变换后的整数点 (x, y, label)。
观测刻度是成品页上看到的点；两者之间允许一个**未知的整数平移 (dx, dy)**
（裁边），且要求：

* 观测页上的每个可见刻度都必须对上模型中的某个刻度（单射）；
* 带编号的观测刻度必须对上编号相同的模型刻度；
* 无编号的观测刻度可以对上任意刻度（编号只是看不清）。

编号锚定时平移唯一；没有编号锚点时，枚举所有能对齐首个观测刻度的平移，
再对剩余刻度做二部图匹配。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Sequence

from .model import Tick
from .transform import TransformedTick

__all__ = [
    "TickMatch",
    "TranslationMatch",
    "find_translations",
]


@dataclass(frozen=True)
class TickMatch:
    """一个观测刻度与模型刻度的对应关系。"""

    observed_index: int
    model_index: int
    model_x: int
    model_y: int
    label: int | None

    def to_dict(self) -> dict:
        return {
            "observed_index": self.observed_index,
            "model": {"x": self.model_x, "y": self.model_y, "label": self.label},
            "label": self.label,
        }


@dataclass(frozen=True)
class TranslationMatch:
    """一种可行的裁边平移及其对应的单射匹配。"""

    dx: int
    dy: int
    matches: tuple[TickMatch, ...]

    def to_dict(self) -> dict:
        return {
            "dx": self.dx,
            "dy": self.dy,
            "matches": [m.to_dict() for m in self.matches],
        }


def _integer_delta(a: Fraction, b: int) -> int | None:
    """返回 a - b，若为整数；否则 None。"""

    delta = a - b
    if delta.denominator != 1:
        return None
    return delta.numerator


def _kuhn(
    neighbours: Sequence[Sequence[int]], free_vertices: set[int]
) -> dict[int, int] | None:
    """标准增广路二部图匹配；``free_vertices`` 是还空着的模型下标。

    返回 观测下标 -> 模型下标 的映射；无法全部匹配时返回 None。
    结果只依赖输入顺序，保证确定性。
    """

    adjacency = [[v for v in row if v in free_vertices] for row in neighbours]
    assigned: dict[int, int] = {}
    owner: dict[int, int] = {}

    def augment(obs: int, visited: set[int]) -> bool:
        for model in adjacency[obs]:
            if model in visited:
                continue
            visited.add(model)
            if model not in owner or augment(owner[model], visited):
                owner[model] = obs
                assigned[obs] = model
                return True
        return False

    for obs in range(len(neighbours)):
        if not augment(obs, set()):
            return None
    return assigned


def _match_with_delta(
    observed: Sequence[Tick], model: Sequence[TransformedTick], dx: int, dy: int
) -> tuple[TickMatch, ...] | None:
    """在给定平移下做完整匹配；失败返回 None。"""

    label_to_model: dict[int, int] = {}
    for index, (_mx, _my, label) in enumerate(model):
        if label is not None:
            if label in label_to_model:
                # 模型内部编号重复应在上游被拒绝，这里再兜底。
                return None
            label_to_model[label] = index

    used: set[int] = set()
    forced: list[TickMatch] = []
    for obs_index, tick in enumerate(observed):
        if tick.label is None:
            continue
        model_index = label_to_model.get(tick.label)
        if model_index is None:
            return None
        mx, my, label = model[model_index]
        if mx + dx != tick.x or my + dy != tick.y:
            return None
        used.add(model_index)
        forced.append(TickMatch(obs_index, model_index, mx, my, label))

    unlabeled = [i for i, t in enumerate(observed) if t.label is None]
    neighbours = []
    for obs_index in unlabeled:
        tick = observed[obs_index]
        row = []
        for model_index, (mx, my, _label) in enumerate(model):
            if model_index in used:
                continue
            if mx + dx == tick.x and my + dy == tick.y:
                row.append(model_index)
        neighbours.append(row)

    assignment = _kuhn(neighbours, set(range(len(model))) - used)
    if assignment is None:
        return None

    matches = list(forced)
    for local_index, model_index in assignment.items():
        mx, my, label = model[model_index]
        matches.append(
            TickMatch(unlabeled[local_index], model_index, mx, my, label)
        )
    matches.sort(key=lambda m: m.observed_index)
    return tuple(matches)


def find_translations(
    observed: Sequence[Tick], model: Sequence[TransformedTick]
) -> tuple[TranslationMatch, ...]:
    """求所有可行的裁边平移（去重，按 (dx, dy) 升序）。

    ``model`` 每项为 ``(x, y, label)``，坐标必须是整数。
    """

    if not observed:
        return ()
    if not model:
        return ()

    deltas: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()

    labeled_positions = [i for i, t in enumerate(observed) if t.label is not None]
    if labeled_positions:
        # 编号确定的刻度唯一决定平移候选：同编号的模型刻度（正常只有一个）。
        obs_index = labeled_positions[0]
        anchor_label = observed[obs_index].label
        sources = [
            (obs_index, i)
            for i, (_x, _y, label) in enumerate(model)
            if label == anchor_label
        ]
    else:
        # 全部编号不可辨认：枚举能把首个观测刻度对齐到某个模型刻度的平移。
        sources = [(0, i) for i in range(len(model))]

    for obs_index, model_index in sources:
        obs_tick = observed[obs_index]
        mx, my, _label = model[model_index]
        dx = _integer_delta(obs_tick.x, mx)
        dy = _integer_delta(obs_tick.y, my)
        if dx is None or dy is None:
            continue
        if (dx, dy) in seen:
            continue
        seen.add((dx, dy))
        deltas.append((dx, dy))

    results = []
    for dx, dy in sorted(deltas):
        matches = _match_with_delta(observed, model, dx, dy)
        if matches is not None:
            results.append(TranslationMatch(dx, dy, matches))
    return tuple(results)
