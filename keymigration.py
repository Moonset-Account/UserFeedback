"""keymigration — 自引用表主键重排的迁移规划与回放模块。

问题模型
--------
一批自引用行需要把主键从旧值重排到目标值。迁移被切成若干次**提交**，
每次提交是一组有上限（``max_updates_per_commit``）的更新（行移动或外键改值
各计一次）。应用查询在每个已提交快照上都必须看到可解析的（立即校验）外键；
事务尾校验的外键只要求在最终快照可解析。

观察窗与别名
------------
行在某次提交中离开旧键 ``k`` 后，``k`` 在随后的 ``observation_window`` 个
快照内保持为指向该行的**可读别名**（查询持有的旧键仍指向原行）。别名存续
期间该键不可被其它行占用；别名的剩余寿命降到 1 时，下一次提交即可复用该键
（该提交产生的新快照中别名刚好过期）。

临时键
------
只有 ``temp_keys`` 中声明的键允许被临时占用，用于打破键环。目标键被占用且
观察窗未过期时，行只能先移动到临时键。

规划目标
--------
``plan_migration`` 用广度优先搜索按提交数分层，返回**提交数最少**的合法
方案；若静态约束冲突或搜索耗尽，抛出 ``InfeasibleError`` 并列出冲突。
``replay`` 独立回放一份方案，逐提交校验合法性并产出每个快照的可写键与
可读别名。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass


# ---------------------------------------------------------------- 输入模型

@dataclass(frozen=True)
class Row:
    """一行记录：当前键、目标键、参与唯一约束的其它列取值。"""

    row_id: str
    key: int
    target_key: int
    attrs: tuple = ()  # ((列名, 值), ...)，配合 Problem.unique_columns 使用


@dataclass(frozen=True)
class ForeignKey:
    """外键：引用方行 -> 目标行。deferred=False 立即校验，True 事务尾校验。"""

    name: str
    row_id: str
    target_id: str
    deferred: bool = False


@dataclass(frozen=True)
class Problem:
    """迁移问题定义。"""

    rows: tuple
    foreign_keys: tuple = ()
    temp_keys: tuple = ()           # 允许临时占用的键
    max_updates_per_commit: int = 1  # 每次提交的更新数上限
    observation_window: int = 0      # 旧键保持可读别名的提交数
    unique_columns: tuple = ()       # 除主键外声明的唯一列
    max_commits: int = 32            # 搜索的提交数上限


# ---------------------------------------------------------------- 输出模型

@dataclass(frozen=True)
class Move:
    row_id: str
    from_key: int
    to_key: int


@dataclass(frozen=True)
class FkUpdate:
    fk_name: str
    from_value: int
    to_value: int


@dataclass(frozen=True)
class Commit:
    """一次提交：一组行移动 + 一组外键改值（可为空，表示等待别名过期）。"""

    index: int
    moves: tuple = ()
    fk_updates: tuple = ()


@dataclass(frozen=True)
class Snapshot:
    """一个已提交快照的可见性视图。

    writable_keys:    下一次提交可写入的键（未被占用且无剩余寿命 > 1 的别名）。
    readable_aliases: 旧键 -> 行 的可读别名（观察窗内仍指向原行）。
    """

    index: int
    keys: dict              # row_id -> 当前键
    fk_values: dict         # fk_name -> 当前外键值
    writable_keys: tuple
    readable_aliases: dict  # 键 -> row_id


@dataclass(frozen=True)
class Plan:
    commits: tuple
    snapshots: tuple  # snapshots[0] 为初始快照，snapshots[i] 为第 i 次提交后

    @property
    def commit_count(self) -> int:
        return len(self.commits)


class InfeasibleError(Exception):
    """约束无法同时满足。conflicts 列出全部冲突。"""

    def __init__(self, conflicts):
        self.conflicts = tuple(conflicts)
        super().__init__("; ".join(self.conflicts))


class ReplayError(Exception):
    """回放时发现方案不合法。"""


# ---------------------------------------------------------------- 静态校验

def _static_conflicts(p: Problem) -> list:
    conflicts = []
    ids = [r.row_id for r in p.rows]
    if len(set(ids)) != len(ids):
        conflicts.append("行标识重复")
    old = [r.key for r in p.rows]
    dup = sorted({k for k in old if old.count(k) > 1})
    if dup:
        conflicts.append(f"初始主键重复（唯一约束）: 键 {dup}")
    tgt = [r.target_key for r in p.rows]
    dup = sorted({k for k in tgt if tgt.count(k) > 1})
    if dup:
        conflicts.append(f"目标主键冲突（唯一约束）: 键 {dup} 被多行作为目标")
    for t in p.temp_keys:
        if t in tgt:
            conflicts.append(f"临时键 {t} 同时是某行的目标键，不能作为临时占用键")
    known = set(ids)
    for fk in p.foreign_keys:
        if fk.row_id not in known or fk.target_id not in known:
            conflicts.append(f"外键 {fk.name} 引用了不存在的行")
    for col in p.unique_columns:
        seen = {}
        for r in p.rows:
            v = dict(r.attrs).get(col)
            if v in seen:
                conflicts.append(
                    f"唯一列 {col} 取值冲突: {seen[v]} 与 {r.row_id} 均为 {v!r}"
                )
            seen[v] = r.row_id
    if p.max_updates_per_commit < 1:
        conflicts.append("每步更新上限必须 >= 1")
    if p.observation_window < 0:
        conflicts.append("观察窗必须 >= 0")
    return conflicts


# ---------------------------------------------------------------- 求解器

class _Solver:
    """状态 = (各行当前键, 各外键当前值, 别名表((键,行,剩余寿命), ...))。"""

    def __init__(self, problem: Problem):
        self.p = problem
        self.row_ids = tuple(r.row_id for r in problem.rows)
        self.n = len(self.row_ids)
        self.index = {rid: i for i, rid in enumerate(self.row_ids)}
        self.old = tuple(r.key for r in problem.rows)
        self.targets = tuple(r.target_key for r in problem.rows)
        self.temp_keys = tuple(problem.temp_keys)
        self.W = problem.observation_window
        self.B = problem.max_updates_per_commit
        self.universe = tuple(
            sorted(set(self.old) | set(self.targets) | set(self.temp_keys))
        )
        self.universe_set = set(self.universe)
        self.fk_names = tuple(f.name for f in problem.foreign_keys)
        self.fk_row = tuple(self.index[f.row_id] for f in problem.foreign_keys)
        self.fk_target = tuple(self.index[f.target_id] for f in problem.foreign_keys)
        self.fk_deferred = tuple(f.deferred for f in problem.foreign_keys)
        self.nslots = len(self.fk_names)

    # ---------------- 基本判断 ----------------

    def _start(self):
        return (
            self.old,
            tuple(self.old[t] for t in self.fk_target),
            (),
        )

    def _is_goal(self, st) -> bool:
        keys, fkvals, _ = st
        if keys != self.targets:
            return False
        return all(
            fkvals[s] == self.targets[self.fk_target[s]] for s in range(self.nslots)
        )

    # ---------------- 状态转移 ----------------

    def _post_move_keys(self, st, moves):
        """只施加行移动（不校验外键），返回移动后的键元组；不合法返回 None。"""
        keys, _, aliases = st
        W = self.W
        alias_ttl = {k: ttl for k, _, ttl in aliases}
        occupied = {}
        for r, k in enumerate(keys):
            occupied[k] = r

        for r, d in moves.items():
            if d == keys[r] or d not in self.universe_set:
                return None

        # 可写键：未被占用，且无剩余寿命 > 1 的别名。
        # W == 0 时，本提交内先移动的行让出的键可被同提交后续移动复用（有序级联）。
        free = set()
        for k in self.universe:
            if k in occupied:
                continue
            if alias_ttl.get(k, 0) > 1:
                continue
            free.add(k)
        pending = dict(moves)
        order = []
        while pending:
            for r in list(pending):
                d = pending[r]
                if d in free:
                    free.discard(d)
                    if W == 0:
                        free.add(keys[r])
                    order.append((r, d))
                    del pending[r]
                    break
            else:
                return None

        post_keys = list(keys)
        for r, d in order:
            post_keys[r] = d
        post_keys = tuple(post_keys)
        if len(set(post_keys)) != self.n:
            return None
        return post_keys

    def _apply(self, st, moves, fk_values):
        """施加一次提交，返回新状态；不合法返回 None。

        moves:     {行下标: 目标键}
        fk_values: {外键槽下标: 新值}
        """
        keys, fkvals, aliases = st
        moves = moves or {}
        fk_values = fk_values or {}
        W = self.W
        post_keys = self._post_move_keys(st, moves)
        if post_keys is None:
            return None
        order = list(moves.items())

        # 别名：旧的剩余寿命 -1（归零即消失），新腾出的键建立别名。
        post_alias = {}
        for k, r, ttl in aliases:
            if ttl > 1:
                post_alias[k] = (r, ttl - 1)
        if W > 0:
            for r, _ in order:
                post_alias[keys[r]] = (r, W)
        if any(k in post_keys for k in post_alias):
            return None  # 别名键必须未被占用

        post_fk = list(fkvals)
        for s, v in fk_values.items():
            if v not in self.universe_set:
                return None
            post_fk[s] = v
        post_fk = tuple(post_fk)

        # 立即校验外键：新快照中必须可解析（当前键或可读别名）。
        for s in range(self.nslots):
            if self.fk_deferred[s]:
                continue
            t = self.fk_target[s]
            v = post_fk[s]
            if v == post_keys[t]:
                continue
            ar = post_alias.get(v)
            if ar is None or ar[0] != t:
                return None

        aliases_out = tuple(sorted((k, r, ttl) for k, (r, ttl) in post_alias.items()))
        return (post_keys, post_fk, aliases_out)

    def _transitions(self, st):
        """枚举所有合法的非空/空（等待）提交及其后继状态。"""
        keys, fkvals, aliases = st
        B = self.B
        W = self.W
        alias_ttl = {k: ttl for k, _, ttl in aliases}
        occupied = set(keys)

        # 候选移动：只走向目标键；目标键不可写时才考虑声明的临时键。
        # W == 0 时允许目标键仍被占用（同提交内可能先让位），由 _apply 排序裁决。
        per_row = []
        for r in range(self.n):
            if keys[r] == self.targets[r]:
                continue
            dests = []
            t = self.targets[r]
            if alias_ttl.get(t, 0) <= 1 and (t not in occupied or W == 0):
                dests.append(t)
            if not dests:
                for tk in self.temp_keys:
                    if alias_ttl.get(tk, 0) <= 1 and (tk not in occupied or W == 0):
                        dests.append(tk)
            if dests:
                per_row.append((r, dests))

        move_sets = [()]
        for r, dests in per_row:
            nxt = list(move_sets)
            for ms in move_sets:
                used = {d for _, d in ms}
                for d in dests:
                    if d not in used and len(ms) < B:
                        nxt.append(ms + ((r, d),))
            move_sets = nxt

        out = []
        for ms in move_sets:
            moves = dict(ms)
            pkeys = self._post_move_keys(st, moves)
            if pkeys is None:
                continue
            # 外键候选新值：目标行的当前键，或目标行的最终键（已到位时）。
            per_slot = []
            for s in range(self.nslots):
                t = self.fk_target[s]
                cur = fkvals[s]
                cands = []
                v = pkeys[t]
                if v != cur:
                    cands.append(v)
                f = self.targets[t]
                if pkeys[t] == f and f != cur and f not in cands:
                    cands.append(f)
                per_slot.append(cands)
            fk_sets = [()]
            for s in range(self.nslots):
                nxt = list(fk_sets)
                for fs in fk_sets:
                    if len(ms) + len(fs) < B:
                        for v in per_slot[s]:
                            nxt.append(fs + ((s, v),))
                fk_sets = nxt
            for fs in fk_sets:
                ns = self._apply(st, moves, dict(fs))
                if ns is not None:
                    out.append(((ms, fs), ns))
        return out

    # ---------------- 搜索 ----------------

    def solve(self):
        """BFS 按提交数分层，返回动作序列；无解返回 None。"""
        start = self._start()
        if self._is_goal(start):
            return []
        depth = {start: 0}
        parent = {start: None}
        q = deque([start])
        while q:
            st = q.popleft()
            d = depth[st]
            if d >= self.p.max_commits:
                continue
            for action, ns in self._transitions(st):
                if ns in depth:
                    continue
                depth[ns] = d + 1
                parent[ns] = (st, action)
                if self._is_goal(ns):
                    return self._reconstruct(parent, ns)
                q.append(ns)
        return None

    @staticmethod
    def _reconstruct(parent, st):
        actions = []
        while parent[st] is not None:
            prev, act = parent[st]
            actions.append(act)
            st = prev
        actions.reverse()
        return actions

    def cycle_hints(self) -> list:
        """检测移动依赖中的键环，用于不可行报告。"""
        occ = {}
        for i, k in enumerate(self.old):
            occ[k] = i
        nxt = {}
        for i in range(self.n):
            if self.old[i] != self.targets[i]:
                j = occ.get(self.targets[i])
                if j is not None and j != i:
                    nxt[i] = j
        hints = []
        seen = set()
        for i in nxt:
            if i in seen:
                continue
            path = []
            cur = i
            while cur in nxt and cur not in seen:
                seen.add(cur)
                path.append(cur)
                cur = nxt[cur]
            if cur in path:
                cyc = path[path.index(cur):]
                names = " -> ".join(self.row_ids[c] for c in cyc + [cyc[0]])
                hints.append(
                    f"检测到键环 {names}：需要可用临时键或更大的每步更新上限"
                )
        return hints

    # ---------------- 结果构造 ----------------

    def _snapshot(self, index, st) -> Snapshot:
        keys, fkvals, aliases = st
        live = {k: r for k, r, ttl in aliases if ttl > 0}
        ttl_of = {k: ttl for k, _, ttl in aliases}
        occupied = set(keys)
        writable = tuple(
            k
            for k in self.universe
            if k not in occupied and ttl_of.get(k, 0) <= 1
        )
        return Snapshot(
            index=index,
            keys={self.row_ids[i]: keys[i] for i in range(self.n)},
            fk_values={self.fk_names[s]: fkvals[s] for s in range(self.nslots)},
            writable_keys=writable,
            readable_aliases={k: self.row_ids[r] for k, r in live.items()},
        )

    def build_result(self, actions):
        st = self._start()
        snapshots = [self._snapshot(0, st)]
        commits = []
        for i, (ms, fs) in enumerate(actions, start=1):
            moves = tuple(Move(self.row_ids[r], st[0][r], d) for r, d in ms)
            fks = tuple(FkUpdate(self.fk_names[s], st[1][s], v) for s, v in fs)
            commits.append(Commit(index=i, moves=moves, fk_updates=fks))
            st = self._apply(st, dict(ms), dict(fs))
            snapshots.append(self._snapshot(i, st))
        return commits, snapshots


# ---------------------------------------------------------------- 公开 API

def plan_migration(problem: Problem) -> Plan:
    """求提交数最少的合法迁移方案；约束无法同时满足时抛 InfeasibleError。"""
    conflicts = _static_conflicts(problem)
    if conflicts:
        raise InfeasibleError(conflicts)
    solver = _Solver(problem)
    actions = solver.solve()
    if actions is None:
        raise InfeasibleError(
            [f"在 {problem.max_commits} 次提交上限内未找到合法方案"]
            + solver.cycle_hints()
        )
    commits, snapshots = solver.build_result(actions)
    return Plan(commits=tuple(commits), snapshots=tuple(snapshots))


def replay(problem: Problem, commits) -> tuple:
    """回放一份方案：逐提交校验合法性，返回全部快照（含初始快照）。

    任一提交不合法、或回放结束未达到目标状态，抛 ReplayError。
    """
    conflicts = _static_conflicts(problem)
    if conflicts:
        raise InfeasibleError(conflicts)
    solver = _Solver(problem)
    st = solver._start()
    snapshots = [solver._snapshot(0, st)]
    for commit in commits:
        moves = {}
        for mv in commit.moves:
            r = solver.index.get(mv.row_id)
            if r is None:
                raise ReplayError(f"提交 {commit.index}: 未知行 {mv.row_id!r}")
            if st[0][r] != mv.from_key:
                raise ReplayError(
                    f"提交 {commit.index}: 行 {mv.row_id} 当前键为 "
                    f"{st[0][r]}，而非 {mv.from_key}"
                )
            moves[r] = mv.to_key
        fks = {}
        for fu in commit.fk_updates:
            if fu.fk_name not in solver.fk_names:
                raise ReplayError(f"提交 {commit.index}: 未知外键 {fu.fk_name!r}")
            s = solver.fk_names.index(fu.fk_name)
            if st[1][s] != fu.from_value:
                raise ReplayError(
                    f"提交 {commit.index}: 外键 {fu.fk_name} 当前值为 "
                    f"{st[1][s]}，而非 {fu.from_value}"
                )
            fks[s] = fu.to_value
        ns = solver._apply(st, moves, fks)
        if ns is None:
            raise ReplayError(
                f"提交 {commit.index} 不合法：违反唯一约束、立即外键或可写键规则"
            )
        st = ns
        snapshots.append(solver._snapshot(commit.index, st))
    if not solver._is_goal(st):
        raise ReplayError("回放结束未达到目标状态（目标键与事务尾外键未就位）")
    return tuple(snapshots)
