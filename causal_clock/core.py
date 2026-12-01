"""因果时钟库：二叉树区间身份 + 逐区间非负事件计数。

身份（identity）与事件计数（event）都表示为二进制区间树上的规范形节点：

* 身份节点：
    - 1  —— 整个区间可写；
    - 0  —— 整个区间不可写；
    - (L, R) —— 左右子树分别描述，L/R 均为身份节点。
  规范形额外满足 (0, 0) 折叠为 0、(1, 1) 折叠为 1，因此 1/0 永远是极大的
  整块，身份即一组互不覆盖的极大二进制区间。

* 事件节点：
    - n（非负整数）—— 整个区间的每个点计数均为 n；
    - (L, R) —— 左右子树分别描述，L/R 均为事件节点。
  规范形额外满足 (n, n) 折叠为 n，使计数只记录在极大等宽区间上。

两种节点都不允许布尔值（``bool`` 是 ``int`` 的子类，显式拒绝以免
``True/False`` 与 1/0 混淆）。
"""

from __future__ import annotations

import json
from typing import Any, Optional, Tuple, Union

__all__ = [
    "CausalClock",
    "FlatReferenceClock",
    "IdentityOverlapError",
]

IdentityNode = Union[int, Tuple["IdentityNode", "IdentityNode"]]
EventNode = Union[int, Tuple["EventNode", "EventNode"]]


class IdentityOverlapError(ValueError):
    """请求会合的两个分身写身份存在交集，会合被拒绝。"""


# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #
def _canon_pair(left: Any, right: Any) -> Tuple[Any, Any]:
    """构造分支节点并应用规范形折叠规则。

    只有当两个子节点是**同一个标量单例**（身份的 1/0，或事件的同一个
    非负整数）时才折叠为该标量——这表示整块区间取值均匀。两个结构相等
    的*复合*子树不能折叠：例如身份 ``((1,0),(1,0))`` 表示左右两半内部
    结构相同（叶子覆盖 0、2），折叠成 ``(1,0)`` 会凭空改变叶子覆盖；
    事件树同理。复合子树恒以分支保留，规范形因此由叶子函数唯一确定。
    """
    if left == right and not isinstance(left, tuple):
        return left  # type: ignore[return-value]
    return (left, right)


def _is_pair(node: Any) -> bool:
    return isinstance(node, tuple) and len(node) == 2


# --------------------------------------------------------------------------- #
# 身份树
# --------------------------------------------------------------------------- #
def _valid_identity(node: Any) -> bool:
    if node == 0 or node == 1:
        # 精确拒绝 bool：True/False 不能充当 1/0。
        return not isinstance(node, bool)
    if isinstance(node, int):
        return False
    if _is_pair(node):
        return _valid_identity(node[0]) and _valid_identity(node[1])
    return False


def identity_fork(identity: IdentityNode) -> Tuple[IdentityNode, IdentityNode]:
    """把每块可写身份按左右子树平分，返回 (左分身, 右分身)。

    分裂不制造事件；不可写区间保持不可写。
    """
    if identity == 0:
        return 0, 0
    if identity == 1:
        return (1, 0), (0, 1)
    left, right = identity
    ll, lr = identity_fork(left)
    rl, rr = identity_fork(right)
    return _canon_pair(ll, rl), _canon_pair(lr, rr)


def identity_union(a: IdentityNode, b: IdentityNode) -> IdentityNode:
    """逐点逻辑或，并回规范形。"""
    if a == 1 or b == 1:
        return 1
    if a == 0:
        return b
    if b == 0:
        return a
    return _canon_pair(identity_union(a[0], b[0]), identity_union(a[1], b[1]))


def identity_intersection(a: IdentityNode, b: IdentityNode) -> IdentityNode:
    """逐点逻辑与，并回规范形。结果为 0 即两身份互不覆盖。"""
    if a == 0 or b == 0:
        return 0
    if a == 1:
        return b
    if b == 1:
        return a
    return _canon_pair(
        identity_intersection(a[0], b[0]),
        identity_intersection(a[1], b[1]),
    )


def iter_identity_blocks(identity: IdentityNode, prefix: str = ""):
    """枚举身份中的极大可写区间，产出 ``(路径, 1)``。

    路径由 '0'（左）/ '1'（右）组成，空串表示整棵树的根区间。
    """
    if identity == 1:
        yield prefix, 1
    elif identity == 0:
        return
    else:
        yield from iter_identity_blocks(identity[0], prefix + "0")
        yield from iter_identity_blocks(identity[1], prefix + "1")


# --------------------------------------------------------------------------- #
# 事件树
# --------------------------------------------------------------------------- #
def _valid_event(node: Any) -> bool:
    if isinstance(node, bool):
        return False
    if isinstance(node, int):
        return node >= 0
    if _is_pair(node):
        return _valid_event(node[0]) and _valid_event(node[1])
    return False


def event_add_owned(event: EventNode, identity: IdentityNode) -> EventNode:
    """对自己拥有的全部区间逐点 +1（一次本地事件）。"""
    if identity == 0:
        return event
    if identity == 1:
        if isinstance(event, int):
            return event + 1
        # 整段都可写但计数树有细分：逐子树加，再折叠。
        return _canon_pair(
            event_add_owned(event[0], 1),
            event_add_owned(event[1], 1),
        )
    if isinstance(event, int):
        # 均匀计数上出现部分可写：先细分出两个等值子树。
        return _canon_pair(
            event_add_owned(event, identity[0]),
            event_add_owned(event, identity[1]),
        )
    return _canon_pair(
        event_add_owned(event[0], identity[0]),
        event_add_owned(event[1], identity[1]),
    )


def event_max(a: EventNode, b: EventNode) -> EventNode:
    """逐点取最大值（消息接收 / 会合的计数合并规则）。"""
    if isinstance(a, int) and isinstance(b, int):
        return max(a, b)
    if isinstance(a, int):
        return _canon_pair(event_max(a, b[0]), event_max(a, b[1]))
    if isinstance(b, int):
        return _canon_pair(event_max(a[0], b), event_max(a[1], b))
    return _canon_pair(event_max(a[0], b[0]), event_max(a[1], b[1]))


def event_compare(a: EventNode, b: EventNode) -> Optional[int]:
    """因果比较。

    返回 -1 表示 a 的每个点都 <= b（a 先于/等于 b），+1 反之，
    0 表示逐点相等，``None`` 表示存在交错（并发，互不支配）。
    """
    if isinstance(a, int) and isinstance(b, int):
        if a < b:
            return -1
        if a > b:
            return 1
        return 0
    if isinstance(a, int):
        return _merge_compare(event_compare(a, b[0]), event_compare(a, b[1]))
    if isinstance(b, int):
        return _merge_compare(event_compare(a[0], b), event_compare(a[1], b))
    return _merge_compare(
        event_compare(a[0], b[0]), event_compare(a[1], b[1])
    )


def _merge_compare(x: Optional[int], y: Optional[int]) -> Optional[int]:
    """合并两个子区间上的比较结论。"""
    if x is None or y is None:
        return None
    if x == 0:
        return y
    if y == 0:
        return x
    if x == y:
        return x
    return None  # 一侧小于、另一侧大于 => 并发交错


def iter_event_blocks(node: EventNode, prefix: str = ""):
    """枚举事件树上的极大等宽计数区间，产出 ``(路径, 计数)``。"""
    if isinstance(node, int):
        yield prefix, node
    else:
        yield from iter_event_blocks(node[0], prefix + "0")
        yield from iter_event_blocks(node[1], prefix + "1")


def event_at_depth(node: EventNode, depth: int) -> list[int]:
    """把事件树展开到固定深度，返回 2**depth 个叶子的计数（对照模型用）。"""
    if depth == 0:
        if not isinstance(node, int):
            raise ValueError("深度 0 上事件节点必须是整数")
        return [node]
    if isinstance(node, int):
        half = 2 ** (depth - 1)
        return [node] * half + [node] * half
    return event_at_depth(node[0], depth - 1) + event_at_depth(
        node[1], depth - 1
    )


def identity_at_depth(identity: IdentityNode, depth: int) -> list[int]:
    """把身份树展开到固定深度，返回 2**depth 个叶子的 0/1 可写标记。"""
    if depth == 0:
        if not isinstance(identity, int):
            raise ValueError("深度 0 上身份节点必须是整数")
        return [identity]
    if isinstance(identity, int):
        half = 2 ** (depth - 1)
        return [identity] * half + [identity] * half
    return identity_at_depth(identity[0], depth - 1) + identity_at_depth(
        identity[1], depth - 1
    )


def identity_leaf_prefixes(
    identity: IdentityNode, grid_depth: int, prefix: str = ""
) -> dict[int, int]:
    """枚举每个可写叶子的编号与其在身份树上的路径前缀长度。

    身份树的一个可写块（路径 ``prefix``）覆盖网格上共享该前缀的全部
    2**(D-len(prefix)) 个叶子，这些叶子的前缀长度都是 len(prefix)。
    """
    result: dict[int, int] = {}
    if identity == 1:
        depth = len(prefix)
        span = 2 ** (grid_depth - depth)
        base = int(prefix, 2) * span if prefix else 0
        for offset in range(span):
            result[base + offset] = depth
    elif identity == 0:
        return result
    else:
        result.update(
            identity_leaf_prefixes(identity[0], grid_depth, prefix + "0")
        )
        result.update(
            identity_leaf_prefixes(identity[1], grid_depth, prefix + "1")
        )
    return result


def clock_to_flat(clock: "CausalClock", grid_depth: int) -> "FlatReferenceClock":
    """把树形时钟展开到 ``grid_depth`` 网格，得到同值的扁平对照时钟。

    身份叶子按 0/1 标记转成下标集合，并逐叶子记录身份块的路径前缀长度；
    事件叶子直接取展开计数。
    """
    marks = identity_at_depth(clock.identity, grid_depth)
    owned = {i for i, mark in enumerate(marks) if mark == 1}
    counts = event_at_depth(clock.event, grid_depth)
    prefix_len = identity_leaf_prefixes(clock.identity, grid_depth)
    return FlatReferenceClock(grid_depth, owned, counts, prefix_len)


# --------------------------------------------------------------------------- #
# 序列化的规范化
# --------------------------------------------------------------------------- #
def node_to_jsonable(node: Union[IdentityNode, EventNode]) -> Any:
    """规范节点 -> 只含 int/list 的 JSON 友好结构（tuple 转 list）。"""
    if isinstance(node, tuple):
        return [node_to_jsonable(node[0]), node_to_jsonable(node[1])]
    return node


def node_from_jsonable(
    value: Any, validator, typename: str
) -> Union[IdentityNode, EventNode]:
    """JSON 友好结构 -> 重新校验并折叠回规范形。"""
    if isinstance(value, bool):
        raise ValueError(f"{typename} 节点不接受布尔值")
    if isinstance(value, int):
        node: Any = value
    elif isinstance(value, list) and len(value) == 2:
        node = _canon_pair(
            node_from_jsonable(value[0], validator, typename),
            node_from_jsonable(value[1], validator, typename),
        )
    else:
        raise ValueError(f"非法的 {typename} 节点: {value!r}")
    if not validator(node):
        raise ValueError(f"非法的 {typename} 节点: {value!r}")
    return node


# --------------------------------------------------------------------------- #
# 主时钟
# --------------------------------------------------------------------------- #
class CausalClock:
    """一个代理分身持有的因果时钟（不可变值对象）。

    所有派生操作（:meth:`fork`、:meth:`tick`、:meth:`receive`、
    :meth:`join`）都返回新的时钟，不修改接收者本身，因此被拒绝的会合
    可以天然保证双方原值不变。
    """

    __slots__ = ("_identity", "_event")

    def __init__(
        self,
        identity: IdentityNode = 1,
        event: Optional[EventNode] = None,
    ) -> None:
        if not _valid_identity(identity):
            raise ValueError(f"非法身份节点: {identity!r}")
        if event is None:
            event = 0
        if not _valid_event(event):
            raise ValueError(f"非法事件节点: {event!r}")
        self._identity = identity
        self._event = event

    # ------------------------------------------------------------------ #
    # 基础属性
    # ------------------------------------------------------------------ #
    @property
    def identity(self) -> IdentityNode:
        return self._identity

    @property
    def event(self) -> EventNode:
        return self._event

    def writable_blocks(self):
        """枚举极大可写区间，产出 (路径, 1)。"""
        return iter_identity_blocks(self._identity)

    def event_blocks(self):
        """枚举极大等宽计数区间，产出 (路径, 非负计数)。"""
        return iter_event_blocks(self._event)

    # ------------------------------------------------------------------ #
    # 核心操作
    # ------------------------------------------------------------------ #
    def fork(self) -> Tuple["CausalClock", "CausalClock"]:
        """分裂成两个独自工作的分身：身份左右平分，事件计数原样共享。

        分裂本身不制造事件。
        """
        left_id, right_id = identity_fork(self._identity)
        return (
            CausalClock(left_id, self._event),
            CausalClock(right_id, self._event),
        )

    def tick(self) -> "CausalClock":
        """记一次本地事件：自己拥有的全部区间已知计数各 +1。

        方法名不与只读属性 :attr:`event` 冲突。
        """
        return CausalClock(
            self._identity, event_add_owned(self._event, self._identity)
        )

    def send(self) -> "CausalClock":
        """发送消息时导出一份只读快照（接收方 :meth:`receive` 使用）。

        快照与当前时钟数值相同；发送动作本身不增加计数。
        """
        return CausalClock(self._identity, self._event)

    def receive(self, message: "CausalClock") -> "CausalClock":
        """接收消息：事件计数逐点取最大值，可写身份保持不变。

        即使消息里带有对方的身份信息，接收方也不会因此获得任何对方的
        可写区间——身份从不通过消息合并。
        """
        if not isinstance(message, CausalClock):
            raise TypeError("receive 需要一个 CausalClock 消息快照")
        return CausalClock(
            self._identity, event_max(self._event, message._event)
        )

    @classmethod
    def join(cls, a: "CausalClock", b: "CausalClock") -> Optional["CausalClock"]:
        """正式会合两个分身。

        * 写身份有交集 -> 拒绝，返回 ``None``，双方时钟保持原值；
        * 互不覆盖 -> 身份逐点并起来，事件计数逐点取最大值。
        """
        if identity_intersection(a._identity, b._identity) != 0:
            return None
        return cls(
            identity_union(a._identity, b._identity),
            event_max(a._event, b._event),
        )

    @classmethod
    def join_or_raise(
        cls, a: "CausalClock", b: "CausalClock"
    ) -> "CausalClock":
        """同 :meth:`join`，但身份相交时抛出 :class:`IdentityOverlapError`。"""
        merged = cls.join(a, b)
        if merged is None:
            raise IdentityOverlapError("会合被拒绝：两个分身的写身份存在交集")
        return merged

    def can_join(self, other: "CausalClock") -> bool:
        """两个分身的写身份是否互不覆盖（是否允许会合）。"""
        return identity_intersection(self._identity, other._identity) == 0

    # ------------------------------------------------------------------ #
    # 因果比较
    # ------------------------------------------------------------------ #
    def compare(self, other: "CausalClock") -> Optional[int]:
        """比较两个时钟的事件计数。

        返回 -1：self 先于或等于 other；+1：self 支配 other；
        0：逐点相等；None：并发交错。
        """
        return event_compare(self._event, other._event)

    def happens_before(self, other: "CausalClock") -> bool:
        """``self`` 的事件计数是否逐点 <= ``other``（含相等）。"""
        result = self.compare(other)
        return result is not None and result <= 0

    def is_concurrent_with(self, other: "CausalClock") -> bool:
        """两者是否并发（互不支配）。"""
        return self.compare(other) is None

    # ------------------------------------------------------------------ #
    # 序列化
    # ------------------------------------------------------------------ #
    def to_dict(self) -> dict:
        """导出为只含基础类型的字典。"""
        return {
            "identity": node_to_jsonable(self._identity),
            "event": node_to_jsonable(self._event),
        }

    def to_json(self) -> str:
        """规范 JSON 字符串：键序固定、无多余空白、保留非 ASCII。"""
        return json.dumps(
            self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )

    @classmethod
    def from_dict(cls, data: dict) -> "CausalClock":
        if not isinstance(data, dict) or set(data.keys()) != {
            "identity",
            "event",
        }:
            raise ValueError("时钟字典必须且只能包含 identity 与 event 两个键")
        identity = node_from_jsonable(
            data["identity"], _valid_identity, "身份"
        )
        event = node_from_jsonable(data["event"], _valid_event, "事件")
        return cls(identity, event)  # type: ignore[arg-type]

    @classmethod
    def from_json(cls, text: str) -> "CausalClock":
        return cls.from_dict(json.loads(text))

    # ------------------------------------------------------------------ #
    # 杂项
    # ------------------------------------------------------------------ #
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CausalClock):
            return NotImplemented
        return (
            self._identity == other._identity and self._event == other._event
        )

    def __hash__(self) -> int:
        return hash((_freeze(self._identity), _freeze(self._event)))

    def __repr__(self) -> str:
        return f"CausalClock(identity={self._identity!r}, event={self._event!r})"


def _freeze(node: Any) -> Any:
    if isinstance(node, list):
        return tuple(_freeze(x) for x in node)
    return node


# --------------------------------------------------------------------------- #
# 对照模型：固定深度的最细公共区间展开
# --------------------------------------------------------------------------- #
class FlatReferenceClock:
    """把全部状态始终展开在固定深度 ``grid_depth`` 的 2**D 个最细叶子上。

    身份由两部分共同描述：

    * ``owned``：可写叶子的下标集合；
    * ``prefix_len``：每个可写叶子对应的身份块已经固定的路径前缀长度
      （即该叶子在身份树上的深度）。

    事件是每个叶子一个非负计数，数组长度在整个生命周期内保持不变
    （即"最细公共区间"网格）。所有操作都直接在扁平数组上按题面语义
    执行，作为树形实现的逐步对照基准：

    * fork：网格与计数都不变。每个可写块（共享同一路径前缀、前缀长度
      为 k 的一组叶子）沿路径第 k 位分裂——该位为 0 的叶子归左分身、
      为 1 的归右分身，两侧叶子的前缀长度都变成 k+1；
    * event：可写叶子的计数各 +1；
    * receive：逐叶子取最大值，身份（owned 与 prefix_len）不变；
    * join：身份集合相交则拒绝，否则身份取并集、计数逐叶子取最大值，
      同一叶子在两个不重叠身份中至多出现一次，前缀长度直接合并。

    叶子编号即根到叶子路径位串（0=左，1=右）的二进制值。会合允许两个
    分身的身份处在不同细分深度，因此前缀长度必须逐叶子记录，不能用
    单一的全局分裂次数代替。
    """

    __slots__ = ("grid_depth", "owned", "prefix_len", "counts")

    def __init__(
        self,
        grid_depth: int,
        owned=None,
        counts=None,
        prefix_len=None,
    ) -> None:
        if not isinstance(grid_depth, int) or grid_depth < 0:
            raise ValueError("grid_depth 必须是非负整数")
        self.grid_depth = grid_depth
        size = 2**grid_depth
        self.owned: set[int] = set(range(size)) if owned is None else set(owned)
        self.counts: list[int] = (
            [0] * size if counts is None else list(counts)
        )
        if prefix_len is None:
            # 默认身份是整块根区间：所有叶子的前缀长度都是 0。
            self.prefix_len: dict[int, int] = {i: 0 for i in self.owned}
        else:
            self.prefix_len = dict(prefix_len)
        self._check()

    def _check(self) -> None:
        size = 2**self.grid_depth
        if not self.owned.issubset(range(size)):
            raise ValueError("owned 下标越界")
        if len(self.counts) != size or any(c < 0 for c in self.counts):
            raise ValueError("counts 长度不符或存在负数")
        if set(self.prefix_len.keys()) != self.owned:
            raise ValueError("prefix_len 的键必须与 owned 完全一致")
        if any(not 0 <= k <= self.grid_depth for k in self.prefix_len.values()):
            raise ValueError("prefix_len 取值越界")

    def can_fork(self) -> bool:
        """是否还有可继续平分的块（前缀长度未达网格深度）。

        已到网格最细深度的末端叶子块无法再分，但只要还存在其他可分块，
        整个时钟仍可 fork；末端块会在两个分身间共享。
        """
        return any(k < self.grid_depth for k in self.prefix_len.values())

    def _identity_blocks(self) -> dict[Tuple[int, int], list[int]]:
        """把可写叶子按身份块分组。

        一个块由 (前缀长度 k, 前缀值) 确定，块内每个叶子满足
        ``leaf // 2**(D-k) == 前缀值``，即共享根到该块的同一条路径。
        返回 {(k, 前缀值): [叶子...]}，每组恰好覆盖一个完整二进制块。
        """
        groups: dict[Tuple[int, int], list[int]] = {}
        for leaf in sorted(self.owned):
            k = self.prefix_len[leaf]
            key = (k, leaf // 2 ** (self.grid_depth - k))
            groups.setdefault(key, []).append(leaf)
        return groups

    def fork(self) -> Tuple["FlatReferenceClock", "FlatReferenceClock"]:
        """逐块把可写身份平分为左右两个分身。

        网格与计数保持不变。对前缀长度为 k 的块，按其下一路径位（叶子
        编号的第 ``D-1-k`` 位）分成两个半块，分别归入左右分身，半块
        叶子前缀长度变为 k+1。

        前置条件（与树形 fork 的可对照前提一致）：每个可写块都还能在
        当前网格内继续平分，即不存在前缀长度已达网格深度 D 的末端块。
        调用方应把网格深度选得严格大于场景中身份树的最大分叉深度；
        :meth:`can_fork` 据此判断。
        """
        if not self.can_fork():
            raise ValueError("已到网格最细深度，无法继续平分")
        left_owned: set[int] = set()
        right_owned: set[int] = set()
        left_prefix: dict[int, int] = {}
        right_prefix: dict[int, int] = {}
        for (depth, _prefix), leaves in self._identity_blocks().items():
            if depth >= self.grid_depth:
                raise ValueError("存在无法按自身路径位平分的末端块")
            bit_weight = 1 << (self.grid_depth - 1 - depth)
            for i in leaves:
                if i & bit_weight:
                    right_owned.add(i)
                    right_prefix[i] = depth + 1
                else:
                    left_owned.add(i)
                    left_prefix[i] = depth + 1
        return (
            FlatReferenceClock(
                self.grid_depth, left_owned, list(self.counts), left_prefix
            ),
            FlatReferenceClock(
                self.grid_depth, right_owned, list(self.counts), right_prefix
            ),
        )

    def event(self) -> "FlatReferenceClock":
        counts = list(self.counts)
        for i in self.owned:
            counts[i] += 1
        return FlatReferenceClock(
            self.grid_depth, self.owned, counts, self.prefix_len
        )

    def receive(self, message: "FlatReferenceClock") -> "FlatReferenceClock":
        if message.grid_depth != self.grid_depth:
            raise ValueError("对照时钟网格深度不一致，无法逐点接收")
        counts = [max(a, b) for a, b in zip(self.counts, message.counts)]
        return FlatReferenceClock(
            self.grid_depth, self.owned, counts, self.prefix_len
        )

    @classmethod
    def join(
        cls, a: "FlatReferenceClock", b: "FlatReferenceClock"
    ) -> Optional["FlatReferenceClock"]:
        if a.grid_depth != b.grid_depth:
            raise ValueError("对照时钟网格深度不一致，无法会合")
        if a.owned & b.owned:
            return None
        merged_owned = a.owned | b.owned
        merged_prefix = dict(a.prefix_len)
        merged_prefix.update(b.prefix_len)
        merged_prefix = cls._collapse_prefixes(
            a.grid_depth, merged_owned, merged_prefix
        )
        return cls(
            a.grid_depth,
            merged_owned,
            [max(x, y) for x, y in zip(a.counts, b.counts)],
            merged_prefix,
        )

    @staticmethod
    def _collapse_prefixes(
        grid_depth: int, owned: set[int], prefix_len: dict[int, int]
    ) -> dict[int, int]:
        """从可写叶子集合求极大二进制块划分（与身份树规范形对应）。

        身份树规范形满足：一个节点为整块 1，当且仅当它内部所有叶子都
        可写，且它不是某个更大整块的真子块。因此完全可以只依据 ``owned``
        自顶向下划分：根区间若全部可写就是一个深度 0 的块；否则递归到
        左右子区间。这样得到的极大块划分与输入 ``prefix_len`` 的细分
        深度无关，天然兼容会合带来的不同深度块，也与
        ``identity_union`` 折叠 ``(1, 1) -> 1`` 的结果逐点一致。
        """
        size = 1 << grid_depth

        def maximal_blocks(start: int, depth: int) -> list[Tuple[int, int]]:
            """返回覆盖区间 [start, start+width) 的极大 (深度, 前缀值) 块。"""
            width = size >> depth
            leaves = range(start, start + width)
            if all(i in owned for i in leaves):
                # 整个区间可写：作为一个整块（不再下钻）。
                return [(depth, start >> (grid_depth - depth))]
            if depth == grid_depth:
                return []  # 单个叶子且不可写
            half = width >> 1
            return (
                maximal_blocks(start, depth + 1)
                + maximal_blocks(start + half, depth + 1)
            )

        blocks = maximal_blocks(0, 0)
        result: dict[int, int] = {}
        for k, p in blocks:
            width = 1 << (grid_depth - k)
            base = p * width
            for offset in range(width):
                result[base + offset] = k
        return result

    def compare(self, other: "FlatReferenceClock") -> Optional[int]:
        le = all(x <= y for x, y in zip(self.counts, other.counts))
        ge = all(x >= y for x, y in zip(self.counts, other.counts))
        if le and ge:
            return 0
        if le:
            return -1
        if ge:
            return 1
        return None

    def to_dict(self) -> dict:
        return {
            "grid_depth": self.grid_depth,
            "owned": sorted(self.owned),
            "prefix_len": {str(k): v for k, v in sorted(self.prefix_len.items())},
            "counts": list(self.counts),
        }

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FlatReferenceClock):
            return NotImplemented
        return (
            self.grid_depth == other.grid_depth
            and self.owned == other.owned
            and self.prefix_len == other.prefix_len
            and self.counts == other.counts
        )

    def __repr__(self) -> str:
        return (
            f"FlatReferenceClock(grid_depth={self.grid_depth}, "
            f"owned={sorted(self.owned)}, "
            f"prefix_len={self.prefix_len}, counts={self.counts})"
        )
