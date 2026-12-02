"""对“已经采用的擦屏动作串”做交接后可区分性诊断。

给定擦屏词 ``w``，先把每种列出的整屏初态确定性地推演到交接后状态；然后对
每个电极组、每一对实际出现的组内终态，在公开键乘积自动机上 BFS 求最短
区分键词。最后在所有组、所有初态对中取按键数最少（同长按组序、状态出现
序、键词字典序确定性打破平局）的一个，映射回输入中列出的两种**整屏初态**
返回。

若所有组的所有候选终态都两两颜色等价，则任何公开键序列都无法区分任何两种
初态，返回 ``None``。
"""

from __future__ import annotations

from dataclasses import dataclass

from .automata import color_trace, shortest_key_word
from .model import PanelProblem
from .planner import evaluate_sequence


@dataclass(frozen=True)
class Distinction:
    """一次成功的可区分性诊断结果。

    Attributes
    ----------
    initial_a / initial_b:
        输入 ``PanelProblem.initial_states`` 中列出的两种整屏初态（元组，
        第 g 项为第 g 组状态）。
    group_name / group_index:
        最先出现颜色差异的电极组。
    post_state_a / post_state_b:
        两种初态经给定擦屏序列后在该组的具体终态。
    keys:
        最短公开按键序列（指令名元组）；若交接当下颜色已不同则为空元组。
    trace_a / trace_b:
        两条状态沿 ``keys`` 的颜色读数轨迹，长度均为 ``len(keys) + 1``；
        最后一项是首次出现差异的颜色。
    """

    initial_a: tuple[str, ...]
    initial_b: tuple[str, ...]
    group_name: str
    group_index: int
    post_state_a: str
    post_state_b: str
    keys: tuple[str, ...]
    trace_a: tuple[str, ...]
    trace_b: tuple[str, ...]

    @property
    def key_count(self) -> int:
        return len(self.keys)

    def first_diff_step(self) -> int:
        """返回首次颜色不同发生在第几次按键之后（0 表示交接当下）。"""
        for step, (color_a, color_b) in enumerate(zip(self.trace_a, self.trace_b)):
            if color_a != color_b:
                return step
        raise RuntimeError("诊断结果的两条颜色轨迹应当存在差异")  # pragma: no cover


def diagnose(
    problem: PanelProblem, actions: tuple[str, ...] | list[str]
) -> Distinction | None:
    """诊断给定擦屏序列下是否存在可区分的两种初态。

    返回全局最短公开按键序列对应的区分；不可区分时返回 ``None``。
    未知擦屏指令会由 :func:`evaluate_sequence` 抛 :class:`SpecError`。
    """
    report = evaluate_sequence(problem, actions)
    post_states = report.final_states  # 与 initial_states 同序

    best_sort_key: tuple[int, int, int, int, tuple[str, ...]] | None = None
    best: Distinction | None = None

    for group_index, group in enumerate(problem.groups):
        # 每个组内终态 -> 它第一次由哪种列出的整屏初态到达。
        representative: dict[str, int] = {}
        present_states: list[str] = []
        for initial_index, full_post in enumerate(post_states):
            state = full_post[group_index]
            if state not in representative:
                representative[state] = initial_index
                present_states.append(state)

        for left_order in range(len(present_states)):
            for right_order in range(left_order + 1, len(present_states)):
                state_a = present_states[left_order]
                state_b = present_states[right_order]
                keys = shortest_key_word(
                    group, problem.page_keys, state_a, state_b
                )
                if keys is None:
                    continue

                trace_a = color_trace(group, keys, state_a)
                trace_b = color_trace(group, keys, state_b)
                distinction = Distinction(
                    initial_a=problem.initial_states[representative[state_a]],
                    initial_b=problem.initial_states[representative[state_b]],
                    group_name=group.name,
                    group_index=group_index,
                    post_state_a=state_a,
                    post_state_b=state_b,
                    keys=keys,
                    trace_a=trace_a,
                    trace_b=trace_b,
                )
                sort_key = (
                    len(keys),
                    group_index,
                    left_order,
                    right_order,
                    keys,
                )
                if best_sort_key is None or sort_key < best_sort_key:
                    best_sort_key = sort_key
                    best = distinction

    return best


def distinguish_initial_pair(
    problem: PanelProblem,
    actions: tuple[str, ...] | list[str],
    initial_index_a: int,
    initial_index_b: int,
) -> Distinction | None:
    """针对**指定的两个** ``initial_states`` 下标求最短区分键序列。

    与 :func:`diagnose` 的区别仅在于不遍历所有初态对；返回的
    :class:`Distinction` 中 ``initial_a/initial_b`` 即指定的两种初态。
    若二者在所有组上都观察等价则返回 ``None``。
    """
    report = evaluate_sequence(problem, actions)
    initial_count = len(problem.initial_states)
    if not (0 <= initial_index_a < initial_count and 0 <= initial_index_b < initial_count):
        raise IndexError(
            f"初态下标越界: {initial_index_a}, {initial_index_b}；"
            f"共 {initial_count} 种初态"
        )
    if initial_index_a == initial_index_b:
        return None

    post_a = report.final_states[initial_index_a]
    post_b = report.final_states[initial_index_b]

    best_sort_key: tuple[int, int, tuple[str, ...]] | None = None
    best: Distinction | None = None
    for group_index, group in enumerate(problem.groups):
        state_a = post_a[group_index]
        state_b = post_b[group_index]
        keys = shortest_key_word(group, problem.page_keys, state_a, state_b)
        if keys is None:
            continue
        trace_a = color_trace(group, keys, state_a)
        trace_b = color_trace(group, keys, state_b)
        distinction = Distinction(
            initial_a=problem.initial_states[initial_index_a],
            initial_b=problem.initial_states[initial_index_b],
            group_name=group.name,
            group_index=group_index,
            post_state_a=state_a,
            post_state_b=state_b,
            keys=keys,
            trace_a=trace_a,
            trace_b=trace_b,
        )
        sort_key = (len(keys), group_index, keys)
        if best_sort_key is None or sort_key < best_sort_key:
            best_sort_key = sort_key
            best = distinction
    return best
