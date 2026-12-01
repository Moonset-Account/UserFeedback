"""最多八片碎片的枚举求解器。

策略：
1. 固定第一片（片号最小者）的每一种不同朝向在原点起步，覆盖整体
   旋转/平移自由度；整体运动等价解最后再用规范化指纹去重。
2. DFS 每次从已有布局的暴露边段（frontier）中取最小的一段，尝试把
   每片未放置碎片的每种朝向贴到该边段上；新格子不得与已有格子重叠，
   重合边段的齿形不得出现非空冲突，重合点的横线 label 必须一致。
3. 每片碎片天然通过贴边接入，最终只接受所有碎片四连通的布局。
4. 叶节点按“匹配齿数最大、无法解释横线最少”排序，保留全部最优解，
   再判定指定接缝在最优解集合中是必然、可选还是被排除。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Sequence

from .geometry import (
    LayoutWitness,
    OrientedPiece,
    PlacedPiece,
    Segment,
    all_orientations,
    canonical_layout_key,
)
from .geometry import _global_rotate, _rebase_layout
from .model import Piece

MAX_PIECES = 8


class SeamStatus(str, Enum):
    """指定接缝在全部最优拼法中的地位。"""

    MANDATORY = "mandatory"   # 每个最优解都包含
    OPTIONAL = "optional"     # 部分最优解包含
    EXCLUDED = "excluded"     # 没有任何最优解包含


@dataclass(frozen=True, slots=True)
class SolutionResult:
    """求解结果。"""

    feasible: bool
    matched_teeth: int
    unexplained_markers: int
    witness_count: int
    witnesses: tuple[LayoutWitness, ...]
    seam_statuses: Mapping[tuple[str, str], str]
    states_explored: int

    def witness(self) -> Optional[LayoutWitness]:
        """返回第一个（确定性顺序的）最优见证，无解时为 None。"""
        return self.witnesses[0] if self.witnesses else None


@dataclass(slots=True)
class _Node:
    placed: dict[str, PlacedPiece]
    occupied: set[tuple[int, int]]
    # 单位边段键 -> {所属片号: Segment}，同一条接缝保留双方 Segment。
    seg_map: dict[
        tuple[tuple[int, int], tuple[int, int]],
        dict[str, Segment],
    ]
    # 世界点 -> label -> 来源片号集合
    marker_map: dict[tuple[int, int], dict[object, set[str]]]
    states_explored: int = 0


def _build_variants(pieces: Sequence[Piece]
                    ) -> dict[str, tuple[OrientedPiece, ...]]:
    return {piece.piece_id: all_orientations(piece) for piece in pieces}


def _root_node(variant: OrientedPiece) -> _Node:
    placed = PlacedPiece.place(variant, (0, 0))
    seg_map = {
        seg.edge_key: {variant.piece_id: seg} for seg in placed.segments
    }
    marker_map: dict[tuple[int, int], dict[object, set[str]]] = {}
    for seg in placed.segments:
        for point, label in seg.markers:
            marker_map.setdefault(point, {}).setdefault(label, set()).add(
                variant.piece_id)
    return _Node(
        placed={variant.piece_id: placed},
        occupied=set(placed.cells),
        seg_map=seg_map,
        marker_map=marker_map,
    )


def _translation_for(variant: OrientedPiece,
                     source: Segment,
                     target_key: tuple[tuple[int, int], tuple[int, int]]
                     ) -> Optional[tuple[int, int]]:
    """让 source 边段与世界 target_key 完全重合所需的平移量。

    边段键已按端点字典序归一，但同一起点可能同时存在水平边与竖直边，
    因此必须两个端点都对齐；方向不一致时返回 None，由调用方跳过。
    """
    shift_p = (target_key[0][0] - source.p[0],
               target_key[0][1] - source.p[1])
    shift_q = (target_key[1][0] - source.q[0],
               target_key[1][1] - source.q[1])
    if shift_p != shift_q:
        return None
    return shift_p


def _try_place(node: _Node,
               variant: OrientedPiece,
               translation: tuple[int, int]) -> Optional[PlacedPiece]:
    candidate = PlacedPiece.place(variant, translation)
    # 1. 格子互不重叠
    if any(cell in node.occupied for cell in candidate.cells):
        return None
    # 2. 重合边段齿形检查：与该键下所有其他属主的非空齿逐一比较。
    for seg in candidate.segments:
        owners = node.seg_map.get(seg.edge_key)
        if not owners:
            continue
        for owner_id, other in owners.items():
            if owner_id == variant.piece_id:
                continue
            if seg.tooth is not None and other.tooth is not None \
                    and seg.tooth != other.tooth:
                return None
    # 3. 横线 label 冲突检查：同一世界点上只允许出现同一种横线 label。
    for seg in candidate.segments:
        for point, label in seg.markers:
            existing = node.marker_map.get(point)
            if existing and label not in existing:
                return None
    return candidate


def _commit(node: _Node, candidate: PlacedPiece) -> None:
    piece_id = candidate.piece_id
    node.placed[piece_id] = candidate
    node.occupied.update(candidate.cells)
    for seg in candidate.segments:
        node.seg_map.setdefault(seg.edge_key, {})[piece_id] = seg
        for point, label in seg.markers:
            node.marker_map.setdefault(point, {}).setdefault(
                label, set()).add(piece_id)


def _rollback(node: _Node, candidate: PlacedPiece) -> None:
    piece_id = candidate.piece_id
    del node.placed[piece_id]
    for cell in candidate.cells:
        node.occupied.discard(cell)
    for seg in candidate.segments:
        key = seg.edge_key
        owners = node.seg_map.get(key)
        if owners is not None and piece_id in owners:
            del owners[piece_id]
            if not owners:
                del node.seg_map[key]
        for point, label in seg.markers:
            labels = node.marker_map.get(point)
            if not labels:
                continue
            owners = labels.get(label)
            if owners:
                owners.discard(piece_id)
                if not owners:
                    del labels[label]
            if labels:
                continue
            node.marker_map.pop(point, None)


def _frontier_keys(node: _Node) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """可接入新碎片的边段：一侧格子已占用、另一侧为空。

    两侧都空意味着只在格点上角接触，不允许沿它生长；两侧都被占用
    则该边段已经是接缝或同片内部边。
    """
    out = []
    for key in sorted(node.seg_map):
        cell_left, cell_right = _adjacent_cells(key)
        left_used = cell_left in node.occupied
        right_used = cell_right in node.occupied
        if left_used == right_used:
            continue
        out.append(key)
    return out


def _adjacent_cells(
    key: tuple[tuple[int, int], tuple[int, int]]
) -> tuple[tuple[int, int], tuple[int, int]]:
    """返回单位边段两侧的两个格子坐标。"""
    (ax, ay), (bx, by) = key
    if ax == bx:  # 竖直边
        return (ax - 1, ay), (ax, ay)
    return (ax, ay - 1), (ax, ay)  # 水平边


def _group_seams(node: _Node
                 ) -> tuple[
                     tuple[tuple[tuple[str, str],
                                 tuple[tuple[tuple[int, int],
                                             tuple[int, int]], ...]], ...],
                     int,
                     int,
                 ]:
    """把两片共有的重合边段聚合成接缝，并统计双目标得分。

    只有边段两侧格子分属不同碎片且都被占用时才算真正接缝；
    仅在格点上的角接触不计入。
    """
    edge_owners: dict[tuple[tuple[int, int], tuple[int, int]], list[str]] = {}
    edge_segments: dict[tuple[tuple[int, int], tuple[int, int]], list[Segment]] = {}
    for piece_id, placed in node.placed.items():
        for seg in placed.segments:
            edge_owners.setdefault(seg.edge_key, []).append(piece_id)
            edge_segments.setdefault(seg.edge_key, []).append(seg)

    contacts: dict[tuple[str, str],
                   list[tuple[tuple[int, int], tuple[int, int]]]] = {}
    matched_teeth = 0
    cell_owner = {cell: pid for pid, placed in node.placed.items()
                  for cell in placed.cells}
    for key, owners in edge_owners.items():
        cell_left, cell_right = _adjacent_cells(key)
        owner_left = cell_owner.get(cell_left)
        owner_right = cell_owner.get(cell_right)
        if owner_left is None or owner_right is None:
            continue  # 外侧是布局外部，或仅角接触
        if owner_left == owner_right:
            continue  # 同片内部凹口的对边
        pair = tuple(sorted((owner_left, owner_right)))
        contacts.setdefault(pair, []).append(key)
        teeth = [seg.tooth for seg in edge_segments[key]]
        # 缺齿 None 为通配；至少一侧有齿且未冲突的位置计入匹配齿数。
        if any(tooth is not None for tooth in teeth):
            matched_teeth += 1

    seams = tuple(
        (tuple(pair), tuple(sorted(keys)))
        for pair, keys in sorted(contacts.items())
    )

    # marker_map: 世界点 -> label -> 来源片号集合；单来源即无法解释。
    unexplained = sum(
        1
        for labels in node.marker_map.values()
        for owners in labels.values()
        if len(owners) < 2
    )
    return seams, matched_teeth, unexplained


def _connected(node: _Node) -> bool:
    """所有碎片经边接触（非角接触）构成一个连通整体。"""
    if not node.placed:
        return False
    adj: dict[str, set[str]] = {pid: set() for pid in node.placed}
    cell_owner = {cell: pid for pid, placed in node.placed.items()
                  for cell in placed.cells}
    for (x, y), pid in cell_owner.items():
        for nx, ny in ((x + 1, y), (x, y + 1)):
            other = cell_owner.get((nx, ny))
            if other is not None and other != pid:
                adj[pid].add(other)
                adj[other].add(pid)
    start = next(iter(adj))
    seen = {start}
    stack = [start]
    while stack:
        cur = stack.pop()
        for nxt in adj[cur]:
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return len(seen) == len(adj)


def _partial_key(node: _Node, remaining: frozenset[str]) -> tuple:
    """部分布局的剪枝指纹。

    必须同时包含已摆放部分的规范化几何和尚未摆放的片号集合；
    否则不同放置阶段（同一已摆放前缀、不同剩余集合）会被错误合并。
    """
    layout = tuple(sorted(node.placed.values(), key=lambda p: p.piece_id))
    return canonical_layout_key(layout), tuple(sorted(remaining))


def _normalized_frame(node: _Node
                      ) -> tuple[int, tuple[int, int]]:
    """求把当前部分布局变到 canonical 形式所用的旋转 r 与平移量。

    与 :func:`canonical_layout_key` 选用同一字典序最小旋转，因此目标边
    经该 (r, shift) 变换后的坐标与整体运动等价类一一对应。
    """
    placed_list = list(node.placed.values())
    best_key = None
    best_transform = (0, (0, 0))
    for r in range(4):
        rotated = [_global_rotate(p, r) for p in placed_list]
        all_pts = [pt for p in rotated for pt in p.cells]
        min_x = min(x for x, _ in all_pts)
        min_y = min(y for _, y in all_pts)
        rebased = _rebase_layout(rotated)
        key = tuple(
            (
                p.piece_id,
                p.cells,
                tuple(
                    sorted(
                        (seg.p, seg.q, seg.tooth,
                         tuple(sorted(seg.markers,
                                      key=lambda m: (m[0], str(m[1])))))
                        for seg in p.segments
                    )
                ),
            )
            for p in sorted(rebased, key=lambda p: p.piece_id)
        )
        if best_key is None or key < best_key:
            best_key = key
            best_transform = (r, (-min_x, -min_y))
    return best_transform


def _target_fingerprint(
    frame: tuple[int, tuple[int, int]],
    target: tuple[tuple[int, int], tuple[int, int]],
) -> tuple:
    """目标边在当前布局规范化坐标系下的指纹。"""
    r, shift = frame

    def xform(pt: tuple[int, int]) -> tuple[int, int]:
        x, y = pt
        r_mod = r % 4
        if r_mod == 0:
            rx, ry = x, y
        elif r_mod == 1:
            rx, ry = -y, x
        elif r_mod == 2:
            rx, ry = -x, -y
        else:
            rx, ry = y, -x
        return rx + shift[0], ry + shift[1]

    p, q = target
    return tuple(sorted((xform(p), xform(q))))


def solve(pieces: Sequence[Piece],
          *,
          query_seams: Optional[Sequence[tuple[str, str]]] = None
          ) -> SolutionResult:
    """枚举拼合并返回全部最优布局见证。

    Args:
        pieces: 1..8 片碎片，片号必须唯一。
        query_seams: 需要判定地位的接缝（无序片号对）；缺省判定所有
            输入片号两两组合。

    Returns:
        :class:`SolutionResult`；不存在连通且不重叠的拼法时
        ``feasible=False``。
    """
    if not pieces:
        raise ValueError("至少需要一片碎片")
    if len(pieces) > MAX_PIECES:
        raise ValueError(f"最多支持 {MAX_PIECES} 片，收到 {len(pieces)} 片")
    ids = [piece.piece_id for piece in pieces]
    if len(set(ids)) != len(ids):
        raise ValueError("片号必须唯一")
    pieces = sorted(pieces, key=lambda p: p.piece_id)
    all_ids = {piece.piece_id for piece in pieces}
    variants_by_id = _build_variants(pieces)
    root_id = pieces[0].piece_id

    if query_seams is None:
        query_seams = tuple(
            (a, b)
            for i, a in enumerate(ids)
            for b in ids[i + 1:]
        )
    norm_queries = {tuple(sorted(pair)) for pair in query_seams}
    for pair in norm_queries:
        if pair[0] not in all_ids or pair[1] not in all_ids:
            raise ValueError(f"查询接缝包含未知片号: {pair}")

    best: Optional[tuple[int, int]] = None
    best_witnesses: dict[tuple, LayoutWitness] = {}
    states = 0

    def dfs(node: _Node, remaining: frozenset[str],
            memo: set[tuple]) -> None:
        nonlocal best, states
        states += 1
        if not remaining:
            if not _connected(node):
                return
            seams, matched, unexplained = _group_seams(node)
            score = (matched, -unexplained)
            witness = LayoutWitness(
                pieces=tuple(sorted(node.placed.values(),
                                    key=lambda p: p.piece_id)),
                seams=seams,
                matched_teeth=matched,
                unexplained_markers=unexplained,
            )
            key = witness.canonical_key()
            if key in best_witnesses:
                return
            if best is None or score > best:
                best = score
                best_witnesses.clear()
                best_witnesses[key] = witness
            elif score == best:
                best_witnesses[key] = witness
            return

        state_key = _partial_key(node, remaining)
        if state_key in memo:
            return
        memo.add(state_key)

        frontier = _frontier_keys(node)
        if not frontier:
            return
        # 不能只挑一条 frontier 边生长：某些闭合布局只能从另一条边接入。
        # 同一部分布局下，对整体旋转等价的目标边做指纹去重，控制分支数。
        frame = _normalized_frame(node)
        tried_targets: set[tuple] = set()
        for target in frontier:
            target_key = _target_fingerprint(frame, target)
            if target_key in tried_targets:
                continue
            tried_targets.add(target_key)
            for piece in pieces:
                pid = piece.piece_id
                if pid in node.placed:
                    continue
                for variant in variants_by_id[pid]:
                    for source in variant.segments:
                        translation = _translation_for(variant, source, target)
                        if translation is None:
                            continue
                        candidate = _try_place(node, variant, translation)
                        if candidate is None:
                            continue
                        _commit(node, candidate)
                        dfs(node, remaining - {pid}, memo)
                        _rollback(node, candidate)

    # 整体旋转/平移属于假多解：根片每一种翻面只保留 rotation=0 的一个
    # 朝向即可，其余三个整体旋转在叶节点由 canonical_layout_key 回收；
    # 翻面不是整体运动，两种翻面都必须枚举。all_orientations 按
    # (flipped, rotation) 顺序保留首次签名，rotation 0 必在每组首位。
    root_runs = [
        variant for variant in variants_by_id[root_id]
        if variant.rotation == 0
    ]
    if not root_runs:  # 理论不可达，保留显式防御。
        root_runs = list(variants_by_id[root_id])[:1]
    for variant in root_runs:
        # 每个根朝向独立剪枝；跨根的等价布局由叶节点 canonical_key 去重。
        dfs(_root_node(variant), frozenset(all_ids - {root_id}), set())

    if best is None:
        return SolutionResult(
            feasible=False,
            matched_teeth=0,
            unexplained_markers=0,
            witness_count=0,
            witnesses=(),
            seam_statuses={},
            states_explored=states,
        )

    ordered = tuple(sorted(
        best_witnesses.values(),
        key=lambda w: tuple(p.piece_id for p in w.pieces),
    ))
    seam_present: dict[tuple[str, str], bool] = {}
    for pair in norm_queries:
        present = any(
            tuple(seam_pair) == pair
            for witness in ordered
            for seam_pair, _edges in witness.seams
        )
        absent = any(
            all(tuple(seam_pair) != pair for seam_pair, _ in witness.seams)
            for witness in ordered
        )
        if present and absent:
            status = SeamStatus.OPTIONAL
        elif present:
            status = SeamStatus.MANDATORY
        else:
            status = SeamStatus.EXCLUDED
        seam_present[pair] = status.value

    return SolutionResult(
        feasible=True,
        matched_teeth=best[0],
        unexplained_markers=-best[1],
        witness_count=len(ordered),
        witnesses=ordered,
        seam_statuses=seam_present,
        states_explored=states,
    )


def classify_seam(result: SolutionResult,
                  piece_a: str,
                  piece_b: str) -> SeamStatus:
    """从求解结果中读取指定接缝的地位。"""
    if not result.feasible:
        raise ValueError("无可行拼法，无法判定接缝地位")
    key = tuple(sorted((piece_a, piece_b)))
    raw = result.seam_statuses.get(key)
    if raw is None:
        raise KeyError(f"未查询接缝: {key}")
    return SeamStatus(raw)
