"""内置的“键 + 种子 -> 三组顶点”哈希规则。

顶点空间被划分为三个互不相交的分区（三组顶点），规则对任意
``(键, 种子)`` 从每个分区各取一个顶点，保证三个顶点互不相同。
规则完全确定性、无外部依赖，可随磁盘目录一起重新装载。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

_MASK64 = 0xFFFFFFFFFFFFFFFF
_FNV_OFFSET = 0xCBF29CE484222325
_FNV_PRIME = 0x100000001B3


def splitmix64(x: int) -> int:
    """SplitMix64 的单轮混合，输入输出均为 64 位无符号整数。"""
    x = (x + 0x9E3779B97F4A7C15) & _MASK64
    z = x
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return z ^ (z >> 31)


def _mix_key(key: bytes) -> int:
    h = _FNV_OFFSET
    for byte in key:
        h ^= byte
        h = (h * _FNV_PRIME) & _MASK64
    return h


@runtime_checkable
class TripartiteRule(Protocol):
    """把 ``(键, 种子)`` 映射为三个顶点编号的可调用规则。"""

    def __call__(self, key: bytes, seed: int) -> tuple[int, int, int]: ...


def make_tripartite_rule(vertex_count: int) -> TripartiteRule:
    """构造一个三分区哈希规则闭包。

    ``vertex_count`` 个顶点被切成三个连续分区（大小尽量均分），
    返回的三个顶点分别落在三个分区中，因而天然互不相同。
    """
    if vertex_count < 3:
        raise ValueError("三分区规则至少需要 3 个顶点")

    base = vertex_count // 3
    extra = vertex_count % 3
    # 前 extra 个分区各多分一个顶点。
    bounds = [0]
    for i in range(3):
        bounds.append(bounds[-1] + base + (1 if i < extra else 0))
    sizes = [bounds[i + 1] - bounds[i] for i in range(3)]

    def rule(key: bytes, seed: int) -> tuple[int, int, int]:
        x = _mix_key(key) ^ splitmix64(seed & _MASK64)
        v0 = bounds[0] + splitmix64(x) % sizes[0]
        v1 = bounds[1] + splitmix64((x + 1) & _MASK64) % sizes[1]
        v2 = bounds[2] + splitmix64((x + 2) & _MASK64) % sizes[2]
        return v0, v1, v2

    rule.vertex_count = vertex_count  # type: ignore[attr-defined]
    rule.rule_id = 0  # type: ignore[attr-defined]  对应磁盘头 RULE_BUILTIN_TRIPARTITE
    return rule
