"""有限状态自动机工具：公开键下的颜色等价划分与最短区分序列。

判定“擦屏后各候选状态此后逐组颜色都与原初态无关”，等价于判定这些状态在
以**颜色读数为输出、公开翻页键为输入字母表**的 Moore 机上是否彼此
观察等价。状态数至多 6，直接用分区求精（Moore / Hopcroft 的朴素形式）。
"""

from __future__ import annotations

from collections import deque

from .model import GroupSpec


def _partition_blocks(block: list[int]) -> frozenset[frozenset[int]]:
    buckets: dict[int, list[int]] = {}
    for index, block_id in enumerate(block):
        buckets.setdefault(block_id, []).append(index)
    return frozenset(frozenset(members) for members in buckets.values())


def equivalence_map(group: GroupSpec, page_keys: tuple[str, ...]) -> dict[str, int]:
    """返回 ``状态 -> 等价类编号``。

    两个状态编号相同，当且仅当对任意公开键序列，它们沿途（含零次按键时的
    当前读数）的颜色序列完全一致。等价类编号仅在本函数返回值内有意义。
    """
    states = tuple(group.states)
    index_of = {state: index for index, state in enumerate(states)}

    # 初始划分：颜色读数相同的状态同块（零次按键看到的就是当前颜色）。
    color_to_id: dict[str, int] = {}
    block: list[int] = []
    for state in states:
        color = group.colors[state]
        if color not in color_to_id:
            color_to_id[color] = len(color_to_id)
        block.append(color_to_id[color])

    while True:
        signature_to_id: dict[tuple[object, ...], int] = {}
        refined: list[int] = []
        for index, state in enumerate(states):
            successor_blocks = tuple(
                block[index_of[group.page[key][state]]] for key in page_keys
            )
            signature = (block[index], successor_blocks)
            if signature not in signature_to_id:
                signature_to_id[signature] = len(signature_to_id)
            refined.append(signature_to_id[signature])

        if _partition_blocks(refined) == _partition_blocks(block):
            # 划分已稳定；返回求精后的编号（同块编号相同即可）。
            return {
                state: class_id for state, class_id in zip(states, refined)
            }
        block = refined


def shortest_key_word(
    group: GroupSpec,
    page_keys: tuple[str, ...],
    state_a: str,
    state_b: str,
) -> tuple[str, ...] | None:
    """求使两个状态在某一步颜色读数不同的最短公开键序列。

    在有序状态对 ``(a, b)`` 的乘积自动机上 BFS，目标是到达
    ``colors[a] != colors[b]`` 的状态对；空序列合法（交接当下颜色已不同）。
    若两个状态观察等价、任何键序列都无法区分，返回 ``None``。

    BFS 按 ``page_keys`` 的声明顺序展开边，因此同长答案确定性地取最先发现的
    一条（仅影响平局时返回哪条，不影响最短长度）。
    """
    if group.colors[state_a] != group.colors[state_b]:
        return ()

    start = (state_a, state_b)
    # node -> (父节点, 从父节点走到本节点所用的键)；起点父节点为 None。
    previous: dict[tuple[str, str], tuple[tuple[str, str] | None, str | None]] = {
        start: (None, None)
    }
    queue: deque[tuple[str, str]] = deque([start])
    goal: tuple[str, str] | None = None

    while queue:
        node = queue.popleft()
        left, right = node
        if group.colors[left] != group.colors[right]:
            goal = node
            break
        for key in page_keys:
            next_node = (
                group.page[key][left],
                group.page[key][right],
            )
            if next_node not in previous:
                previous[next_node] = (node, key)
                queue.append(next_node)

    if goal is None:
        return None

    reversed_keys: list[str] = []
    current = goal
    while previous[current][0] is not None:
        parent, key = previous[current]
        assert key is not None
        reversed_keys.append(key)
        assert parent is not None
        current = parent
    reversed_keys.reverse()
    return tuple(reversed_keys)


def color_trace(
    group: GroupSpec,
    keys: tuple[str, ...],
    start: str,
) -> tuple[str, ...]:
    """返回从 ``start`` 起依次施加 ``keys`` 后每一步的颜色读数。

    结果长度为 ``len(keys) + 1``，首项是施加键之前（交接当下）的颜色。
    """
    trace = [group.colors[start]]
    current = start
    for key in keys:
        current = group.page[key][current]
        trace.append(group.colors[current])
    return tuple(trace)
