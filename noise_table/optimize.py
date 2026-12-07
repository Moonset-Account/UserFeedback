"""构造与最优成本求解。

两级策略：

1. :func:`exact_optimize` —— 小深度上的**可复算全局最优**。
   对高度 ``h`` 的子树维护 ``dp[h][计数向量 c] = (最小 K, 构造见证)``。
   递推：
   - 根直接是叶子：某标签独占 ``2**h`` 槽，``K=0``；
   - 根为内部节点：左右子树高度均为 ``h-1``，计数 ``c=cA+cB``，
     ``K = 2**h + K_A + K_B``（根这一层每个槽位多走一条边）。
   根层 ``h=L`` 的每个键对应一种网格计数分配；过滤满足逐类误差的向量后，
   取 ``K/N`` 最小者即题目字典序目标下的全局最优（先满足误差，再最小化
   计入重试的期望取位）。

2. :func:`heuristic_optimize` —— 任意深度的确定性兜底：在 ``N=1..2**L``
   上用整数区间可行性搜索计数向量，再用 :func:`pack_greedy` 打包并按精确
   成本精选。结果保证通过验收，但不声明最优。

:func:`brute_force_optimal` 是独立的暴力先知：枚举全部 ``m**(2**L)`` 个
深度 L 标签字并压缩成树，用于在测试与证书中交叉验证 DP。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Optional, Sequence

from .spec import InfeasibleSpecError, Spec, make_spec
from .tree import (
    Leaf,
    Node,
    Tree,
    compute_metrics,
    leaf_for_label,
    pack_greedy,
    tree_depth,
    tree_to_dict,
)

# ---------------------------------------------------------------------------
# 结果对象
# ---------------------------------------------------------------------------


@dataclass
class Plan:
    """一份可验收的构造结果。"""

    spec: Spec
    tree: Tree
    cost: Fraction                      # 计入重试后的期望取位数 B = K/N
    method: str                         # "exact-profile-dp" / "greedy-dyadic-pack"
    optimal: bool
    probabilities: tuple[Fraction, ...]
    counts: tuple[int, ...]             # 各类网格槽位 n_i
    retry_units: int
    N: int
    K: int
    certificate: dict[str, Any] = field(default_factory=dict)

    @property
    def uses_retry(self) -> bool:
        return self.retry_units > 0

    @property
    def cost_float(self) -> float:
        return float(self.cost)

    @property
    def acceptance(self) -> Fraction:
        return Fraction(self.N, self.spec.grid_size)

    @property
    def bits_per_attempt(self) -> Fraction:
        return Fraction(self.K, self.spec.grid_size)

    @property
    def expected_attempts(self) -> Fraction:
        return Fraction(self.spec.grid_size, self.N)

    def exact_probability(self, category: int) -> Fraction:
        """某类（含稀有类）在重试重启后的**确切**输出概率 ``n_i/N``。"""
        return self.probabilities[category]

    def verify(self, *, simulate: bool = False, samples: int = 100_000, seed: int = 20261208):
        # 延迟导入避免循环
        from .accept import accept_plan

        return accept_plan(self, simulate=simulate, samples=samples, seed=seed)

    def to_dict(self, *, exact_strings: bool = True) -> dict[str, Any]:
        def frac(x: Fraction) -> Any:
            return str(x) if exact_strings else float(x)

        return {
            "spec": self.spec.to_dict(),
            "method": self.method,
            "optimal": self.optimal,
            "uses_retry": self.uses_retry,
            "tree": tree_to_dict(self.tree),
            "cost": frac(self.cost),
            "cost_numerator": self.cost.numerator,
            "cost_denominator": self.cost.denominator,
            "K": self.K,
            "N": self.N,
            "counts": list(self.counts),
            "retry_units": self.retry_units,
            "probabilities": [frac(p) for p in self.probabilities],
            "acceptance": frac(self.acceptance),
            "bits_per_attempt": frac(self.bits_per_attempt),
            "expected_attempts": frac(self.expected_attempts),
            "certificate": _json_safe(self.certificate),
        }

    def to_json(self, indent: int | None = 2) -> str:
        import json

        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)


@dataclass
class OptimizationResult:
    feasible: bool
    plan: Optional[Plan]
    certificate: dict[str, Any]
    feasible_vectors: list[dict[str, Any]] = field(default_factory=list)

    def require_plan(self) -> Plan:
        if self.plan is None:
            diag = self.certificate.get("diagnostics", {})
            raise InfeasibleSpecError(
                "在给定最大深度与逐类误差上限下不存在可行的二叉决策树",
                diagnostics=diag,
            )
        return self.plan


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, Fraction):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (int, float, str, bool)) or obj is None:
        return obj
    return repr(obj)


# ---------------------------------------------------------------------------
# 可行性计数搜索（N 分母扫描 + 整数区间）
# ---------------------------------------------------------------------------


def feasible_count_vectors(spec: Spec) -> list[tuple[int, tuple[int, ...], list[tuple[Fraction, Fraction]]]]:
    """枚举所有满足逐类误差的 ``(N, n_i)`` 计数向量。

    返回 ``(N, n_tuple, per_category_interval)`` 列表，按 N 升序。
    其中 ``n_i`` 由区间下界起步、按容量分配余数得到（每个 N 给出一个可行
    代表向量；DP 本身会在根层枚举全部计数向量，这里主要供启发式与诊断）。

    当 ``spec.allow_retry=False`` 时只考虑 ``N = 2**L``（无重试）。
    """
    k = spec.num_categories
    grid = spec.grid_size
    n_values = (grid,) if not spec.allow_retry else range(1, grid + 1)
    out: list[tuple[int, tuple[int, ...], list[tuple[Fraction, Fraction]]]] = []
    for N in n_values:
        lows: list[int] = []
        highs: list[int] = []
        intervals: list[tuple[Fraction, Fraction]] = []
        ok = True
        for i in range(k):
            p = spec.targets[i]
            eps = spec.tolerances[i]
            lower = N * (p - eps)
            upper = N * (p + eps)
            lo = max(0, math.ceil(lower))
            hi = min(N, math.floor(upper))
            intervals.append((lower, upper))
            if lo > hi:
                ok = False
                break
            lows.append(lo)
            highs.append(hi)
        if not ok:
            continue
        sum_lo = sum(lows)
        sum_hi = sum(highs)
        if sum_lo > N or N > sum_hi:
            continue
        n = list(lows)
        rem = N - sum_lo
        for i in range(k):
            add = min(rem, highs[i] - n[i])
            n[i] += add
            rem -= add
            if rem == 0:
                break
        if rem != 0:  # pragma: no cover - 由 sum_hi>=N 保证不会发生
            continue
        out.append((N, tuple(n), intervals))
    return out


# ---------------------------------------------------------------------------
# 精确轮廓 DP
# ---------------------------------------------------------------------------

# 见证：("leaf", label) 或 ("split", cA, cB)
Witness = tuple[Any, ...]


def estimate_exact_work(spec: Spec) -> int:
    """估算 DP 内层二元组合次数（不含常数因子），用于自动选择策略。"""
    k = spec.num_categories
    total = 0
    for h in range(1, spec.max_depth + 1):
        # |dp[h-1]| = C(2^(h-1) + k, k)（m=k+1 个标签的组合数）
        size = math.comb((1 << (h - 1)) + k, k)
        total += size * size
    return total


def _witness_tie_key(w: Witness) -> tuple[Any, ...]:
    # 让同分分解的选择完全确定：split 按 (cA, cB) 字典序。
    if w[0] == "leaf":
        return (0, w[1])
    return (1, w[1], w[2])


def _reconstruct(tables: list[dict[tuple[int, ...], tuple[int, Witness]]], h: int,
                 c: tuple[int, ...], num_categories: int) -> Tree:
    _J, witness = tables[h][c]
    if witness[0] == "leaf":
        from .tree import leaf_for_label

        return leaf_for_label(witness[1], num_categories)
    _tag, cA, cB = witness
    return Node(
        _reconstruct(tables, h - 1, cA, num_categories),
        _reconstruct(tables, h - 1, cB, num_categories),
    )


def exact_optimize(
    spec: Spec,
    *,
    cross_check: bool = True,
    brute_word_limit: int = 200_000,
) -> OptimizationResult:
    """在 ``spec.max_depth`` 上求全局最优树，并附上可复算证书。

    该方法枚举 DP 轮廓的全部状态与组合；小深度（经验上 L<=4 对任意合理
    类别数，L=5 对 k<=3）可在秒级完成。
    """
    k = spec.num_categories
    L = spec.max_depth
    m = spec.num_labels

    # tables[h]: 计数向量 -> (最小 K, 见证)
    tables: list[dict[tuple[int, ...], tuple[int, Witness]]] = []
    base: dict[tuple[int, ...], tuple[int, Witness]] = {}
    for label in range(m):
        c = [0] * m
        c[label] = 1
        base[tuple(c)] = (0, ("leaf", label))
    tables.append(base)

    pair_combinations = 0
    for h in range(1, L + 1):
        prev = tables[h - 1]
        cur: dict[tuple[int, ...], tuple[int, Witness]] = {}
        block = 1 << h
        # 根即叶子：某标签独占整个块
        for label in range(m):
            c = [0] * m
            c[label] = block
            ct = tuple(c)
            cur[ct] = (0, ("leaf", label))
        for cA, (JA, _wA) in prev.items():
            for cB, (JB, _wB) in prev.items():
                pair_combinations += 1
                c = tuple(a + b for a, b in zip(cA, cB))
                J = block + JA + JB
                old = cur.get(c)
                witness: Witness = ("split", cA, cB)
                if old is None or J < old[0] or (
                    J == old[0] and _witness_tie_key(witness) < _witness_tie_key(old[1])
                ):
                    cur[c] = (J, witness)
        tables.append(cur)

    root_table = tables[L]
    profile_sizes = {h: len(tables[h]) for h in range(L + 1)}

    # 逐根计数向量筛选 + 选最优成本
    vector_records: list[dict[str, Any]] = []
    best: Optional[tuple[Fraction, tuple[int, ...], int, tuple[int, ...]]] = None
    for c, (J, _w) in root_table.items():
        n = c[:k]
        retry_units = c[k]
        N = sum(n)
        if N == 0:
            continue
        if not spec.allow_retry and retry_units != 0:
            continue
        probs = [Fraction(n[i], N) for i in range(k)]
        errs = [abs(probs[i] - spec.targets[i]) for i in range(k)]
        satisfied = all(errs[i] <= spec.tolerances[i] for i in range(k))
        record = {
            "counts": list(n),
            "retry_units": retry_units,
            "N": N,
            "K": J,
            "cost": str(Fraction(J, N)),
            "probabilities": [str(p) for p in probs],
            "absolute_errors": [str(e) for e in errs],
            "satisfies": satisfied,
        }
        vector_records.append(record)
        if not satisfied:
            continue
        cost = Fraction(J, N)
        # 成本相同时：优先接受槽位多（重试少），再按计数向量字典序，保证可复现
        rank_key = (cost, -N, c)
        if best is None or rank_key < best[0]:
            best = (rank_key, c, J, tuple(n))  # type: ignore[assignment]

    feasible_records = [r for r in vector_records if r["satisfies"]]
    certificate: dict[str, Any] = {
        "method": "exact-profile-dp",
        "depth_limit": L,
        "num_categories": k,
        "num_labels": m,
        "dp_profile_sizes": profile_sizes,
        "dp_pair_combinations": pair_combinations,
        "root_count_vectors_checked": len(vector_records),
        "feasible_count_vectors": len(feasible_records),
        "optimality_recurrence": (
            "dp_h(c)=min( [0 if c 为单标签纯向量], "
            "min_{cA+cB=c, sum cA=2^(h-1)} 2^h + dp_{h-1}(cA) + dp_{h-1}(cB})"
        ),
        "objective": "min K/N over count vectors satisfying |n_i/N - p_i| <= eps_i",
        "allow_retry": spec.allow_retry,
    }

    if best is None:
        certificate["diagnostics"] = {
            "reason": "no count vector satisfies all per-category tolerances",
            "depth_limit": L,
            "grid_size": spec.grid_size,
            "targets": [str(p) for p in spec.targets],
            "tolerances": [str(e) for e in spec.tolerances],
            "note": "可尝试增大 max_depth、放宽 tolerances，或检查是否允许 retry",
        }
        return OptimizationResult(
            feasible=False, plan=None, certificate=certificate, feasible_vectors=feasible_records
        )

    _rank, best_c, best_J, best_n = best
    tree = _reconstruct(tables, L, best_c, k)
    metrics = compute_metrics(tree, k, L)
    expected_cost = Fraction(best_J, sum(best_n))
    if metrics.expected_bits != expected_cost:
        raise RuntimeError(
            f"DP 成本与树度量不一致: DP={expected_cost}, tree={metrics.expected_bits}"
        )
    if tree_depth(tree) > L:
        raise RuntimeError("DP 重建树超过深度上限")

    plan = Plan(
        spec=spec,
        tree=tree,
        cost=metrics.expected_bits,
        method="exact-profile-dp",
        optimal=True,
        probabilities=tuple(metrics.probabilities),
        counts=tuple(best_n),
        retry_units=best_c[k],
        N=sum(best_n),
        K=best_J,
        certificate=certificate,
    )

    # 独立暴力交叉校验（仅在枚举量受限时）
    if cross_check:
        words = m ** spec.grid_size
        if words <= brute_word_limit:
            brute = brute_force_optimal(spec, word_limit=brute_word_limit)
            certificate["brute_force_cross_check"] = {
                "words_enumerated": brute.words_enumerated,
                "best_cost": str(brute.best_cost) if brute.best_cost is not None else None,
                "match": brute.best_cost == plan.cost,
            }
            if brute.best_cost is not None and brute.best_cost != plan.cost:
                raise RuntimeError(
                    f"DP 最优成本 {plan.cost} 与暴力枚举 {brute.best_cost} 不一致"
                )
        else:
            certificate["brute_force_cross_check"] = {
                "words_enumerated": words,
                "skipped": f"m**(2**L)={words} 超过上限 {brute_word_limit}",
                "match": None,
            }

    return OptimizationResult(feasible=True, plan=plan, certificate=certificate,
                               feasible_vectors=feasible_records)


# ---------------------------------------------------------------------------
# 独立暴力先知：枚举全部深度 L 标签字
# ---------------------------------------------------------------------------


@dataclass
class BruteForceResult:
    words_enumerated: int
    best_cost: Optional[Fraction]
    best_word: Optional[tuple[int, ...]] = None


def _compress_word_metrics(word: Sequence[int], L: int, m: int) -> tuple[int, int, tuple[int, ...], Tree]:
    """把长度 2**L 的标签字压缩为最大同色 dyadic 块树，返回 (K, N, counts, tree)。"""
    k = m - 1
    counts = [0] * m

    def build(start: int, size: int, depth: int) -> Tree:
        label = word[start]
        uniform = True
        for t in range(1, size):
            if word[start + t] != label:
                uniform = False
                break
        if uniform:
            counts[label] += size
            return leaf_for_label(label, k)
        half = size // 2
        return Node(build(start, half, depth + 1), build(start + half, half, depth + 1))

    tree = build(0, 1 << L, 0)
    K = 0
    N = 0
    # 直接用树度量复核 K/N
    metrics = compute_metrics(tree, k, L)
    K = metrics.K
    N = metrics.N
    return K, N, tuple(counts), tree


def brute_force_optimal(spec: Spec, *, word_limit: int = 200_000) -> BruteForceResult:
    """枚举 ``m ** 2**L`` 个深度 L 标签字并求最优成本（独立于 DP）。

    每个字先压缩成最简 dyadic 树再核算；这与“枚举所有树的展开”等价，
    因此其最小值就是全局最优。枚举量超过 ``word_limit`` 时抛出
    :class:`ValueError`，由调用方决定是否跳过。
    """
    k = spec.num_categories
    L = spec.max_depth
    m = spec.num_labels
    total_words = m ** spec.grid_size
    if total_words > word_limit:
        raise ValueError(
            f"暴力枚举量 {total_words} = {m}^{spec.grid_size} 超过 word_limit={word_limit}"
        )

    best_cost: Optional[Fraction] = None
    best_word: Optional[tuple[int, ...]] = None
    words = 0
    # itertools.product 惰性枚举
    import itertools

    for word in itertools.product(range(m), repeat=spec.grid_size):
        words += 1
        if not spec.allow_retry and any(label == k for label in word):
            continue
        K, N, counts, _tree = _compress_word_metrics(word, L, m)
        if N == 0:
            continue
        n = counts[:k]
        probs = (Fraction(n[i], N) for i in range(k))
        ok = True
        for i, p in enumerate(probs):
            if abs(p - spec.targets[i]) > spec.tolerances[i]:
                ok = False
                break
        if not ok:
            continue
        cost = Fraction(K, N)
        if best_cost is None or cost < best_cost:
            best_cost = cost
            best_word = tuple(word)
    return BruteForceResult(words_enumerated=words, best_cost=best_cost, best_word=best_word)


# ---------------------------------------------------------------------------
# 启发式构造
# ---------------------------------------------------------------------------


def _hamilton_vector(spec: Spec, N: int) -> Optional[tuple[int, ...]]:
    """Hamilton（最大余数）就近分配：``n_i`` 取 ``N*p_i`` 的 floor/ceil 且和为 N。"""
    k = spec.num_categories
    raw = [N * spec.targets[i] for i in range(k)]
    floors = [int(x.numerator // x.denominator) for x in raw]  # floor（x>=0）
    n = list(floors)
    rem = N - sum(n)
    fracs = [(raw[i] - floors[i], i) for i in range(k)]
    # 余数大的优先；并列取编号小者，保证确定性
    fracs.sort(key=lambda t: (-t[0], t[1]))
    for _frac, i in fracs[:rem]:
        n[i] += 1
    if sum(n) != N:  # pragma: no cover
        return None
    probs = [Fraction(n[i], N) for i in range(k)]
    if all(abs(probs[i] - spec.targets[i]) <= spec.tolerances[i] for i in range(k)):
        return tuple(n)
    return None


def candidate_vectors(spec: Spec) -> list[tuple[int, tuple[int, ...]]]:
    """返回去重后的可行 ``(N, n)`` 候选向量（区间代表 + Hamilton 就近向量）。"""
    seen: set[tuple[int, tuple[int, ...]]] = set()
    out: list[tuple[int, tuple[int, ...]]] = []
    for N, n, _iv in feasible_count_vectors(spec):
        key = (N, n)
        if key not in seen:
            seen.add(key)
            out.append(key)
        ham = _hamilton_vector(spec, N)
        if ham is not None:
            key2 = (N, ham)
            if key2 not in seen:
                seen.add(key2)
                out.append(key2)
    out.sort(key=lambda x: (x[0], x[1]))
    return out


def _shortlist_vectors(
    candidates: Sequence[tuple[int, tuple[int, ...]]],
    spec: Spec,
    max_score: int = 48,
) -> list[tuple[int, tuple[int, ...]]]:
    """从全部可行向量中挑出有代表性的一小批用于精确建塔评分。"""
    if len(candidates) <= max_score:
        return list(candidates)

    scored: list[tuple[float, int, tuple[int, ...]]] = []
    for N, n in candidates:
        worst = max(
            float(abs(Fraction(n[i], N) - spec.targets[i])) for i in range(spec.num_categories)
        )
        scored.append((worst, N, n))
    scored.sort(key=lambda r: (r[0], r[1], r[2]))
    picked: dict[tuple[int, tuple[int, ...]], tuple[int, tuple[int, ...]]] = {}
    # 1) 误差最紧的一批
    for _worst, N, n in scored[: max_score // 3]:
        picked[(N, n)] = (N, n)
    # 2) N 最小 / 最大 / 四分位等结构代表
    by_n = sorted(candidates, key=lambda r: (r[0], r[1]))
    indices = sorted(
        {0, len(by_n) - 1, len(by_n) // 4, len(by_n) // 2, 3 * len(by_n) // 4}
    )
    for idx in indices:
        item = by_n[idx]
        picked[item] = item
    # 3) 均匀步进抽样补足
    step = max(1, len(by_n) // max_score)
    for idx in range(0, len(by_n), step):
        item = by_n[idx]
        picked[item] = item
        if len(picked) >= max_score:
            break
    return list(picked.values())


def heuristic_optimize(spec: Spec, *, max_score: int = 48) -> OptimizationResult:
    """任意深度可用的确定性启发式构造（不保证最优）。

    对短list中的每个计数向量分别用两种确定性分裂策略建塔，按精确
    ``K/N`` 成本选优；最终返回的树与验收成本完全一致。
    """
    candidates = candidate_vectors(spec)
    if not candidates:
        return OptimizationResult(
            feasible=False,
            plan=None,
            certificate={
                "method": "greedy-dyadic-pack",
                "reason": "no feasible (N, n) count vector within depth and tolerances",
                "depth_limit": spec.max_depth,
                "grid_size": spec.grid_size,
            },
        )

    shortlist = _shortlist_vectors(candidates, spec, max_score=max_score)
    best: Optional[Plan] = None
    scored_records: list[dict[str, Any]] = []
    for N, n in shortlist:
        retry_units = spec.grid_size - N
        counts = n + (retry_units,)
        for strategy in ("concentrate", "proportional"):
            tree = pack_greedy(counts, spec.max_depth, strategy=strategy)
            metrics = compute_metrics(tree, spec.num_categories, spec.max_depth)
            plan = Plan(
                spec=spec,
                tree=tree,
                cost=metrics.expected_bits,
                method=f"greedy-dyadic-pack[{strategy}]",
                optimal=False,
                probabilities=tuple(metrics.probabilities),
                counts=tuple(n),
                retry_units=retry_units,
                N=N,
                K=metrics.K,
                certificate={
                    "method": "greedy-dyadic-pack",
                    "split_strategy": strategy,
                    "candidate_N": N,
                    "candidate_count": n,
                    "scored_candidates": len(shortlist),
                    "total_feasible_vectors": len(candidates),
                },
            )
            scored_records.append(
                {
                    "N": N,
                    "strategy": strategy,
                    "cost": str(plan.cost),
                    "uses_retry": retry_units > 0,
                }
            )
            if (
                best is None
                or plan.cost < best.cost
                or (
                    plan.cost == best.cost
                    and (N > best.N or (N == best.N and n < best.counts))
                )
            ):
                best = plan

    assert best is not None
    best.certificate["scored"] = scored_records
    best.certificate["total_feasible_vectors"] = len(candidates)
    return OptimizationResult(feasible=True, plan=best, certificate=best.certificate)


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------


def build_plan(
    spec: Spec | Sequence[Any] | None = None,
    *,
    targets: Sequence[Any] | None = None,
    max_depth: int = 4,
    tolerances: Any = None,
    counts: Sequence[int] | None = None,
    method: str = "auto",
    allow_retry: bool = True,
    name: str = "",
    pair_budget: int = 3_000_000,
    cross_check: bool = True,
) -> Plan:
    """构造满足误差约束且成本尽量低的决策树。

    参数既可以直接传 :class:`Spec`（第一个位置参数），也可以用
    ``targets=..., max_depth=..., tolerances=...`` 或 ``counts=...`` 便捷构造。

    ``method``:

    * ``"auto"``：DP 组合工作量在 ``pair_budget`` 内时用精确最优，否则用启发式；
    * ``"exact"``：强制精确 DP（小深度可复算最优）；
    * ``"greedy"``：强制启发式打包。

    无解时抛 :class:`InfeasibleSpecError`。
    """
    if isinstance(spec, Spec):
        sp = spec
    else:
        sp = make_spec(
            targets=targets if spec is None else spec,
            max_depth=max_depth,
            tolerances=tolerances,
            counts=counts,
            name=name,
            allow_retry=allow_retry,
        )
    if method == "auto":
        work = estimate_exact_work(sp)
        use_exact = work <= pair_budget
        result = exact_optimize(sp, cross_check=cross_check) if use_exact else heuristic_optimize(sp)
        if not result.feasible and use_exact:
            # 精确 DP 已穷举，无解就是真无解；不必再启发式。
            pass
    elif method == "exact":
        result = exact_optimize(sp, cross_check=cross_check)
    elif method == "greedy":
        result = heuristic_optimize(sp)
    else:
        raise ValueError(f"未知 method={method!r}，可选 'auto'/'exact'/'greedy'")
    return result.require_plan()


# 语义别名
construct = build_plan
exact_optimal = exact_optimize
heuristic_plan = heuristic_optimize


# ---------------------------------------------------------------------------
# 重试必要性分析与稀有结果的确切概率
# ---------------------------------------------------------------------------


@dataclass
class RetryAnalysis:
    """对照“允许重试”与“强制无重试”的精确最优结果。"""

    spec: Spec
    with_retry: OptimizationResult
    without_retry: OptimizationResult
    retry_required_for_feasibility: bool

    @property
    def exact_probabilities(self) -> tuple[Fraction, ...]:
        """允许重试时最优计划中各类的**确切**输出概率 ``P_i = n_i/N``。"""
        assert self.with_retry.plan is not None
        return self.with_retry.plan.probabilities

    def exact_probability(self, category: int) -> Fraction:
        return self.exact_probabilities[category]

    def to_dict(self) -> dict[str, Any]:
        wr = self.with_retry.plan
        nr = self.without_retry.plan
        return {
            "retry_required_for_feasibility": self.retry_required_for_feasibility,
            "with_retry_feasible": self.with_retry.feasible,
            "without_retry_feasible": self.without_retry.feasible,
            "with_retry_cost": str(wr.cost) if wr else None,
            "without_retry_cost": str(nr.cost) if nr else None,
            "exact_probabilities": [str(p) for p in self.exact_probabilities]
            if self.with_retry.feasible
            else None,
            "with_retry_certificate": _json_safe(self.with_retry.certificate),
            "without_retry_certificate": _json_safe(self.without_retry.certificate),
        }


def analyze_retry_requirement(spec: Spec, *, cross_check: bool = True) -> RetryAnalysis:
    """分别在允许/禁止重试下运行精确 DP，判定稀有结果是否“只能靠重试达标”。

    判定标准是题面约束的全局可行性：若禁止重试（``N = 2**L`` 的 dyadic
    网格）时不存在满足全部逐类误差的树，而允许重试时存在，则重试是达成
    精度的必要手段；此时返回的最优计划携带每个类别（含稀有类）的精确
    有理数概率。
    """
    spec_retry = spec if spec.allow_retry else Spec(
        targets=spec.targets,
        tolerances=spec.tolerances,
        max_depth=spec.max_depth,
        name=spec.name,
        allow_retry=True,
    )
    spec_no_retry = Spec(
        targets=spec.targets,
        tolerances=spec.tolerances,
        max_depth=spec.max_depth,
        name=spec.name,
        allow_retry=False,
    )
    with_retry = exact_optimize(spec_retry, cross_check=cross_check)
    without_retry = exact_optimize(spec_no_retry, cross_check=cross_check)
    required = with_retry.feasible and not without_retry.feasible
    return RetryAnalysis(
        spec=spec,
        with_retry=with_retry,
        without_retry=without_retry,
        retry_required_for_feasibility=required,
    )


def exact_rare_probability(spec: Spec, category: int) -> Fraction:
    """返回给定类别在（重试使能的）精确最优计划下的确切概率。

    典型用途：稀有结果在 ``L`` 位 dyadic 网格下无法满足误差，只能通过
    重试重归一化逼近目标；本函数返回构造树实际给出的精确分数 ``n_i/N``。
    """
    result = exact_optimize(spec, cross_check=False)
    plan = result.require_plan()
    if not (0 <= category < spec.num_categories):
        raise IndexError(f"类别下标 {category} 越界（共 {spec.num_categories} 类）")
    return plan.probabilities[category]


def optimal_cost(spec: Spec | None = None, **kwargs: Any) -> Fraction:
    """小深度可复算最优成本的快捷函数：返回精确 DP 的 ``K/N``。"""
    sp = spec if isinstance(spec, Spec) else make_spec(**kwargs)
    result = exact_optimize(sp, cross_check=False)
    return result.require_plan().cost
