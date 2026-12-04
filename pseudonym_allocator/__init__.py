"""假名分配库。

在固定位宽的设备地址之间建立一对一假名映射，并满足：

1. 任意两个源地址与对应目标地址的最长公共二进制前缀（LCP）长度完全相同
   —— 即保持按前缀分区的排查结构；
2. 目标地址不得命中任何禁用的目标前缀（禁用一整棵目标子树）；
3. 上次已公开的固定映射不能漂移，且必须与前缀关系相容；
4. 存在多个可行映射时，取源地址升序下目标值序列字典序最小的一组；
5. 不存在可用映射时，返回冲突所在的源前缀。

核心模型：把源地址集建成保留全部比特深度的二进制 Trie（单叉子节点
可在每一深度自由选择目标 0/1 侧，双叉节点允许左右两个源分支整体对调），
在目标完全二叉树中做保深度的结构嵌入；禁用前缀用一个小型确定型自动机
表示，配合记忆化可行性判定与字典序贪心构造完成分配。节点数仅随记录数
与位宽线性增长，32 位地址、少量实际记录时规模很小。

纯标准库实现，无需安装依赖。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

__all__ = [
    "Prefix",
    "AllocationResult",
    "Conflict",
    "ConflictReason",
    "allocate",
    "parse_prefix",
    "format_prefix",
    "lcp_length",
]


class ConflictReason:
    """冲突原因常量（防御性判断结果，非载荷）。"""

    FORBIDDEN_TARGET = "forbidden_target"
    """固定映射的目标落在禁用目标前缀内。"""

    DUPLICATE_TARGET = "duplicate_target"
    """固定映射中两个不同源地址被钉到同一目标地址。"""

    PINNED_LCP_MISMATCH = "pinned_lcp_mismatch"
    """固定映射对之间的目标 LCP 与源 LCP 不一致，前缀关系无法保持。"""

    STRUCTURAL_CONFLICT = "structural_conflict"
    """Trie 嵌入无可行子节点注入，通常是禁用子树导致容量不足。"""


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Prefix:
    """一个定长二进制前缀（高位对齐）。

    ``value`` 是高位对齐的前缀值，``length`` 是前缀长度（比特数）。
    例如 width=32 时 ``Prefix(0x0A000000, 8)`` 表示 ``1010/8``。
    """

    value: int
    length: int

    def bits(self) -> str:
        if self.length == 0:
            return ""
        return format(self.value, f"0{self.length}b")

    def __str__(self) -> str:
        return format_prefix(self)


@dataclass(frozen=True)
class Conflict:
    """无解时描述冲突所在的源前缀。"""

    source_prefix: Prefix
    reason: str
    detail: str = ""

    @property
    def depth(self) -> int:
        return self.source_prefix.length


@dataclass(frozen=True)
class AllocationResult:
    """分配结果。

    成功时 ``success`` 为真，``mapping`` 仅包含本次新增地址的假名；
    ``full_assignment`` 包含固定项与新增项在内的完整一对一映射。
    失败时 ``success`` 为假，``conflict`` 给出冲突源前缀与原因。
    """

    success: bool
    mapping: Dict[int, int] = field(default_factory=dict)
    full_assignment: Dict[int, int] = field(default_factory=dict)
    conflict: Optional[Conflict] = None

    def __bool__(self) -> bool:  # 方便 ``if result:`` 直接判断
        return self.success


# ---------------------------------------------------------------------------
# 归一化与小工具
# ---------------------------------------------------------------------------


def _as_int(x: Union[int, str], what: str) -> int:
    if isinstance(x, bool):  # bool 是 int 的子类，显式拒绝避免误用
        raise TypeError(f"{what} 必须是 int 或二进制字符串")
    if isinstance(x, int):
        return x
    if isinstance(x, str):
        s = x.strip()
        if not s or any(c not in "01" for c in s):
            raise ValueError(f"{what} 字符串必须只包含 0/1: {x!r}")
        return int(s, 2)
    raise TypeError(f"{what} 必须是 int 或二进制字符串")


def parse_prefix(prefix: Union[Prefix, Tuple[int, int], str], width: int) -> Prefix:
    """把多种前缀表示归一化为 :class:`Prefix`。

    支持：

    * :class:`Prefix`（原样返回，仅做宽度校验）；
    * ``(value, length)`` 元组，``value`` 可为 int 或二进制字符串；
    * ``"1010/8"`` 或单独的二进制串 ``"1010"``（长度取串长）。
    """

    if isinstance(prefix, Prefix):
        p = prefix
    elif isinstance(prefix, tuple) and len(prefix) == 2:
        p = Prefix(_as_int(prefix[0], "前缀值"), int(prefix[1]))
    elif isinstance(prefix, str):
        s = prefix.strip()
        if "/" in s:
            body, _, tail = s.partition("/")
            body = body.strip()
            if any(c not in "01" for c in body) or not body:
                raise ValueError(f"非法二进制前缀: {prefix!r}")
            p = Prefix(int(body, 2), int(tail.strip()))
        else:
            if not s or any(c not in "01" for c in s):
                raise ValueError(f"非法二进制前缀: {prefix!r}")
            p = Prefix(int(s, 2), len(s))
    else:
        raise TypeError(f"无法解析前缀: {prefix!r}")

    if p.length < 0 or p.length > width:
        raise ValueError(f"前缀长度 {p.length} 超出位宽 {width}")
    if p.value < 0 or p.value >= (1 << p.length if p.length else 1):
        raise ValueError(f"前缀值 {p.value} 与长度 {p.length} 不匹配")
    return p


def format_prefix(prefix: Union[Prefix, Tuple[int, int]]) -> str:
    """格式化为 ``bits/length`` 形式；空前缀（根）为 ``"/0"``。"""

    if not isinstance(prefix, Prefix):
        prefix = Prefix(int(prefix[0]), int(prefix[1]))
    return f"{prefix.bits()}/{prefix.length}"


def lcp_length(a: int, b: int, width: int) -> int:
    """两个 ``width`` 位地址的最长公共二进制前缀长度（0..width）。"""

    return width - ((a ^ b) & ((1 << width) - 1)).bit_length()


# ---------------------------------------------------------------------------
# 禁用前缀自动机
#
# 状态 = 禁用前缀 Trie 上的节点 id；状态 0 为特殊状态 FREE，表示当前目标
# 路径没有任何禁用前缀可以继续延伸（其两个转移都回到自身）。落在标记为
# 禁用结尾的状态即整个目标子树不可用。
# ---------------------------------------------------------------------------


class _ForbiddenAutomaton:
    FREE = 0

    def __init__(self, prefixes: Iterable[Prefix]):
        # 索引 0 保留给 FREE；索引 1 为禁用前缀 Trie 的根
        self._children: List[Dict[int, int]] = [{}, {}]
        self._terminal: List[bool] = [False, False]

        for p in prefixes:
            node = 1  # Trie 根
            for i in range(p.length - 1, -1, -1):
                bit = (p.value >> i) & 1
                nxt = self._children[node].get(bit)
                if nxt is None:
                    nxt = len(self._children)
                    self._children[node].setdefault(bit, nxt)
                    self._children.append({})
                    self._terminal.append(False)
                node = nxt
                if self._terminal[node]:
                    break  # 已被更短的禁用前缀覆盖，无需继续
            self._terminal[node] = True

    def initial_state(self) -> int:
        return 1

    @lru_cache(maxsize=None)
    def blocked(self, state: int) -> bool:
        if state == self.FREE:
            return False
        return self._terminal[state]

    @lru_cache(maxsize=None)
    def transition(self, state: int, bit: int) -> int:
        if state == self.FREE:
            return self.FREE
        nxt = self._children[state].get(bit)
        return nxt if nxt is not None else self.FREE


# ---------------------------------------------------------------------------
# 源地址 Trie
# ---------------------------------------------------------------------------


class _Node:
    __slots__ = ("depth", "prefix_value", "children", "leaf", "pin", "has_pin", "forced_target")

    def __init__(self, depth: int, prefix_value: int):
        self.depth = depth
        self.prefix_value = prefix_value
        self.children: Dict[int, "_Node"] = {}
        self.leaf: Optional[int] = None          # 叶子上的源地址
        self.pin: Optional[int] = None           # 叶子上钉死的目标地址
        self.has_pin: bool = False               # 子树内是否含固定项
        self.forced_target: Optional[int] = None  # 有固定项时子树唯一目标前缀值


def _build_source_trie(
    width: int,
    sources: Sequence[int],
    pins: Mapping[int, int],
) -> _Node:
    """构建源地址 Trie。

    保留每一个比特深度上的单叉节点（不做路径压缩）：字典序贪心必须在
    每一深度独立选择目标侧，压缩单叉路径会跳过中途更优的选边。节点数
    只与记录数和位宽成线性关系（32 位、少量记录时仍然很小）。
    """

    root = _Node(0, 0)
    for addr in sources:
        node = root
        for i in range(width - 1, -1, -1):
            bit = (addr >> i) & 1
            nxt = node.children.get(bit)
            if nxt is None:
                # 子节点深度 d = width - i，其前缀值为地址的高 d 位
                nxt = _Node(width - i, addr >> i)
                node.children[bit] = nxt
            node = nxt
        node.leaf = addr
        if addr in pins:
            node.pin = pins[addr]

    # 自底向上汇总固定项信息
    def post_order(n: _Node) -> None:
        if n.leaf is not None:
            if n.pin is not None:
                n.has_pin = True
                n.forced_target = n.pin
            return
        target_value: Optional[int] = None
        for child in n.children.values():
            post_order(child)
            if child.has_pin:
                n.has_pin = True
                if target_value is None:
                    target_value = child.forced_target
        if n.has_pin:
            n.forced_target = target_value

    post_order(root)
    return root


# ---------------------------------------------------------------------------
# 分配主流程
# ---------------------------------------------------------------------------


def _candidate_injections(node: _Node) -> List[Tuple[Tuple[int, int], ...]]:
    """按字典序贪心优先级生成子节点注入候选 (src_bit -> dst_bit)。"""

    src_bits = sorted(node.children)
    if len(src_bits) == 1:
        s = src_bits[0]
        return [((s, 0),), ((s, 1),)]
    # 双叉：先恒等（左源→0 侧），再整体对调（左源→1 侧）
    return [
        ((0, 0), (1, 1)),
        ((0, 1), (1, 0)),
    ]


def allocate(
    width: int,
    new_addresses: Iterable[Union[int, str]],
    forbidden_prefixes: Iterable[Union[Prefix, Tuple[int, int], str]] = (),
    fixed_mapping: Optional[Mapping[Union[int, str], Union[int, str]]] = None,
) -> AllocationResult:
    """为本次新增地址分配假名。

    参数
    ----
    width:
        地址固定位宽（如 IPv4 取 32），必须 >= 1。
    new_addresses:
        本次需要分配假名的源地址（int 或等宽 ``0/1`` 字符串）。
    forbidden_prefixes:
        禁用的目标前缀，接受 :class:`Prefix`、``(value, length)`` 或
        ``"bits/length"`` 字符串；命中这些前缀的整个目标子树不可用。
    fixed_mapping:
        上次已公开的固定映射 ``{源地址: 目标地址}``，分配中不得漂移。

    返回
    ----
    :class:`AllocationResult`。成功时按源地址升序构造字典序最小的目标序列；
    失败时 ``conflict`` 定位到冲突源前缀。

    异常
    ----
    ValueError / TypeError:
        输入越界、宽度非法、前缀格式错误等调用方参数问题。
    """

    if not isinstance(width, int) or isinstance(width, bool) or width < 1:
        raise ValueError("width 必须是 >= 1 的整数")
    limit = 1 << width

    fixed: Dict[int, int] = {}
    if fixed_mapping:
        for src, dst in fixed_mapping.items():
            s = _as_int(src, "固定映射源地址")
            d = _as_int(dst, "固定映射目标地址")
            if not (0 <= s < limit and 0 <= d < limit):
                raise ValueError(f"固定映射地址超出 {width} 位范围: {s} -> {d}")
            fixed[s] = d

    if len(set(fixed.values())) != len(fixed):
        seen: Dict[int, int] = {}
        for s, d in fixed.items():
            if d in seen:
                other = seen[d]
                depth = lcp_length(s, other, width)
                return AllocationResult(
                    success=False,
                    conflict=Conflict(
                        Prefix(min(s, other) >> (width - depth), depth),
                        ConflictReason.DUPLICATE_TARGET,
                        f"源地址 {s} 与 {other} 被固定到同一目标 {d}",
                    ),
                )
            seen[d] = s

    forbidden = [parse_prefix(p, width) for p in forbidden_prefixes]
    automaton = _ForbiddenAutomaton(forbidden)

    # 固定项目标命中禁用前缀
    for s, d in fixed.items():
        state = automaton.initial_state()
        for i in range(width - 1, -1, -1):
            state = automaton.transition(state, (d >> i) & 1)
            if automaton.blocked(state):
                depth = width - 1 - i + 1
                return AllocationResult(
                    success=False,
                    conflict=Conflict(
                        Prefix(s >> (width - depth), depth),
                        ConflictReason.FORBIDDEN_TARGET,
                        f"固定目标 {d}（源 {s}）落入禁用目标前缀",
                    ),
                )

    # 固定项两两 LCP 必须保持
    pinned_sources = sorted(fixed)
    for i in range(len(pinned_sources)):
        for j in range(i + 1, len(pinned_sources)):
            a, b = pinned_sources[i], pinned_sources[j]
            src_lcp = lcp_length(a, b, width)
            if lcp_length(fixed[a], fixed[b], width) != src_lcp:
                lo = min(a, b)
                return AllocationResult(
                    success=False,
                    conflict=Conflict(
                        Prefix(lo >> (width - src_lcp), src_lcp),
                        ConflictReason.PINNED_LCP_MISMATCH,
                        f"固定项 {a}->{fixed[a]} 与 {b}->{fixed[b]} "
                        f"的目标 LCP 不等于源 LCP={src_lcp}",
                    ),
                )

    raw_new = [_as_int(a, "新增地址") for a in new_addresses]
    for a in raw_new:
        if not (0 <= a < limit):
            raise ValueError(f"新增地址 {a} 超出 {width} 位范围")

    new_unique = list(dict.fromkeys(raw_new))
    sources = sorted(set(new_unique) | set(fixed))
    if not sources:
        return AllocationResult(success=True, mapping={}, full_assignment={})

    root = _build_source_trie(width, sources, fixed)

    def _forced_sides(node: _Node) -> Dict[int, int]:
        """节点各含固定项子分支被钉死的目标侧；双分支撞车时返回空字典。"""

        forced: Dict[int, int] = {}
        for sb, child in node.children.items():
            if child.has_pin:
                side = (child.forced_target >> (width - node.depth - 1)) & 1
                if side in forced.values():
                    return {}
                forced[sb] = side
        return forced

    @lru_cache(maxsize=None)
    def feasible(node: _Node, state: int) -> bool:
        """源子树 node 能否嵌入自动机 state 所代表的目标区域。"""

        if automaton.blocked(state):
            return False
        if node.leaf is not None:
            return True

        forced_side = _forced_sides(node)
        if node.has_pin and not forced_side and len(node.children) == 2:
            return False  # 两个含固定项的分支被钉到同一目标侧

        for injection in _candidate_injections(node):
            ok = True
            for sb, db in injection:
                child = node.children[sb]
                if sb in forced_side and forced_side[sb] != db:
                    ok = False
                    break
                nxt = automaton.transition(state, db)
                if not feasible(child, nxt):
                    ok = False
                    break
            if ok:
                return True
        return False

    def _locate_conflict() -> Conflict:
        """整体不可行时，沿贪心/固定路径下钻到无法放置的最深源前缀。"""

        node = root
        state = automaton.initial_state()
        prefix_value = 0

        while node.leaf is None:
            if automaton.blocked(state):
                return Conflict(
                    Prefix(prefix_value, node.depth),
                    ConflictReason.FORBIDDEN_TARGET,
                    f"源前缀 {format_prefix(Prefix(prefix_value, node.depth))} "
                    f"只能落入禁用目标子树",
                )

            forced = _forced_sides(node)
            if node.has_pin and not forced and len(node.children) == 2:
                return Conflict(
                    Prefix(prefix_value, node.depth),
                    ConflictReason.PINNED_LCP_MISMATCH,
                    f"源前缀 {format_prefix(Prefix(prefix_value, node.depth))} 下"
                    f"固定项的目标侧发生冲突",
                )

            chosen = None
            for injection in _candidate_injections(node):
                ok = True
                for sb, db in injection:
                    child = node.children[sb]
                    if sb in forced and forced[sb] != db:
                        ok = False
                        break
                    nxt = automaton.transition(state, db)
                    if not feasible(child, nxt):  # 与可行性判定同一套逻辑
                        ok = False
                        break
                if ok:
                    chosen = injection
                    break

            if chosen is None:
                return Conflict(
                    Prefix(prefix_value, node.depth),
                    ConflictReason.STRUCTURAL_CONFLICT,
                    f"源前缀 {format_prefix(Prefix(prefix_value, node.depth))} "
                    f"下没有可用的目标子节点注入（禁用前缀导致容量不足）",
                )

            sb, db = chosen[0]
            child = node.children[sb]
            state = automaton.transition(state, db)
            prefix_value = (prefix_value << 1) | sb
            node = child

        reason = (
            ConflictReason.FORBIDDEN_TARGET
            if automaton.blocked(state)
            else ConflictReason.STRUCTURAL_CONFLICT
        )
        return Conflict(
            Prefix(prefix_value, node.depth),
            reason,
            f"源地址 {node.leaf} 无可用目标",
        )

    if not feasible(root, automaton.initial_state()):
        return AllocationResult(success=False, conflict=_locate_conflict())

    assignment: Dict[int, int] = {}

    def construct(node: _Node, state: int, target_prefix: int) -> None:
        """按与 feasible 相同的候选顺序贪心构造，首个可行即字典序最小。"""

        if automaton.blocked(state):  # 理论上不会发生（feasible 已保证）
            raise RuntimeError("内部错误：构造阶段进入禁用状态")
        if node.leaf is not None:
            assignment[node.leaf] = target_prefix
            return

        forced_side = _forced_sides(node)
        chosen = None
        for injection in _candidate_injections(node):
            ok = True
            for sb, db in injection:
                child = node.children[sb]
                if sb in forced_side and forced_side[sb] != db:
                    ok = False
                    break
                nxt = automaton.transition(state, db)
                if not feasible(child, nxt):
                    ok = False
                    break
            if ok:
                chosen = injection
                break

        if chosen is None:  # 同样不应发生
            raise RuntimeError("内部错误：构造阶段找不到可行注入")

        # 先把注入解析成“子节点 -> 目标侧”的确定映射，再递归；
        # 目标前缀位必须用该子节点实际分到的目标侧 db，
        # 双叉对调时源侧 sb 与目标侧 db 不相等。
        side_by_child = {node.children[sb]: db for sb, db in chosen}
        for sb in sorted(node.children):
            child = node.children[sb]
            db = side_by_child[child]
            construct(
                child,
                automaton.transition(state, db),
                (target_prefix << 1) | db,
            )

    construct(root, automaton.initial_state(), 0)

    full = dict(sorted(assignment.items()))
    mapping = {a: full[a] for a in new_unique if a not in fixed}
    return AllocationResult(success=True, mapping=mapping, full_assignment=full)
