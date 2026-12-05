"""RoPE 键缓存换基（re-basing）模块。

长上下文推理在切换位置缩放表（如 NTK / YaRN 式重标定）时，历史键缓存中的
成对通道仍按旧角度旋转。本模块在推理运行时对缓存页执行换基：

* 输入：缓存页（``KeyCache``）、每个位置最初使用的角度表、目标位置映射、
  目标角度表。
* 对每对通道施加差角旋转 ``R(new - old)``，把键变到新坐标；未参与旋转的
  通道原样保留。
* 写时复制（copy-on-write）：旧物理行绝不被改写。不同会话可引用同一物理行
  但映射到不同目标位置；仍在服务的旧会话继续读到旧键。
* 幂等：重复切换到同一版本不会再次旋转。
* 校验：可用查询向量点积，对照从原始未旋转键重算的结果（见
  ``rotate_key`` / ``dot`` / ``max_score_error``）。

仅使用 Python 标准库，纯浮点合成数据，无外部依赖、无网络访问。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

# 物理行引用：(page_id, row_index)
RowRef = tuple[int, int]

__all__ = [
    "RowRef",
    "KeyCache",
    "SessionView",
    "RewrittenRow",
    "RebaseResult",
    "rebase_session",
    "rotate_key",
    "dot",
    "max_abs_diff",
    "max_score_error",
]


class KeyCache:
    """分页键缓存。行只追加、绝不原地改写，是写时复制换基的基础。"""

    def __init__(self, page_size: int) -> None:
        if page_size < 1:
            raise ValueError("page_size 必须 >= 1")
        self.page_size = page_size
        self.pages: dict[int, list[list[float]]] = {}
        self._active_page: int = -1
        self._next_page_id: int = 0

    def read_row(self, ref: RowRef) -> list[float]:
        """按引用读取物理行（返回内部行的只读语义副本）。"""
        page_id, row_index = ref
        try:
            return list(self.pages[page_id][row_index])
        except KeyError as exc:
            raise KeyError(f"未知缓存页: {page_id}") from exc
        except IndexError as exc:
            raise IndexError(f"页 {page_id} 内无行 {row_index}") from exc

    def append_row(self, row: list[float]) -> RowRef:
        """把一行写入当前页（满则开新页），返回新行的物理引用。"""
        if self._active_page < 0 or len(self.pages[self._active_page]) >= self.page_size:
            self._active_page = self._next_page_id
            self._next_page_id += 1
            self.pages[self._active_page] = []
        page = self.pages[self._active_page]
        page.append(list(row))
        return (self._active_page, len(page) - 1)

    def row_count(self) -> int:
        """缓存中的物理行总数（用于断言换基是否真正发生了写）。"""
        return sum(len(page) for page in self.pages.values())


@dataclass
class SessionView:
    """一个会话的引用表：逻辑位置 -> 物理行，以及当前键所处的缩放表版本。"""

    session_id: str
    refs: list[RowRef]
    version: int = 0


@dataclass
class RewrittenRow:
    """一条实际被改写（换基后写入新物理行）的记录。"""

    logical_index: int
    old_ref: RowRef
    new_ref: RowRef


@dataclass
class RebaseResult:
    """换基输出：新引用表、实际改写的行、直接复用的逻辑位置、是否被幂等跳过。"""

    view: SessionView
    rewritten: list[RewrittenRow] = field(default_factory=list)
    shared: list[int] = field(default_factory=list)
    skipped: bool = False


def _validate_angles(angles: list[list[float]], pair_count: int, what: str) -> None:
    for i, row in enumerate(angles):
        if len(row) < pair_count:
            raise ValueError(f"{what}[{i}] 的角度数 {len(row)} 小于 pair_count={pair_count}")


def rebase_session(
    cache: KeyCache,
    view: SessionView,
    old_angles: list[list[float]],
    target_positions: list[int],
    new_angles: list[list[float]],
    target_version: int,
    tol: float = 1e-6,
    pair_count: int | None = None,
) -> RebaseResult:
    """把 ``view`` 的键缓存从旧角度表换基到目标角度表。

    参数
    ----
    cache:            分页键缓存（物理行只追加、不改写）。
    view:             会话当前的引用表与版本。
    old_angles:       每个逻辑位置最初旋转时使用的角度表，
                      ``old_angles[i][p]`` 是位置 i 第 p 对通道的旧角度。
    target_positions: 目标位置映射，逻辑位置 i 映射到 ``new_angles`` 的
                      第 ``target_positions[i]`` 行。
    new_angles:       目标角度表（按目标位置索引）。
    target_version:   目标缩放表版本号；``view.version`` 已等于它时直接跳过。
    tol:              浮点误差容忍。某位置所有通道对的差角绝对值均 <= tol 时，
                      认为新旧坐标一致，直接复用旧物理行，不产生改写。
    pair_count:       参与旋转的通道对数；默认按首行维度的一半（向下取整）。
                      其余通道不参与旋转，原样保留。

    返回
    ----
    RebaseResult: 新引用表（版本已更新）、实际改写的行、复用的位置、是否跳过。
    """
    if tol < 0:
        raise ValueError("tol 必须 >= 0")

    n = len(view.refs)
    if view.version == target_version:
        # 幂等：重复切换到同一版本不会再次旋转。
        return RebaseResult(view=view, shared=list(range(n)), skipped=True)

    if len(old_angles) != n:
        raise ValueError(f"old_angles 长度 {len(old_angles)} 与引用表长度 {n} 不一致")
    if len(target_positions) != n:
        raise ValueError(f"target_positions 长度 {len(target_positions)} 与引用表长度 {n} 不一致")

    if pair_count is None:
        pair_count = len(cache.read_row(view.refs[0])) // 2 if n else 0
    if pair_count < 0:
        raise ValueError("pair_count 必须 >= 0")
    _validate_angles(old_angles, pair_count, "old_angles")
    _validate_angles(new_angles, pair_count, "new_angles")

    new_refs: list[RowRef] = []
    rewritten: list[RewrittenRow] = []
    shared: list[int] = []

    for i, ref in enumerate(view.refs):
        target = target_positions[i]
        if not 0 <= target < len(new_angles):
            raise ValueError(f"逻辑位置 {i} 的目标位置 {target} 超出 new_angles 范围")
        deltas = [new_angles[target][p] - old_angles[i][p] for p in range(pair_count)]

        if all(abs(d) <= tol for d in deltas):
            # 新旧坐标在浮点误差内一致：复用旧物理行，不改写。
            new_refs.append(ref)
            shared.append(i)
            continue

        row = cache.read_row(ref)
        if len(row) < 2 * pair_count:
            raise ValueError(f"行维度 {len(row)} 小于 2*pair_count={2 * pair_count}")
        new_row = list(row)  # 未参与旋转的通道原样保留
        for p, delta in enumerate(deltas):
            c = math.cos(delta)
            s = math.sin(delta)
            x0 = row[2 * p]
            x1 = row[2 * p + 1]
            new_row[2 * p] = x0 * c - x1 * s
            new_row[2 * p + 1] = x0 * s + x1 * c
        new_ref = cache.append_row(new_row)  # 写时复制：旧行保持不变
        new_refs.append(new_ref)
        rewritten.append(RewrittenRow(logical_index=i, old_ref=ref, new_ref=new_ref))

    new_view = SessionView(session_id=view.session_id, refs=new_refs, version=target_version)
    return RebaseResult(view=new_view, rewritten=rewritten, shared=shared, skipped=False)


# ---------------------------------------------------------------------------
# 校验辅助：从原始未旋转键重算，并与换基结果做点积对照。
# ---------------------------------------------------------------------------


def rotate_key(raw_key: list[float], angles: list[float], pair_count: int | None = None) -> list[float]:
    """对原始未旋转键按角度表施加 RoPE 旋转（未参与通道原样保留）。"""
    if pair_count is None:
        pair_count = len(raw_key) // 2
    if len(angles) < pair_count:
        raise ValueError("角度数小于 pair_count")
    out = list(raw_key)
    for p in range(pair_count):
        c = math.cos(angles[p])
        s = math.sin(angles[p])
        x0 = raw_key[2 * p]
        x1 = raw_key[2 * p + 1]
        out[2 * p] = x0 * c - x1 * s
        out[2 * p + 1] = x0 * s + x1 * c
    return out


def dot(a: list[float], b: list[float]) -> float:
    """两个等长向量的点积。"""
    if len(a) != len(b):
        raise ValueError("向量长度不一致")
    return math.fsum(x * y for x, y in zip(a, b))


def max_abs_diff(a: list[float], b: list[float]) -> float:
    """两个等长向量对应元素绝对差的最大值。"""
    if len(a) != len(b):
        raise ValueError("向量长度不一致")
    return max((abs(x - y) for x, y in zip(a, b)), default=0.0)


def max_score_error(
    cache: KeyCache,
    view: SessionView,
    raw_keys: list[list[float]],
    target_positions: list[int],
    new_angles: list[list[float]],
    query: list[float],
    pair_count: int | None = None,
) -> float:
    """查询向量点积对照：换基后的键 vs 从原始未旋转键重算的键。

    对 ``view`` 的每个逻辑位置，分别用换基后的缓存行和
    ``rotate_key(raw_key, new_angles[target])`` 重算行与 ``query`` 做点积，
    返回两边分数绝对差的最大值。调用方据此与浮点误差容忍比较。
    """
    if len(raw_keys) != len(view.refs) or len(target_positions) != len(view.refs):
        raise ValueError("raw_keys / target_positions 长度与引用表不一致")
    worst = 0.0
    for i, ref in enumerate(view.refs):
        rebased = cache.read_row(ref)
        fresh = rotate_key(raw_keys[i], new_angles[target_positions[i]], pair_count)
        err = abs(dot(query, rebased) - dot(query, fresh))
        worst = max(worst, err)
    return worst
