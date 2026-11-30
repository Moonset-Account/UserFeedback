"""有限整数域上的线性等式求解器（仅依赖标准库）。

约束形式为整数线性等式::

    sum(coeff[i] * x[i] for i in range(n)) = rhs

其中每个变量 ``x[i]`` 取有限整数域 ``domains[i] = [lo, hi]`` 中的值。
本模块规模面向至多 12 个未知原始值，采用：

1. 约束传播：按线性组合的最小/最大可达和剪枝，单剩余变量时做整除判定；
2. MRV（最小域优先）变量选择 + 回溯枚举；
3. 分支定界求线性目标的最小 / 最大值，并返回达到端点的完整赋值。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


class SolverError(ValueError):
    """求解前输入不合法（如空域、域过大且无约束等）。"""


@dataclass(frozen=True)
class Equation:
    """一条线性等式：``sum(coeff[i] * x[i]) = rhs``。"""

    coeff: dict[int, int]
    rhs: int
    tag: object = None

    def value(self, assignment: dict[int, int]) -> int:
        return sum(c * assignment[i] for i, c in self.coeff.items())


def _floor_div(a: int, b: int) -> int:
    """b > 0 时的数学向下取整除法。"""
    return -((-a) // b) if a < 0 else a // b


def _ceil_div(a: int, b: int) -> int:
    """b > 0 时的数学向上取整除法。"""
    return -((-a) // b) if a > 0 else (a + b - 1) // b


class LinearSystem:
    """有限整数域线性等式系统。"""

    def __init__(self, domains: list[tuple[int, int]]):
        self.domains: list[list[int]] = []
        for dom in domains:
            low, high = dom
            if not isinstance(low, int) or not isinstance(high, int):
                raise SolverError("变量域端点必须为整数")
            if low > high:
                raise SolverError("变量域为空区间")
            self.domains.append([low, high])
        self.equations: list[Equation] = []

    # ------------------------------------------------------------------ #
    # 构造
    # ------------------------------------------------------------------ #
    def add_equation(
        self,
        coeff: dict[int, int],
        rhs: int,
        tag: object = None,
    ) -> None:
        clean = {i: c for i, c in coeff.items() if c != 0}
        for i in clean:
            if not 0 <= i < len(self.domains):
                raise SolverError(f"等式引用了不存在的变量下标 {i}")
        if not clean:
            if rhs != 0:
                # 0 = 非零，永假；保留等式让传播阶段统一报矛盾。
                self.equations.append(Equation({}, rhs, tag))
            return
        self.equations.append(Equation(clean, rhs, tag))

    # ------------------------------------------------------------------ #
    # 传播
    # ------------------------------------------------------------------
    def _bounds(self, eq: Equation, domains: list[list[int]]):
        """返回等式在当前域下的最小/最大可达和，以及固定变量贡献。"""

        low_sum = high_sum = 0
        fixed = 0
        free: list[int] = []
        for i, c in eq.coeff.items():
            lo, hi = domains[i]
            if lo == hi:
                fixed += c * lo
            else:
                free.append(i)
                if c > 0:
                    low_sum += c * lo
                    high_sum += c * hi
                else:
                    low_sum += c * hi
                    high_sum += c * lo
        return low_sum + fixed, high_sum + fixed, fixed, free

    def _propagate(
        self, domains: list[list[int]]
    ) -> Optional[list[Equation]]:
        """反复传播直到不动点。

        无矛盾时返回 None；矛盾时返回参与判定的矛盾等式列表（非空，
        调用方可取其 tag）。注意：无矛盾只代表当前域与等式相容，仍
        可能需要回溯枚举才能实例化。
        """

        changed = True
        while changed:
            changed = False
            for eq in self.equations:
                low, high, fixed, free = self._bounds(eq, domains)
                # low/high 已含 fixed，直接比较可达区间与 rhs。
                if eq.rhs < low or eq.rhs > high:
                    return [eq]
                if len(free) == 0:
                    if fixed != eq.rhs:
                        return [eq]
                    continue
                target = eq.rhs - fixed
                if len(free) == 1:
                    i = free[0]
                    c = eq.coeff[i]
                    # c * x_i = target，要求整除且落入当前域。
                    if target % c != 0:
                        return [eq]
                    val = target // c
                    lo, hi = domains[i]
                    if not (lo <= val <= hi):
                        return [eq]
                    if lo != val or hi != val:
                        domains[i] = [val, val]
                        changed = True
                    continue
                # 多自由变量：对每个变量用其余变量的极值收紧域。
                for i in free:
                    c = eq.coeff[i]
                    lo, hi = domains[i]
                    if c > 0:
                        others_low = low - c * lo
                        others_high = high - c * hi
                        new_lo = max(lo, _ceil_div(eq.rhs - others_high, c))
                        new_hi = min(hi, _floor_div(eq.rhs - others_low, c))
                    else:
                        d = -c  # d > 0，c * x = -d * x
                        others_low = low - c * hi
                        others_high = high - c * lo
                        # others_low <= rhs + d*x <= others_high
                        new_lo = max(lo, _ceil_div(others_low - eq.rhs, d))
                        new_hi = min(hi, _floor_div(others_high - eq.rhs, d))
                    if new_lo > new_hi:
                        return [eq]
                    if new_lo != lo or new_hi != hi:
                        domains[i] = [new_lo, new_hi]
                        changed = True
        return None

    # ------------------------------------------------------------------ #
    # 回溯
    # ------------------------------------------------------------------
    def _search(
        self,
        domains: list[list[int]],
        objective: Optional[dict[int, int]],
        minimize: bool,
        bound: list[Optional[int]],
    ) -> Optional[dict[int, int]]:
        violated = self._propagate(domains)
        if violated is not None:
            return None

        if all(lo == hi for lo, hi in domains):
            assignment = {i: lo for i, (lo, hi) in enumerate(domains)}
            # 末端复核：完整赋值必须逐条满足全部等式。
            for eq in self.equations:
                if eq.value(assignment) != eq.rhs:
                    return None
            if objective:
                val = sum(c * assignment[i] for i, c in objective.items())
                if bound[0] is not None:
                    if minimize and val >= bound[0]:
                        return None
                    if not minimize and val <= bound[0]:
                        return None
                bound[0] = val
            return assignment

        # 分支定界：用目标在当前域上的极值提前剪枝。
        if objective and bound[0] is not None:
            obj_low = obj_high = 0
            for i, c in objective.items():
                lo, hi = domains[i]
                if c > 0:
                    obj_low += c * lo
                    obj_high += c * hi
                else:
                    obj_low += c * hi
                    obj_high += c * lo
            if minimize and obj_low >= bound[0]:
                return None
            if not minimize and obj_high <= bound[0]:
                return None

        # 变量选择：MRV 为主；优化时同域大小优先目标系数大的变量，
        # 让分支定界的界尽早收紧。
        undecided = [i for i, (lo, hi) in enumerate(domains) if lo != hi]
        if objective is not None:
            idx = min(
                undecided,
                key=lambda i: (
                    domains[i][1] - domains[i][0],
                    -abs(objective.get(i, 0)),
                ),
            )
        else:
            idx = min(undecided, key=lambda i: domains[i][1] - domains[i][0])
        lo, hi = domains[idx]

        # 取值顺序按优化方向引导：让首个完整可行解尽量接近目标端点，
        # 后续兄弟分支才能被内部目标极值剪枝大量跳过。
        if objective is not None and idx in objective:
            c = objective[idx]
            ascending = (minimize and c > 0) or (not minimize and c < 0)
            values = range(lo, hi + 1) if ascending else range(hi, lo - 1, -1)
        else:
            values = range(lo, hi + 1)

        best: Optional[dict[int, int]] = None
        for v in values:
            child = [d[:] for d in domains]
            child[idx] = [v, v]
            found = self._search(child, objective, minimize, bound)
            if found is None:
                continue
            if objective is None:
                # 可行性搜索：任一完整可行赋值即可。
                return found
            # 优化搜索：继续枚举兄弟分支，让 bound 收敛到全局端点。
            best = found
        return best

    # ------------------------------------------------------------------ #
    # 对外 API
    # ------------------------------------------------------------------ #
    def check_feasible(self) -> tuple[bool, Optional[dict[int, int]], list]:
        """可解性判定。

        返回 ``(是否可解, 一组可行赋值（可解时）, 矛盾等式标签列表)``。
        """

        if not self.domains:
            for eq in self.equations:
                if eq.rhs != 0 or eq.coeff:
                    return False, None, [eq.tag]
            return True, {}, []
        domains = [d[:] for d in self.domains]
        found = self._search(domains, None, True, [None])
        if found is None:
            violated = self._propagate([d[:] for d in self.domains]) or []
            tags = [eq.tag for eq in violated]
            return False, None, tags
        return True, found, []

    def _constant_objective_value(
        self, objective: dict[int, int]
    ) -> Optional[int]:
        """若目标向量是某条等式左端系数的整数倍，返回其常数值，否则 None。

        即存在等式 ``a·x = b`` 与整数 ``k`` 使 ``objective = k·a``，
        此时可行集上目标恒等于 ``k·b``。覆盖单等式决定目标的常见回放
        场景；多等式线性表出的一般情形仍交给分支定界。
        """

        for eq in self.equations:
            if not eq.coeff:
                continue
            if set(eq.coeff) != set(objective):
                continue
            base = next(iter(eq.coeff))
            if eq.coeff[base] == 0 or objective[base] % eq.coeff[base] != 0:
                continue
            k = objective[base] // eq.coeff[base]
            if all(objective.get(i, 0) == k * c for i, c in eq.coeff.items()):
                return k * eq.rhs
        return None

    def optimize(
        self,
        objective: dict[int, int],
        warm_start: Optional[dict[int, int]] = None,
    ) -> tuple[Optional[int], Optional[int], Optional[dict[int, int]], Optional[dict[int, int]]]:
        """求线性目标 ``sum(objective[i] * x[i])`` 的最小/最大值。

        ``warm_start`` 可传入一组已知可行赋值，作为分支定界的初始界，
        避免优化阶段重复一次完整可行性搜索。返回
        ``(最小值, 最大值, 最小赋值, 最大赋值)``；系统无解时各项为
        None。无变量时按常数目标（空和为 0）处理。
        """

        if warm_start is None:
            feasible, witness, _ = self.check_feasible()
            if not feasible:
                return None, None, None, None
        else:
            witness = warm_start
        if not self.domains:
            const = 0
            return const, const, {}, {}

        clean_obj = {i: c for i, c in objective.items() if c != 0}
        if not clean_obj:
            return 0, 0, dict(witness), dict(witness)

        # 短路：若目标向量恰好是某条等式左端系数的整数倍，则目标在整个
        # 可行集上为常数（常见于"组净值 == 该组聚合"的回放场景），无需
        # 分支枚举，直接由等式右端推出常数值。
        constant = self._constant_objective_value(clean_obj)
        if constant is not None:
            return constant, constant, dict(witness), dict(witness)

        initial = sum(c * witness[i] for i, c in clean_obj.items())

        d_min = [d[:] for d in self.domains]
        min_assign = self._search(d_min, clean_obj, True, [initial])
        if min_assign is None:
            # 热启动赋值本身即最优端（无更优解）。
            min_assign = dict(witness)
        min_val = sum(c * min_assign[i] for i, c in clean_obj.items())

        d_max = [d[:] for d in self.domains]
        max_assign = self._search(d_max, clean_obj, False, [initial])
        if max_assign is None:
            max_assign = dict(witness)
        max_val = sum(c * max_assign[i] for i, c in clean_obj.items())
        return min_val, max_val, min_assign, max_assign
