"""公平随机位驱动的二叉决策树模型与精确度量。

树的叶子有两种：

* ``Leaf(kind="category", index=i)``：输出第 ``i`` 类结果；
* ``Leaf(kind="retry")``：本次抽样作废，整次抽样从根重新开始。

每条边对应一个公平随机位（0/1 各 1/2）。深度为 ``d`` 的叶子在单次尝试中
被走到的概率是 ``2**-d``。引入深度上限 ``L`` 的整数网格记号：

* 把每个叶子展开到深度 ``L`` 的网格，叶子占 ``u = 2**(L-d)`` 个槽位；
* 第 ``i`` 类的网格槽位数记为 ``n_i``，重试槽位记为 ``r``；
* Kraft 等式给出 ``sum_i n_i + r = 2**L``；
* 记 ``N = sum_i n_i = 2**L - r`` 为被接受的网格槽位总数。

重试后最终输出概率（整次重启、过程独立同分布）为

    P_i = (n_i / 2**L) / (N / 2**L) = n_i / N

期望取位数（把所有重启尝试计入、直到产出一个类别）为

    B = K / N,  K = sum_leaf d_leaf * 2**(L-d_leaf)

因为单次尝试期望取位 ``C = K / 2**L``，接受概率 ``A = N / 2**L``，
几何重启的期望总位数为 ``C / A = K / N``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Callable, Iterator, Optional, Union

# ---------------------------------------------------------------------------
# 树结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Leaf:
    """叶子：输出某个类别，或请求整次重试。"""

    kind: str  # "category" 或 "retry"
    index: Optional[int] = None

    def __post_init__(self) -> None:
        if self.kind == "category":
            if not isinstance(self.index, int) or isinstance(self.index, bool) or self.index < 0:
                raise ValueError("category 叶子必须带非负整数 index")
        elif self.kind == "retry":
            if self.index is not None:
                raise ValueError("retry 叶子不携带类别 index")
        else:
            raise ValueError(f"未知叶子类型 kind={self.kind!r}")

    @staticmethod
    def category(index: int) -> "Leaf":
        return Leaf(kind="category", index=int(index))

    @staticmethod
    def retry() -> "Leaf":
        return Leaf(kind="retry")

    @property
    def is_retry(self) -> bool:
        return self.kind == "retry"

    def label_index(self, num_categories: int) -> int:
        """统一标签编号：类别 ``0..k-1``，重试 = ``k``。"""
        return num_categories if self.is_retry else self.index  # type: ignore[return-value]


@dataclass(frozen=True)
class Node:
    """内部节点：消费一个公平位，按位值走向左右子树。"""

    left: "Tree"
    right: "Tree"


Tree = Union[Leaf, Node]


def leaf_for_label(label: int, num_categories: int) -> Leaf:
    """DP 使用的整数标签 -> 叶子。"""
    if label == num_categories:
        return Leaf.retry()
    if 0 <= label < num_categories:
        return Leaf.category(label)
    raise ValueError(f"非法标签 {label}（类别数 {num_categories}）")


def tree_to_dict(tree: Tree) -> dict[str, Any]:
    """把树序列化为纯 JSON 友好的嵌套 dict。"""
    if isinstance(tree, Leaf):
        if tree.is_retry:
            return {"leaf": "retry"}
        return {"leaf": "category", "index": tree.index}
    if isinstance(tree, Node):
        return {"node": [tree_to_dict(tree.left), tree_to_dict(tree.right)]}
    raise TypeError(f"不是 Tree: {type(tree)!r}")


def tree_from_dict(data: dict[str, Any]) -> Tree:
    """从 :func:`tree_to_dict` 的产物重建树。"""
    if "leaf" in data:
        if data["leaf"] == "retry":
            return Leaf.retry()
        if data["leaf"] == "category":
            return Leaf.category(int(data["index"]))
        raise ValueError(f"未知 leaf 描述: {data!r}")
    if "node" in data:
        left_d, right_d = data["node"]
        return Node(tree_from_dict(left_d), tree_from_dict(right_d))
    raise ValueError(f"无法识别的树节点: {data!r}")


def iter_leaves(tree: Tree) -> Iterator[tuple[Leaf, int]]:
    """遍历所有叶子，产出 ``(叶子, 深度)``。"""

    def walk(node: Tree, depth: int) -> Iterator[tuple[Leaf, int]]:
        if isinstance(node, Leaf):
            yield node, depth
        elif isinstance(node, Node):
            yield from walk(node.left, depth + 1)
            yield from walk(node.right, depth + 1)
        else:  # pragma: no cover - 类型保护
            raise TypeError(f"不是 Tree: {type(node)!r}")

    yield from walk(tree, 0)


def tree_depth(tree: Tree) -> int:
    """根到最深叶子的边数（最大取位深度）。"""
    if isinstance(tree, Leaf):
        return 0
    return 1 + max(tree_depth(tree.left), tree_depth(tree.right))


def count_nodes(tree: Tree) -> int:
    if isinstance(tree, Leaf):
        return 1
    return 1 + count_nodes(tree.left) + count_nodes(tree.right)


# ---------------------------------------------------------------------------
# 精确度量
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LeafPath:
    depth: int
    leaf: Leaf
    mass: Fraction          # 单次尝试走到该叶的概率 2**-depth
    grid_units: int         # 在深度 L 网格中占据的槽位 2**(L-depth)


@dataclass
class TreeMetrics:
    depth_limit: int
    max_depth_seen: int = 0
    paths: list[LeafPath] = field(default_factory=list)
    counts: list[int] = field(default_factory=list)   # 各类 n_i（网格槽位）
    retry_units: int = 0
    K: int = 0                       # sum depth * grid_units
    N: int = 0                       # sum_i n_i
    mass_sum: Fraction = Fraction(0)  # 所有叶子概率之和（完整树应为 1）
    q: list[Fraction] = field(default_factory=list)        # 各类原始接受质量 Q_i
    retry_mass: Fraction = Fraction(0)
    acceptance: Fraction = Fraction(0)                    # A = N / 2**L
    probabilities: list[Fraction] = field(default_factory=list)  # 重启后 P_i = n_i/N
    bits_per_attempt: Fraction = Fraction(0)              # C = K / 2**L
    expected_bits: Fraction = Fraction(0)                 # B = K / N（计入重试）

    def probability_of(self, category: int) -> Fraction:
        return self.probabilities[category]


def compute_metrics(tree: Tree, num_categories: int, max_depth: int) -> TreeMetrics:
    """按树的实际结构做精确有理数度量（不依赖优化器的计数）。"""
    if max_depth < 0:
        raise ValueError("max_depth 不能为负")
    metrics = TreeMetrics(depth_limit=max_depth)
    metrics.counts = [0] * num_categories
    metrics.q = [Fraction(0) for _ in range(num_categories)]

    for leaf, depth in iter_leaves(tree):
        if depth > max_depth:
            # 仍然记录，但由校验方报告；度量本身不截断。
            pass
        mass = Fraction(1, 1 << depth) if depth >= 0 else Fraction(0)
        units = 1 << (max_depth - depth) if depth <= max_depth else 0
        metrics.paths.append(LeafPath(depth=depth, leaf=leaf, mass=mass, grid_units=units))
        metrics.mass_sum += mass
        metrics.K += depth * units
        metrics.bits_per_attempt += depth * mass
        if leaf.is_retry:
            metrics.retry_units += units
            metrics.retry_mass += mass
        else:
            idx = leaf.index
            assert idx is not None
            if 0 <= idx < num_categories:
                metrics.counts[idx] += units
                metrics.q[idx] += mass
            # 越界类别由校验方报告

    metrics.max_depth_seen = tree_depth(tree)
    metrics.N = sum(metrics.counts)
    grid = 1 << max_depth
    metrics.acceptance = Fraction(metrics.N, grid) if grid else Fraction(0)
    if metrics.N > 0:
        metrics.probabilities = [Fraction(metrics.counts[i], metrics.N) for i in range(num_categories)]
        metrics.expected_bits = Fraction(metrics.K, metrics.N)
    else:
        metrics.probabilities = [Fraction(0) for _ in range(num_categories)]
        metrics.expected_bits = Fraction(0)
    # bits_per_attempt 已按路径累加为 Fraction(depth / 2**depth) 之和
    return metrics


# ---------------------------------------------------------------------------
# 确定性贪心打包器（通用深度下的构造兜底）
# ---------------------------------------------------------------------------


def _split_concentrate(counts: tuple[int, ...], half: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """集中装填分裂：按计数从大到小把标签整块（或至多一个标签部分）装入左半。

    倾向于让占主导的标签在子块中形成可压缩的纯 dyadic 块，从而把深度加权
    成本降下来；并列时按编号排序，保证确定性。
    """
    m = len(counts)
    order = sorted(range(m), key=lambda j: (-counts[j], j))
    left = [0] * m
    remaining = half
    for j in order:
        if remaining == 0:
            break
        take = min(counts[j], remaining)
        left[j] = take
        remaining -= take
    left_tuple = tuple(left)
    right_tuple = tuple(counts[j] - left_tuple[j] for j in range(m))
    return left_tuple, right_tuple


def _split_proportional(counts: tuple[int, ...], half: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """比例对半分裂：每标签先取 floor(c/2)，余数槽给最大的奇数计数标签。"""
    m = len(counts)
    floors = [v // 2 for v in counts]
    remainder_slots = half - sum(floors)
    odd_labels = [j for j, v in enumerate(counts) if v % 2 == 1]
    odd_labels.sort(key=lambda j: (-counts[j], j))
    left = list(floors)
    for j in odd_labels[:remainder_slots]:
        left[j] += 1
    left_tuple = tuple(left)
    right_tuple = tuple(counts[j] - left_tuple[j] for j in range(m))
    return left_tuple, right_tuple


def pack_greedy(
    counts: tuple[int, ...],
    height: int,
    *,
    strategy: str = "concentrate",
) -> Tree:
    """把网格计数向量 ``counts``（各标签在 ``2**height`` 槽中的数量）打包成树。

    当某标签独占整个块时直接收成叶子；否则把当前块平分成两个
    ``2**(h-1)`` 子块并递归。支持两种确定性分裂策略：

    * ``"concentrate"``（默认）：集中装填，优先把大计数标签整块放进一侧，
      容易产生浅的纯标签块（对“大量重试 + 稀有类别”特别有效）；
    * ``"proportional"``：按比例对半，结构更均衡。

    结果一定是深度不超过 ``height`` 的合法二叉树；成本由
    :func:`compute_metrics` 精确核算。该构造不保证全局最优（小深度的最优
    由 :mod:`noise_table.optimize` 的精确 DP 给出），但确定性、无外部依赖、
    对任意深度可用。
    """
    if strategy not in ("concentrate", "proportional"):
        raise ValueError(f"未知 pack_greedy strategy={strategy!r}")
    m = len(counts)
    if sum(counts) != 1 << height:
        raise ValueError(
            f"计数和 {sum(counts)} 不等于网格容量 {1 << height}（height={height}）"
        )
    nonzero = [j for j, v in enumerate(counts) if v > 0]
    if len(nonzero) == 1:
        return leaf_for_label(nonzero[0], m - 1)  # 最后一个标签约定为重试
    if height == 0:
        # sum==1 时必有且仅有一个非零分量，上面已处理；这里是类型保护
        raise RuntimeError("pack_greedy: height=0 但计数不唯一")  # pragma: no cover

    half = 1 << (height - 1)
    if strategy == "concentrate":
        left_tuple, right_tuple = _split_concentrate(counts, half)
    else:
        left_tuple, right_tuple = _split_proportional(counts, half)
    if sum(left_tuple) != half or sum(right_tuple) != half:  # pragma: no cover
        raise RuntimeError("pack_greedy 分裂计数错误")
    return Node(
        pack_greedy(left_tuple, height - 1, strategy=strategy),
        pack_greedy(right_tuple, height - 1, strategy=strategy),
    )


# ---------------------------------------------------------------------------
# 本地合成抽样（仅使用调用方提供的公平位源 / 标准库 Random）
# ---------------------------------------------------------------------------

BitSource = Callable[[], int]


def sample_tree(tree: Tree, bit_source: BitSource) -> tuple[int, int]:
    """按给定公平位源走完整重启流程。

    返回 ``(类别 index, 本次产出消耗的总位数)``。遇到重试叶时回到根继续，
    所有消耗的位（包括失败尝试）都计入总数。
    """
    total_bits = 0
    while True:
        node: Tree = tree
        while isinstance(node, Node):
            bit = bit_source()
            if bit not in (0, 1):
                raise ValueError(f"公平位源只能返回 0/1，收到 {bit!r}")
            total_bits += 1
            node = node.left if bit == 0 else node.right
        assert isinstance(node, Leaf)
        if node.is_retry:
            continue
        assert node.index is not None
        return node.index, total_bits


def make_random_bit_source(seed: int) -> BitSource:
    """用标准库 :class:`random.Random` 构造确定性的合成公平位源。

    仅用于本地离线验证；不接触任何真实随机设备或外部系统。
    """
    import random

    rng = random.Random(seed)
    return lambda: rng.getrandbits(1)


@dataclass
class SimulationResult:
    samples: int
    category_counts: list[int]
    total_bits: int
    attempts: int
    retry_attempts: int
    empirical_probabilities: list[Fraction]
    empirical_bits_per_output: Fraction

    @property
    def empirical_bits_float(self) -> float:
        return self.total_bits / self.samples


def simulate_tree(
    tree: Tree,
    num_categories: int,
    samples: int = 100_000,
    *,
    seed: int = 20261208,
    bit_source: Optional[BitSource] = None,
) -> SimulationResult:
    """用合成公平位做端到端蒙特卡洛验证（确定性种子）。"""
    if samples <= 0:
        raise ValueError("samples 必须为正整数")
    source = bit_source if bit_source is not None else make_random_bit_source(seed)
    counts = [0] * num_categories
    total_bits = 0
    attempts = 0
    retry_attempts = 0
    for _ in range(samples):
        # 每次产出一次调用 sample_tree；为了统计尝试/重试次数，这里内联循环
        while True:
            attempts += 1
            node: Tree = tree
            bits_this_attempt = 0
            while isinstance(node, Node):
                bit = source()
                if bit not in (0, 1):
                    raise ValueError(f"公平位源只能返回 0/1，收到 {bit!r}")
                bits_this_attempt += 1
                total_bits += 1
                node = node.left if bit == 0 else node.right
            if node.is_retry:
                retry_attempts += 1
                continue
            counts[node.index] += 1  # type: ignore[index]
            break
    return SimulationResult(
        samples=samples,
        category_counts=counts,
        total_bits=total_bits,
        attempts=attempts,
        retry_attempts=retry_attempts,
        empirical_probabilities=[Fraction(counts[i], samples) for i in range(num_categories)],
        empirical_bits_per_output=Fraction(total_bits, samples),
    )
