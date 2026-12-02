"""矩形并集查询的四叉前缀扫描规划器。

流程
----
1. 把矩形并集与每个**非空键段**分别沿四叉树求交，得到一批必须被扫描
   覆盖的完整四叉单元（required units）。坐标位宽可以很大，但目录稀疏，
   递归在与键段不相交或与矩形不相交的单元处立即剪枝，不逐键枚举。
2. 由这些单元及其祖先构成候选四叉树。
3. 在树上做动态规划：每个节点要么整体选中（一个启动前缀），要么下放给
   子节点组合。DP 状态的掩码是**命中键段集合**而非物理页集合——同一物理
   页上的不同键段必须可区分（整扫父单元会碰到余量段，细分子前缀不会）。
4. 根节点把段集合映射到物理页集合计费：同一物理页被任意多个前缀/窗口
   命中都只收一次读页费，再加每个启动前缀的固定开销。
5. 优化目标按字典序：总费用最少 -> 误扫键数最少 -> 前缀更少 -> 前缀序列
   字典序最小（最后一条仅用于输出确定性）。
"""

from __future__ import annotations

from dataclasses import dataclass

from .catalog import (
    Catalog,
    Segment,
    build_catalog,
    merge_intervals,
    overlap_length,
)
from .geometry import (
    CONTAINED,
    DISJOINT,
    Rectangle,
    cell_relation,
    validate_rectangles,
)
from .morton import Cell, cell_at, child_cells

# 单个 (前缀数, 段掩码) 状态保留的等价回溯项上限，控制极端组合规模；
# 12 页的小目录下正常场景远达不到该上限。
_BACK_LIMIT = 256


@dataclass(frozen=True)
class PlannedPrefix:
    """计划中的一个扫描前缀。"""

    level: int
    prefix: int
    lo: int
    hi: int
    touched_pages: tuple[int, ...]
    possible_keys: int
    filtered_keys: int


@dataclass(frozen=True)
class Plan:
    """规划结果。"""

    feasible: bool
    prefixes: tuple[PlannedPrefix, ...] = ()
    pages: tuple[int, ...] = ()
    required_keys: int = 0
    possible_keys: int = 0
    filtered_keys: int = 0
    page_cost: int = 0
    launch_cost: int = 0
    total_cost: int = 0
    reason: str = ""


# --------------------------------------------------------------------------- #
# 矩形键计数（受一维键区间裁剪）
# --------------------------------------------------------------------------- #
def _count_rect_in_interval(
    bits: int,
    cell: Cell,
    rectangles: list[Rectangle],
    lo: int,
    hi: int,
) -> int:
    """统计 cell 内、键落在 [lo, hi] 且属于矩形并集的坐标点数。"""
    if cell.hi < lo or cell.lo > hi:
        return 0
    relation = cell_relation(bits, cell, rectangles)
    if relation == DISJOINT:
        return 0
    if cell.level == bits:
        return 1
    inside_interval = lo <= cell.lo and cell.hi <= hi
    if inside_interval and relation == CONTAINED:
        return cell.span
    total = 0
    for child in child_cells(bits, cell):
        total += _count_rect_in_interval(bits, child, rectangles, lo, hi)
    return total


def _count_required_keys(
    bits: int, rectangles: list[Rectangle], catalog: Catalog
) -> int:
    """段内任意可能存在且落在矩形中的键的总数（去重后）。"""
    root = cell_at(bits, 0, 0)
    intervals = merge_intervals([(s.lo, s.hi) for s in catalog.segments])
    return sum(
        _count_rect_in_interval(bits, root, rectangles, lo, hi)
        for lo, hi in intervals
    )


# --------------------------------------------------------------------------- #
# 必须覆盖的四叉单元
# --------------------------------------------------------------------------- #
def _required_units_for_segment(
    bits: int,
    cell: Cell,
    rectangles: list[Rectangle],
    segment: Segment,
    out: dict[tuple[int, int], Cell],
) -> None:
    if overlap_length(segment.lo, segment.hi, cell.lo, cell.hi) == 0:
        return
    relation = cell_relation(bits, cell, rectangles)
    if relation == DISJOINT:
        return
    if relation == CONTAINED:
        out[(cell.level, cell.prefix)] = cell
        return
    if cell.level == bits:
        # 叶子是单个坐标点，能走到这里说明它在矩形内且在段内。
        out[(cell.level, cell.prefix)] = cell
        return
    for child in child_cells(bits, cell):
        _required_units_for_segment(
            bits, child, rectangles, segment, out
        )


# --------------------------------------------------------------------------- #
# 候选四叉树节点
# --------------------------------------------------------------------------- #
class _Node:
    """候选四叉树上的一个单元节点。

    DP 状态的掩码是**段命中集合**（每个键段一个比特），而不是物理页集合：
    同一物理页上的不同键段必须能被区分——整扫父单元会碰到该页落在余量区
    的段，而只扫细分子前缀则不会。最终费用在根节点处把段集合映射到页
    集合，天然实现“同页多窗口只收一次读页费”。
    """

    def __init__(self, bits: int, cell: Cell, rectangles, catalog: Catalog):
        self.bits = bits
        self.cell = cell
        self.rectangles = rectangles
        self.catalog = catalog
        self.children: list[_Node] = []

        seg_intervals: list[tuple[int, int]] = []
        self.hit_segments: list[int] = []
        for idx, seg in enumerate(catalog.segments):
            n = overlap_length(seg.lo, seg.hi, cell.lo, cell.hi)
            if n:
                self.hit_segments.append(idx)
                seg_intervals.append(
                    (max(seg.lo, cell.lo), min(seg.hi, cell.hi))
                )
        # 段区间可能重叠（同页或不同页），键数必须按并集统计，不能重复。
        merged = merge_intervals(seg_intervals)
        self.possible_keys = sum(hi - lo + 1 for lo, hi in merged)
        in_rect = sum(
            _count_rect_in_interval(bits, cell, rectangles, lo, hi)
            for lo, hi in merged
        )
        # 误扫：段内被读到、但还原坐标后不在矩形并集中的键。
        self.filter_keys = self.possible_keys - in_rect
        # 本节点整体作为扫描前缀时命中的段集合（保留重复段以区分费用来源）。
        self.seg_mask = 0
        for idx in self.hit_segments:
            self.seg_mask |= 1 << idx

        # states[j][seg_mask] = 最小误扫键数
        self.states: dict[int, dict[int, int]] = {}
        # backs[j][seg_mask] = 达到该最小值的回溯项列表
        self.backs: dict[int, dict[int, list]] = {}
        self._solved = False

    def solve(self, k_max: int) -> None:
        if self._solved:
            return
        for child in self.children:
            child.solve(k_max)

        states: dict[int, dict[int, int]] = {}
        backs: dict[int, dict[int, list]] = {}

        def put(j: int, mask: int, fcount: int, back) -> None:
            if j > k_max:
                return
            bucket = states.setdefault(j, {})
            back_bucket = backs.setdefault(j, {})
            if mask not in bucket or fcount < bucket[mask]:
                bucket[mask] = fcount
                back_bucket[mask] = [back]
            elif fcount == bucket[mask] and len(back_bucket[mask]) < _BACK_LIMIT:
                back_bucket[mask].append(back)

        # 选项 A：本节点整体作为一个扫描前缀（根层 0 表示全键域扫描）。
        put(1, self.seg_mask, self.filter_keys, ("pick",))

        # 选项 B：不整体扫描本节点，由子节点的方案组合。
        if self.children:
            # combined[j][seg_mask] = (最小误扫, 回溯项列表)。
            # 每处理完一个兄弟就按 (j, 段掩码) 归约到最小误扫是安全的：
            # 后续兄弟只做段掩码 OR 与误扫相加，同一 (j, 掩码) 下误扫更大
            # 的路径在任何未来组合中都不可能反超（页费只取决于段掩码）。
            combined: dict[int, dict[int, tuple[int, list]]] = {
                0: {0: (0, [[]])}
            }
            for child in self.children:
                nxt: dict[int, dict[int, tuple[int, list]]] = {}
                for j0, masks0 in combined.items():
                    for mask0, (f0, backs0) in masks0.items():
                        for jc, masksc in child.states.items():
                            j = j0 + jc
                            if j > k_max:
                                continue
                            for maskc, fc in masksc.items():
                                mask = mask0 | maskc
                                fcount = f0 + fc
                                entries = [
                                    b + [(child, jc, maskc)] for b in backs0
                                ]
                                bucket = nxt.setdefault(j, {})
                                if mask not in bucket:
                                    bucket[mask] = (
                                        fcount, entries[:_BACK_LIMIT]
                                    )
                                elif fcount < bucket[mask][0]:
                                    bucket[mask] = (
                                        fcount, entries[:_BACK_LIMIT]
                                    )
                                elif fcount == bucket[mask][0]:
                                    old = bucket[mask][1]
                                    if len(old) < _BACK_LIMIT:
                                        old.extend(entries)
                combined = nxt
            for j, masks in combined.items():
                for mask, (fcount, entries) in masks.items():
                    for entry in entries:
                        put(j, mask, fcount, ("merge", tuple(entry)))

        # 同前缀数下的支配剪枝：段掩码 A 是 B 的真子集且误扫严格更小时，
        # B 不可能更优（命中段更多 -> 页费只增不减，误扫还更多）。
        for j in list(states.keys()):
            bucket = states[j]
            dominated: set[int] = set()
            masks = list(bucket)
            for b in masks:
                for a in masks:
                    if a != b and (a & b) == a and bucket[a] < bucket[b]:
                        dominated.add(b)
                        break
            for mask in dominated:
                del bucket[mask]
                del backs[j][mask]

        self.states = states
        self.backs = backs
        self._solved = True


def _build_tree(
    bits: int,
    units: dict[tuple[int, int], Cell],
    rectangles: list[Rectangle],
    catalog: Catalog,
) -> _Node:
    nodes: dict[tuple[int, int], _Node] = {}
    for level, prefix in units:
        for d in range(level, -1, -1):
            anc_prefix = prefix >> (2 * (level - d))
            key = (d, anc_prefix)
            if key not in nodes:
                nodes[key] = _Node(
                    bits, cell_at(bits, d, anc_prefix), rectangles, catalog
                )
    root = nodes[(0, 0)]
    # 按扫描顺序（键区间起点）挂接父子关系。
    for (level, prefix), node in nodes.items():
        if level == 0:
            continue
        parent_key = (level - 1, prefix >> 2)
        nodes[parent_key].children.append(node)
    for node in nodes.values():
        node.children.sort(key=lambda n: n.cell.lo)
    return root


def _best_signature(node: _Node, j: int, mask: int) -> tuple[tuple[int, int], ...]:
    """取 (j, mask) 目标下字典序最小的前缀序列；直接随回溯携带子节点引用。"""
    options: list[tuple[tuple[int, int], ...]] = []
    for back in node.backs[j][mask]:
        if back[0] == "pick":
            options.append(((node.cell.level, node.cell.prefix),))
            continue
        parts: list[tuple[int, int]] = []
        for child, jc, maskc in back[1]:
            parts.extend(_best_signature(child, jc, maskc))
        options.append(tuple(parts))
    return min(options)


# --------------------------------------------------------------------------- #
# 公开入口
# --------------------------------------------------------------------------- #
def plan_rectangle_union(
    bits: int,
    rectangles: list[Rectangle],
    segments: list[Segment],
    max_prefixes: int,
    launch_cost: int,
) -> Plan:
    """为矩形并集查询规划四叉前缀扫描。

    Args:
        bits: 每个坐标的位宽 B（1..64），一维键宽为 2B。
        rectangles: 目标矩形并集（半开整数矩形）。
        segments: 快照目录列出的非空键段。
        max_prefixes: 计划允许的前缀数量上限 K（>=1）。
        launch_cost: 每个启动前缀的固定开销。

    Returns:
        Plan；不可行时 ``feasible=False`` 并在 reason 中说明。
    """
    if not (1 <= bits <= 64):
        raise ValueError("bits 必须在 1..64 之间")
    if max_prefixes < 1:
        raise ValueError("max_prefixes 必须 >= 1")
    if launch_cost < 0:
        raise ValueError("launch_cost 不能为负")
    validate_rectangles(bits, rectangles)
    catalog = build_catalog(segments)

    root_cell = cell_at(bits, 0, 0)
    if not rectangles or all(r.area == 0 for r in rectangles) or not segments:
        return Plan(feasible=True, reason="空查询：无需扫描")

    required = _count_required_keys(bits, rectangles, catalog)
    if required == 0:
        return Plan(
            feasible=True, required_keys=0, reason="段内没有键落在矩形中"
        )

    units: dict[tuple[int, int], Cell] = {}
    for seg in catalog.segments:
        _required_units_for_segment(
            bits, root_cell, rectangles, seg, units
        )

    root = _build_tree(bits, units, rectangles, catalog)
    root.solve(max_prefixes)

    # 段掩码 -> 物理页掩码：只要某页上任意一段被命中，该页就要收费。
    # 注意 catalog.segments 已按键序重排，必须按目录内的实际段下标映射。
    seg_to_page = [
        catalog.pages.index(seg.page) for seg in catalog.segments
    ]
    page_mask_of = [0] * (1 << len(catalog.segments))
    fee_of_page_mask = [0] * (1 << catalog.page_count)
    for pm in range(1, len(fee_of_page_mask)):
        fee = 0
        for idx, page in enumerate(catalog.pages):
            if pm & (1 << idx):
                fee += catalog.page_fee[page]
        fee_of_page_mask[pm] = fee
    for sm in range(1, len(page_mask_of)):
        pm = 0
        for sidx in range(len(catalog.segments)):
            if sm & (1 << sidx):
                pm |= 1 << seg_to_page[sidx]
        page_mask_of[sm] = pm

    best = None  # (total_cost, filtered, j, seg_mask, signature)
    for j, masks in root.states.items():
        if j > max_prefixes:
            continue
        for seg_mask, fcount in masks.items():
            page_mask = page_mask_of[seg_mask]
            total = fee_of_page_mask[page_mask] + j * launch_cost
            signature = _best_signature(root, j, seg_mask)
            candidate = (total, fcount, j, seg_mask, signature)
            if best is None or candidate < best:
                best = candidate

    if best is None:
        return Plan(
            feasible=False,
            required_keys=required,
            reason=f"前缀上限 {max_prefixes} 不足以覆盖全部必须键",
        )

    total_cost, filtered, j, seg_mask, signature = best
    page_mask = page_mask_of[seg_mask]
    prefixes: list[PlannedPrefix] = []
    possible_total = 0
    filtered_total = 0
    node_index = _index_tree(root)
    for level, prefix in signature:
        node = node_index[(level, prefix)]
        cell = node.cell
        node_page_mask = 0
        for sidx in node.hit_segments:
            node_page_mask |= 1 << seg_to_page[sidx]
        pages = tuple(
            catalog.pages[idx]
            for idx in range(catalog.page_count)
            if node_page_mask & (1 << idx)
        )
        possible_total += node.possible_keys
        filtered_total += node.filter_keys
        prefixes.append(
            PlannedPrefix(
                level=level,
                prefix=prefix,
                lo=cell.lo,
                hi=cell.hi,
                touched_pages=pages,
                possible_keys=node.possible_keys,
                filtered_keys=node.filter_keys,
            )
        )
    prefixes.sort(key=lambda p: p.lo)
    pages = tuple(
        catalog.pages[idx]
        for idx in range(catalog.page_count)
        if page_mask & (1 << idx)
    )
    page_cost = fee_of_page_mask[page_mask]
    return Plan(
        feasible=True,
        prefixes=tuple(prefixes),
        pages=pages,
        required_keys=required,
        possible_keys=possible_total,
        filtered_keys=filtered_total,
        page_cost=page_cost,
        launch_cost=j * launch_cost,
        total_cost=total_cost,
    )


def _index_tree(root: _Node) -> dict[tuple[int, int], _Node]:
    index: dict[tuple[int, int], _Node] = {}
    stack = [root]
    while stack:
        node = stack.pop()
        index[(node.cell.level, node.cell.prefix)] = node
        stack.extend(node.children)
    return index


def naive_segment_cost_estimate(
    plan: Plan, segments: list[Segment], launch_cost: int
) -> int:
    """只按每段独立估价（忽略同页合并记账）得到的费用，用于对照测试。

    每个被扫描碰到的键段都独立支付自己的 read_cost，再加上前缀启动开销。
    题面要求保留“这种估价会选错方案”的样例，见测试模块。
    """
    catalog = build_catalog(segments)
    touched_segments = 0
    for seg in catalog.segments:
        if any(
            overlap_length(seg.lo, seg.hi, p.lo, p.hi) > 0
            for p in plan.prefixes
        ):
            touched_segments += 1
    # 段费用按段累加，正是“只按每段估价”的错误口径。
    segment_fee = sum(
        seg.read_cost
        for seg in catalog.segments
        if any(
            overlap_length(seg.lo, seg.hi, p.lo, p.hi) > 0
            for p in plan.prefixes
        )
    )
    return segment_fee + len(plan.prefixes) * launch_cost
