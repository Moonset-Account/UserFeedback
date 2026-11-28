"""有界整数区间约束求解器（仅使用 Python 标准库）。

所有变量为有界整数；约束形式为

    lo <= x_i1 + x_i2 + ... + x_ik <= hi

系数均为 +1，``lo`` / ``hi`` 可取 ``None`` 表示该侧无界。
求解采用区间收缩（bounds consistency）加中点二分分支的完备深度
优先搜索；变量域有界，故搜索必然终止。另提供：

- ``bound_of``：在线性表达式（变量之和）上求可行最小/最大值；
- ``minimal_conflict``：不可行时给出删除极小的冲突约束子集（IIS），
  即子集本身不可行、但去掉其中任意一条即可行。
"""

from __future__ import annotations


def _propagate(los, his, cons):
    """对变量界做区间收缩直至不动点；发现矛盾返回 False。

    ``los`` / ``his`` 为可变列表，原地收紧。
    """
    changed = True
    while changed:
        changed = False
        for idxs, clo, chi, _label in cons:
            sum_lo = 0
            sum_hi = 0
            for i in idxs:
                sum_lo += los[i]
                sum_hi += his[i]
            if chi is not None and sum_lo > chi:
                return False
            if clo is not None and sum_hi < clo:
                return False
            for i in idxs:
                # x_i <= chi - sum(lo_j, j != i)
                if chi is not None:
                    nhi = chi - sum_lo + los[i]
                    if nhi < his[i]:
                        his[i] = nhi
                        changed = True
                # x_i >= clo - sum(hi_j, j != i)
                if clo is not None:
                    nlo = clo - sum_hi + his[i]
                    if nlo > los[i]:
                        los[i] = nlo
                        changed = True
                if los[i] > his[i]:
                    return False
    return True


class IntSolver:
    """有界整数变量 + 区间和约束的完备求解器。"""

    def __init__(self):
        self._vars = []  # (name, lo, hi)
        self._idx = {}
        self._cons = []  # (terms: tuple[int], lo, hi, label)

    # ------------------------------------------------------------------ 建模
    def add_var(self, name, lo, hi):
        if name in self._idx:
            raise ValueError(f"duplicate variable: {name!r}")
        lo, hi = int(lo), int(hi)
        if lo > hi:
            raise ValueError(f"empty domain for variable {name!r}")
        self._idx[name] = len(self._vars)
        self._vars.append((name, lo, hi))

    def has_var(self, name):
        return name in self._idx

    def index_of(self, name):
        return self._idx[name]

    def add_con(self, terms, lo=None, hi=None, label=None):
        """添加约束 lo <= sum(terms) <= hi；返回约束编号。"""
        idxs = tuple(sorted({self._idx[t] for t in terms}))
        if lo is not None and hi is not None and int(lo) > int(hi):
            raise ValueError("empty constraint bounds")
        self._cons.append(
            (idxs, None if lo is None else int(lo),
             None if hi is None else int(hi), label))
        return len(self._cons) - 1

    def constraint_label(self, con_id):
        return self._cons[con_id][3]

    @property
    def num_constraints(self):
        return len(self._cons)

    # ------------------------------------------------------------------ 求解
    def feasible(self, only=None, extra=()):
        """判断约束系统是否可行。

        ``only``：仅使用给定编号的约束子集；``extra``：追加临时约束，
        元素形如 ``(terms_idx_tuple, lo, hi)`` 或带 label 的四元组。
        """
        if only is None:
            cons = list(self._cons)
        else:
            cons = [self._cons[i] for i in only]
        for e in extra:
            cons.append((tuple(e[0]), e[1], e[2],
                         e[3] if len(e) > 3 else None))
        los = [v[1] for v in self._vars]
        his = [v[2] for v in self._vars]
        return self._search(los, his, cons)

    def _search(self, los, his, cons):
        if not _propagate(los, his, cons):
            return False
        # 显式栈的深度优先搜索；栈元素为尚未尝试的上半支。
        stack = []  # (los, his, pick, mid)
        while True:
            pick = -1
            for i in range(len(los)):
                if los[i] < his[i]:
                    pick = i
                    break
            if pick == -1:
                return True  # 全部变量已取定且通过收缩检查
            mid = (los[pick] + his[pick]) // 2
            stack.append((los, his, pick, mid))
            nl, nh = los[:], his[:]
            nh[pick] = mid  # 先尝试下半支 [lo, mid]
            if _propagate(nl, nh, cons):
                los, his = nl, nh
                continue
            # 下半支失败，回溯尝试上半支 [mid+1, hi]
            while stack:
                pl, ph, p, m = stack.pop()
                nl, nh = pl[:], ph[:]
                nl[p] = m + 1
                if _propagate(nl, nh, cons):
                    los, his = nl, nh
                    break
            else:
                return False

    # ------------------------------------------------------------------ 推断
    def feasible_with_sum(self, names, lo, hi):
        """在追加约束 lo <= sum(names) <= hi 后判断可行性。"""
        idxs = tuple(sorted({self._idx[n] for n in names}))
        return self.feasible(extra=[(idxs, lo, hi, None)])

    def bound_of(self, names, minimize=True):
        """求 sum(names) 在可行解中的最小/最大值；不可行返回 None。"""
        idxs = tuple(sorted({self._idx[n] for n in names}))
        lo = sum(self._vars[i][1] for i in idxs)
        hi = sum(self._vars[i][2] for i in idxs)
        if not self.feasible():
            return None
        if minimize:
            a, b = lo, hi  # 不变式：<=b 可行，<=a-1 不可行
            while a < b:
                mid = (a + b) // 2
                if self.feasible(extra=[(idxs, None, mid, None)]):
                    b = mid
                else:
                    a = mid + 1
            return a
        a, b = lo, hi  # 不变式：>=a 可行，>=b+1 不可行
        while a < b:
            mid = (a + b + 1) // 2
            if self.feasible(extra=[(idxs, mid, None, None)]):
                a = mid
            else:
                b = mid - 1
        return a

    def minimal_conflict(self):
        """不可行时返回删除极小的冲突约束编号列表；可行时返回空列表。"""
        if self.feasible():
            return []
        ids = list(range(len(self._cons)))
        for c in list(ids):
            trial = [i for i in ids if i != c]
            if not self.feasible(only=trial):
                ids = trial
        return ids
