"""实际使用的线性分片方案及其可还原性判定。

输入约定（与题面一致）：

* ``prime``：素数 ``p``，所有运算在 ``F_p`` 中进行；
* ``matrix``：``n × w`` 整数矩阵 ``M``，第 ``i`` 行对应一份分片；
* ``holders``：长度 ``n`` 的持有人名单，``holders[i]`` 是第 ``i`` 行的持有人，
  同一持有人可出现多次（一人多行）；
* 分片生成公式：

  .. math::
      y_i = M_{i0}\\,s + \\sum_{j=1}^{w-1} M_{ij}\\,r_j \\pmod p

  其中 ``s`` 是秘密（第一列系数），``r_1,\\dots,r_{w-1}`` 是一次分片时
  选取、对所有行共用的随机材料（其余列）。当 ``w=2`` 时就是
  “第一列乘秘密、余列乘一个本次分片共用的随机数”。

* ``random_layout="single_random"`` 是对题面字面读法的兼容模式：
  所有余列都乘同一个随机标量 ``r``，此时有效随机系数为
  ``b_i = Σ_{j≥1} M_{ij}``，代数判定在有效矩阵 ``[M[:,0], b]`` 上进行。

对参与方集合 ``S``，设其持有的行下标为 ``R``：

* 能还原 ``s`` ⇔ 存在系数 ``c`` 使 ``cᵀ M_R = (1,0,…,0)``；
  此时 :meth:`LinearSharingScheme.coefficients_for` 返回一组规范特解；
* 不能还原 ⇔ 存在核向量 ``z`` 满足 ``M_R z = 0`` 且 ``z_0 ≠ 0``。
  归一化 ``z_0=1`` 后，输入 ``A=(s=0, 随机=0)`` 与
  ``B=(s=1, 随机=z[1:])`` 在 ``R`` 上的所见份额完全相同，
  而秘密不同——这就是供保管员手算复核的两组输入。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence, Tuple

from .condition import Condition, parse_condition  # noqa: F401  (re-export convenience)
from .field import is_prime, modinv, solve_linear

__all__ = [
    "Coefficients",
    "SharingInput",
    "IndistinguishabilityWitness",
    "LinearSharingScheme",
    "SchemeError",
    "ReconstructionError",
]

MAX_PARTIES = 12


class SchemeError(ValueError):
    """分片方案输入不合法。"""


class ReconstructionError(ValueError):
    """请求还原一个数学上不能还原秘密的集合。"""


@dataclass(frozen=True)
class Coefficients:
    """某个参与方集合的还原组合系数（按行对齐）。"""

    prime: int
    subset: Tuple[str, ...]
    row_indices: Tuple[int, ...]
    labels: Tuple[str, ...]
    coefficients: Tuple[int, ...]
    identity: Tuple[int, ...]
    rank: int

    def combine(self, observed_shares: Sequence[int]) -> int:
        """用本组系数组合给定份额（顺序与 ``row_indices`` 对齐），返回秘密。"""
        if len(observed_shares) != len(self.coefficients):
            raise ValueError("observed_shares 长度与系数行数不一致")
        return (
            sum(c * (int(y) % self.prime)
                for c, y in zip(self.coefficients, observed_shares))
            % self.prime
        )

    def expression(self) -> str:
        terms = " + ".join(
            f"{c}·份额[{label}]" for c, label in zip(self.coefficients, self.labels)
        )
        return f"{terms} ≡ 秘密 (mod {self.prime})"

    def to_dict(self) -> dict:
        return {
            "prime": self.prime,
            "subset": list(self.subset),
            "row_indices": list(self.row_indices),
            "labels": list(self.labels),
            "coefficients": list(self.coefficients),
            "identity": list(self.identity),
            "rank": self.rank,
            "expression": self.expression(),
        }


@dataclass(frozen=True)
class SharingInput:
    """一次完整分片的输入与全部行份额。"""

    tag: str
    secret: int
    randomness: Tuple[int, ...]
    shares: Tuple[int, ...]
    row_labels: Tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "tag": self.tag,
            "secret": self.secret,
            "randomness": list(self.randomness),
            "shares": list(self.shares),
            "row_labels": list(self.row_labels),
        }


@dataclass(frozen=True)
class IndistinguishabilityWitness:
    """不可还原集合的“秘密不同、所见份额相同”双输入见证。"""

    subset: Tuple[str, ...]
    row_indices: Tuple[int, ...]
    seen_labels: Tuple[str, ...]
    prime: int
    relation: Tuple[int, ...]
    relation_names: Tuple[str, ...]
    input_a: SharingInput
    input_b: SharingInput
    seen_shares_a: Tuple[int, ...]
    seen_shares_b: Tuple[int, ...]
    manual_checks: Tuple[str, ...]

    @property
    def seen_equal(self) -> bool:
        return self.seen_shares_a == self.seen_shares_b

    def to_dict(self) -> dict:
        return {
            "subset": list(self.subset),
            "row_indices": list(self.row_indices),
            "seen_labels": list(self.seen_labels),
            "prime": self.prime,
            "kernel_relation": {
                "vector": list(self.relation),
                "coordinate_names": list(self.relation_names),
                "equation": "M_R · z ≡ 0 (mod p)，且 z[0]=1（秘密坐标差为 1）",
            },
            "input_a": self.input_a.to_dict(),
            "input_b": self.input_b.to_dict(),
            "seen_shares_a": list(self.seen_shares_a),
            "seen_shares_b": list(self.seen_shares_b),
            "seen_equal": self.seen_equal,
            "manual_checks": list(self.manual_checks),
        }


class LinearSharingScheme:
    """线性分片方案（矩阵 + 行持有人 + 素数）。"""

    def __init__(
        self,
        prime: int,
        matrix: Sequence[Sequence[int]],
        holders: Sequence[str],
        parties: Optional[Sequence[str]] = None,
        random_layout: str = "independent",
        max_parties: int = MAX_PARTIES,
    ) -> None:
        if isinstance(prime, bool) or not isinstance(prime, int) or not is_prime(prime):
            raise SchemeError(f"prime 必须是素数，收到 {prime!r}")
        self.p = prime

        if random_layout not in ("independent", "single_random"):
            raise SchemeError(
                "random_layout 只支持 'independent'（每个余列一个共用随机坐标）"
                "或 'single_random'（所有余列乘同一个随机数）"
            )
        self.random_layout = random_layout

        raw = [list(row) for row in matrix]
        if not raw:
            raise SchemeError("matrix 至少要有一行")
        width = len(raw[0])
        if width < 1:
            raise SchemeError("matrix 至少要有一列（第一列为秘密系数）")
        for i, row in enumerate(raw):
            if len(row) != width:
                raise SchemeError(f"矩阵第 {i} 行长度 {len(row)} 与首行宽度 {width} 不一致")
            for j, value in enumerate(row):
                if isinstance(value, bool) or not isinstance(value, int):
                    raise SchemeError(f"矩阵元素必须是整数，位置 ({i},{j}) 收到 {value!r}")
                raw[i][j] = value % prime
        self.matrix: Tuple[Tuple[int, ...], ...] = tuple(tuple(row) for row in raw)
        self.n_rows = len(self.matrix)
        self.width = width

        holders_list = list(holders)
        if len(holders_list) != self.n_rows:
            raise SchemeError(
                f"holders 长度 {len(holders_list)} 与矩阵行数 {self.n_rows} 不一致"
            )
        for i, holder in enumerate(holders_list):
            if not isinstance(holder, str) or not holder.strip():
                raise SchemeError(f"第 {i} 行的持有人必须是非空字符串，收到 {holder!r}")
        self.holders: Tuple[str, ...] = tuple(h.strip() for h in holders_list)

        if parties is None:
            roster = list(dict.fromkeys(self.holders))
        else:
            roster = []
            for name in parties:
                if not isinstance(name, str) or not name.strip():
                    raise SchemeError(f"参与方名称必须是非空字符串，收到 {name!r}")
                name = name.strip()
                if name not in roster:
                    roster.append(name)
            for holder in self.holders:
                if holder not in roster:
                    # 持有人必然是名单中的参与方；自动补到名单末尾而非静默丢行
                    roster.append(holder)
        if len(roster) > max_parties:
            raise SchemeError(
                f"本题验收名单不超过 {max_parties} 方，当前有 {len(roster)} 方；"
                "请缩小名单或显式调大 max_parties"
            )
        self.parties: Tuple[str, ...] = tuple(roster)
        self._party_set = frozenset(self.parties)
        self.rows_by_party: dict = {
            party: tuple(i for i, h in enumerate(self.holders) if h == party)
            for party in self.parties
        }

        # 代数判定实际使用的有效矩阵与坐标数
        if random_layout == "independent":
            self.effective_matrix: Tuple[Tuple[int, ...], ...] = self.matrix
            self.algebra_width = self.width
            self.random_dim = self.width - 1
            self.coordinate_names = ("secret",) + tuple(f"r{j}" for j in range(1, width))
        else:
            eff = tuple(
                (row[0], sum(row[1:]) % prime) for row in self.matrix
            )
            self.effective_matrix = eff
            self.algebra_width = 2
            self.random_dim = 1
            self.coordinate_names = ("secret", "r")

    # ------------------------------------------------------------------
    # 行 / 集合工具
    # ------------------------------------------------------------------
    def extend_roster(self, names: Sequence[str]) -> None:
        """把名单中尚未登记的参与方补入方案（新方持有 0 行）。

        验收编排会把审批条件里引用、但不是任何行持有人的参与方合并进
        枚举名单；这些方不贡献任何矩阵行，可还原集合不因他们改变。
        """
        for name in names:
            if name not in self._party_set:
                self.parties = self.parties + (name,)
                self._party_set = frozenset(self.parties)
                self.rows_by_party[name] = ()

    def rows_for(self, subset: Sequence[str]) -> Tuple[int, ...]:
        """返回参与方集合 ``subset`` 持有的全部矩阵行下标（按矩阵行序）。"""
        names = tuple(subset)
        for name in names:
            if name not in self._party_set:
                raise SchemeError(
                    f"参与方 {name!r} 不在名单 {list(self.parties)} 中"
                )
        present = frozenset(names)
        return tuple(i for i, holder in enumerate(self.holders) if holder in present)

    def labels_for_rows(self, row_indices: Sequence[int]) -> Tuple[str, ...]:
        return tuple(f"行{i}:{self.holders[i]}" for i in row_indices)

    def share(self, secret: int, randomness: Sequence[int]) -> Tuple[int, ...]:
        """按题面公式生成全部行的份额（用于合成数据与端到端复核）。"""
        s = int(secret) % self.p
        r = [int(x) % self.p for x in randomness]
        if len(r) != self.random_dim:
            raise SchemeError(
                f"randomness 长度应为 {self.random_dim}（布局 {self.random_layout}），"
                f"收到 {len(r)}"
            )
        shares = []
        for row in self.matrix:
            if self.random_layout == "independent":
                value = row[0] * s + sum(row[j + 1] * r[j] for j in range(self.width - 1))
            else:
                shared_r = r[0]
                value = row[0] * s + shared_r * sum(row[1:])
            shares.append(value % self.p)
        return tuple(shares)

    def reconstruct_secret(
        self, subset: Sequence[str], observed_shares: Sequence[int]
    ) -> int:
        """用 :meth:`coefficients_for` 的系数组合实际份额，还原秘密。"""
        coeff = self.coefficients_for(subset)
        if coeff is None:
            raise ReconstructionError(f"集合 {tuple(subset)} 不能还原秘密")
        rows = coeff.row_indices
        if isinstance(observed_shares, Mapping):
            ys = [int(observed_shares[i]) % self.p for i in rows]
        else:
            ys = [int(y) % self.p for y in observed_shares]
            if len(ys) != len(rows):
                raise ValueError(
                    f"observed_shares 长度 {len(ys)} 与集合行数 {len(rows)} 不一致"
                )
        return sum(c * y for c, y in zip(coeff.coefficients, ys)) % self.p

    # ------------------------------------------------------------------
    # 可还原性与组合系数
    # ------------------------------------------------------------------
    def coefficients_for(self, subset: Sequence[str]) -> Optional[Coefficients]:
        """若 ``subset`` 能还原秘密，返回一组组合系数；否则返回 ``None``。"""
        rows = self.rows_for(subset)
        a = [self.effective_matrix[i] for i in rows]
        r_count = len(rows)
        d = self.algebra_width
        target = [1] + [0] * (d - 1)

        # 方程：对每个有效坐标 j，Σ_i A[i][j] c_i = target[j]
        coeffs = [[a[i][j] for i in range(r_count)] for j in range(d)]
        ok, c = solve_linear(coeffs, target, self.p, n_vars=r_count)
        if not ok or c is None:
            return None
        c = tuple(x % self.p for x in c)
        identity = tuple(
            sum(c[i] * a[i][j] for i in range(r_count)) % self.p for j in range(d)
        )
        if identity != tuple(target):
            raise RuntimeError("组合系数恒等式校验失败（内部错误）")
        rank = len(_rref_pivots(a, self.p))
        return Coefficients(
            prime=self.p,
            subset=tuple(subset),
            row_indices=rows,
            labels=self.labels_for_rows(rows),
            coefficients=c,
            identity=identity,
            rank=rank,
        )

    def can_reconstruct(self, subset: Sequence[str]) -> bool:
        return self.coefficients_for(subset) is not None

    # ------------------------------------------------------------------
    # 不可还原见证
    # ------------------------------------------------------------------
    def witness_for(self, subset: Sequence[str]) -> IndistinguishabilityWitness:
        """为不能还原的集合构造“秘密不同、所见份额相同”的输入对。

        构造方式：在有效矩阵 ``A`` 上求核向量 ``z`` 并令 ``z[0]=1``
        （秘密坐标差归一化为 1）。输入 A 取秘密 0、随机材料全 0；
        输入 B 取秘密 1、随机材料为 ``z[1:]``。于是 ``A_R z = 0``，
        两个输入在该集合所见行上的份额全部相同。
        """
        rows = self.rows_for(subset)
        a = [self.effective_matrix[i] for i in rows]
        r_count = len(rows)
        d = self.algebra_width

        # 令 z[0] = 1，解 A[:,1:] z_rest = -A[:,0]
        rest_coeffs = [[a[i][j] for j in range(1, d)] for i in range(r_count)]
        rest_rhs = [(-a[i][0]) % self.p for i in range(r_count)]
        ok, z_rest = solve_linear(
            rest_coeffs, rest_rhs, self.p, n_vars=d - 1
        )
        if not ok or z_rest is None:
            raise SchemeError(
                f"集合 {tuple(subset)} 实际上可以还原秘密，无需构造不可还原见证"
            )
        relation = [1] + [x % self.p for x in z_rest]
        relation_t = tuple(relation)

        # 显式核验核关系 A_R · z = 0
        for i in range(r_count):
            value = sum(a[i][j] * relation[j] for j in range(d)) % self.p
            if value != 0:
                raise RuntimeError("见证核关系校验失败（内部错误）")

        if self.random_layout == "independent":
            random_a: Tuple[int, ...] = tuple(0 for _ in range(self.random_dim))
            random_b: Tuple[int, ...] = relation_t[1:]
            names = self.coordinate_names
        else:
            random_a = (0,)
            random_b = (relation_t[1],)
            names = self.coordinate_names

        shares_a = self.share(0, random_a)
        shares_b = self.share(1, random_b)
        seen_a = tuple(shares_a[i] for i in rows)
        seen_b = tuple(shares_b[i] for i in rows)
        if seen_a != seen_b:
            raise RuntimeError("见证的所见份额不一致（内部错误）")

        labels = self.labels_for_rows(rows)
        input_a = SharingInput(
            tag="输入A（秘密=0）",
            secret=0,
            randomness=random_a,
            shares=shares_a,
            row_labels=self.labels_for_rows(tuple(range(self.n_rows))),
        )
        input_b = SharingInput(
            tag="输入B（秘密=1）",
            secret=1,
            randomness=random_b,
            shares=shares_b,
            row_labels=self.labels_for_rows(tuple(range(self.n_rows))),
        )

        manual = []
        for pos, row_idx in enumerate(rows):
            row = self.matrix[row_idx]
            holder = self.holders[row_idx]
            if self.random_layout == "independent":
                terms = [f"{row[j]}×{relation_t[j]}" for j in range(self.width)]
                value = sum(row[j] * relation_t[j] for j in range(self.width)) % self.p
                manual.append(
                    f"行{row_idx}（持有人 {holder}）: "
                    + " + ".join(terms)
                    + f" ≡ {value} ≡ 0 (mod {self.p})"
                )
            else:
                tail_sum = sum(row[1:]) % self.p
                terms = [f"{row[0]}×1", f"(Σ余列={tail_sum})×{relation_t[1]}"]
                value = (row[0] * 1 + tail_sum * relation_t[1]) % self.p
                manual.append(
                    f"行{row_idx}（持有人 {holder}）: "
                    + " + ".join(terms)
                    + f" ≡ {value} ≡ 0 (mod {self.p})；"
                    f"原始余列系数 {list(row[1:])} 同乘随机数 {relation_t[1]}"
                )

        return IndistinguishabilityWitness(
            subset=tuple(subset),
            row_indices=rows,
            seen_labels=labels,
            prime=self.p,
            relation=relation_t,
            relation_names=tuple(names),
            input_a=input_a,
            input_b=input_b,
            seen_shares_a=seen_a,
            seen_shares_b=seen_b,
            manual_checks=tuple(manual) if manual else (
                f"（空集合：未持有任何行；在 mod {self.p} 下所见份额为空序列，"
                "两组输入的所见份额完全相同）",
            ),
        )


def _rref_pivots(a: Sequence[Sequence[int]], p: int) -> List[int]:
    from .field import rref

    if not a:
        return []
    _, pivots, _ = rref(a, p)
    return pivots
