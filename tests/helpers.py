"""测试共用的独立枚举/预言机工具（不被 unittest 当作测试模块收集）。"""

from __future__ import annotations

import sys
from collections import deque
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eink_clear import is_safe_sequence  # noqa: E402


def words_with_cost_cap(commands, cap: int):
    """枚举所有总耗时 ``<= cap`` 的指令序列（含空序列）。

    指令耗时均为正整数，因此按代价剪枝的 DFS 不会漏掉任何候选。
    每个序列恰好产出一次。
    """
    names = [command.name for command in commands]
    costs = [command.cost for command in commands]

    def dfs(prefix: list[str], total: int):
        yield tuple(prefix)
        for name, cost in zip(names, costs):
            if total + cost <= cap:
                prefix.append(name)
                yield from dfs(prefix, total + cost)
                prefix.pop()

    yield from dfs([], 0)


def brute_min_safe_cost(problem, cap: int):
    """独立暴力枚举：在总耗时 <= cap 的所有擦屏词中找最小安全耗时。

    返回 ``(best_cost, optimal_words)``；cap 内无安全词时返回
    ``(None, [])``。安全性直接走 :func:`eink_clear.is_safe_sequence`
    的逐初态模拟，与求解器的集合搜索是不同代码路径。
    """
    cost_of = problem.command_costs
    best_cost: int | None = None
    best_words: list[tuple[str, ...]] = []
    for word in words_with_cost_cap(problem.commands, cap):
        if not is_safe_sequence(problem, word):
            continue
        cost = sum(cost_of[name] for name in word)
        if best_cost is None or cost < best_cost:
            best_cost = cost
            best_words = [word]
        elif cost == best_cost:
            best_words.append(word)
    return best_cost, best_words


def key_words_by_length(page_keys, max_length: int):
    """按长度递增枚举所有公开键序列（空序列最先）。"""
    for length in range(max_length + 1):
        for word in product(page_keys, repeat=length):
            yield tuple(word)


def oracle_shortest_distinction(problem, actions):
    """诊断功能的独立 BFS 预言机。

    在“两种整屏初态交接后的完整状态对”上做多源 BFS，观察量是**整屏颜色
    向量**（各组颜色组成的元组）。返回最短区分按键数；任何键序列都无法
    区分时返回 ``None``。与 ``eink_clear.diagnose`` 的逐组乘积 BFS 相互
    独立（后者按组分解并映射回初态）。
    """
    group_count = len(problem.groups)

    posts = []
    for initial in problem.initial_states:
        current = list(initial)
        for action in actions:
            for group_index, group in enumerate(problem.groups):
                current[group_index] = group.erase[action][current[group_index]]
        posts.append(tuple(current))

    def color_vector(full_state: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(
            problem.groups[gi].colors[full_state[gi]] for gi in range(group_count)
        )

    def press(full_state: tuple[str, ...], key: str) -> tuple[str, ...]:
        return tuple(
            problem.groups[gi].page[key][full_state[gi]]
            for gi in range(group_count)
        )

    sources = {
        (posts[i], posts[j])
        for i in range(len(posts))
        for j in range(i + 1, len(posts))
    }
    visited: set[tuple[tuple[str, ...], tuple[str, ...]]] = set(sources)
    queue: deque[tuple[tuple[str, ...], tuple[str, ...], int]] = deque(
        (left, right, 0) for left, right in sources
    )

    while queue:
        left, right, depth = queue.popleft()
        if color_vector(left) != color_vector(right):
            return depth
        for key in problem.page_keys:
            next_pair = (press(left, key), press(right, key))
            if next_pair not in visited:
                visited.add(next_pair)
                queue.append((next_pair[0], next_pair[1], depth + 1))
    return None
