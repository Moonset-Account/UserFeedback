"""约束求解：SAT 可行性、声明数最小化、极小不可满足核（MUS）。

全部基于 Python 标准库实现，不依赖外部 SAT 求解器。

变量编码
========
对每个"实际出现的组件版本"的每个候选条款建立一个布尔变量：
``x[版本, 条款] = True`` 表示该版本选择该条款。同一版本即便散落在多个
安装包中也只对应同一组变量，因此跨包条款一致性是编码的自然结果。

子句
====
1. 每个出现版本恰好选择一个条款（至少一子句 + 至多一 pairwise 子句）；
2. 条款互斥项 -> 二元否定子句；
3. 义务经关系沿依赖边按规则表传递后，冲突义务对 / 禁用义务 -> 否定子句。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .model import AuditModel, Relationship, Term

# 文字约定：变量下标 i>=0，正文字 i+1，负文字 -(i+1)


class NoSolution(Exception):
    """当前活动约束集不存在一致的条款选择。"""


@dataclass(frozen=True)
class Atom:
    """可单独删除的输入约束原子，冲突核的最小单位。"""

    atom_id: str
    kind: str  # file | relationship | mutex | conflict_policy | forbidden_policy
    description: str
    evidence: dict
    files: tuple[dict, ...] = ()


@dataclass
class Problem:
    model: AuditModel
    atoms: tuple[Atom, ...]
    active_atoms: frozenset[str]
    present: tuple[tuple[str, str], ...]
    var_index: dict[tuple[tuple[str, str], str], int]
    clauses: tuple[frozenset[int], ...]
    # (版本, 义务) -> 可把该义务传递到此版本的下层版本集合
    reachable: dict[tuple[tuple[str, str], str], frozenset[tuple[str, str]]]
    active_relationships: tuple[Relationship, ...]
    # 最近一次优化/求解得到的完整赋值，供通知溯源复用
    last_assignment: Optional[dict[int, bool]] = None

    # ------------------------------------------------------------------ #
    # 构造
    # ------------------------------------------------------------------ #
    @classmethod
    def build(
        cls,
        model: AuditModel,
        active_atoms: Optional[frozenset[str]] = None,
    ) -> "Problem":
        atoms = _build_atoms(model)
        if active_atoms is None:
            active_atoms = frozenset(a.atom_id for a in atoms)

        active_files = [
            f for f in model.files if f"file:{f.package_id}:{f.path}" in active_atoms
        ]
        present = sorted({(f.component, f.version) for f in active_files})
        present_set = frozenset(present)

        active_rels = tuple(
            r
            for r in model.relationships
            if f"rel:{r.relation}:{r.upper[0]}/{r.upper[1]}->{r.lower[0]}/{r.lower[1]}"
            in active_atoms
        )

        var_index: dict[tuple[tuple[str, str], str], int] = {}
        for v in present:
            for term in model.components[v].terms:
                var_index[(v, term.term_id)] = len(var_index)

        reachable = _compute_reachability(model, present, active_rels)

        raw_clauses: set[frozenset[int]] = set()
        for v in present:
            _add_exactly_one(raw_clauses, var_index, v, model)
        for atom in atoms:
            if atom.atom_id not in active_atoms:
                continue
            if atom.kind == "mutex":
                _add_mutex_clause(raw_clauses, var_index, atom)
            elif atom.kind == "conflict_policy":
                _add_conflict_clause(raw_clauses, var_index, reachable, model, atom, present_set)
            elif atom.kind == "forbidden_policy":
                _add_forbidden_clause(raw_clauses, var_index, reachable, model, atom, present_set)

        return cls(
            model=model,
            atoms=atoms,
            active_atoms=active_atoms,
            present=tuple(present),
            var_index=var_index,
            clauses=tuple(sorted(raw_clauses, key=lambda c: sorted(c))),
            reachable=reachable,
            active_relationships=active_rels,
        )

    # ------------------------------------------------------------------ #
    # 可行性
    # ------------------------------------------------------------------ #
    def solve(self) -> dict[int, bool]:
        """返回一个满足全部子句的完整赋值；无解抛 NoSolution。"""
        result = dpll(self.clauses, len(self.var_index), {})
        if result is None:
            raise NoSolution("不存在一致的条款选择")
        return result

    def is_satisfiable(self) -> bool:
        try:
            self.solve()
        except NoSolution:
            return False
        return True

    # ------------------------------------------------------------------ #
    # 最小化随附声明数
    # ------------------------------------------------------------------ #
    def optimize_notices(self) -> tuple[int, dict[int, bool]]:
        """在可行解中最小化全局不同声明标识数，返回 (最小数, 最优赋值)。"""
        seed = self.solve()  # 先取得一个可行解作为初始上界
        best_cost = self._notice_cost(seed)
        best_assignment = dict(seed)
        self.last_assignment = best_assignment
        if best_cost == 0 or not self.present:
            return best_cost, best_assignment

        domains = {
            v: [term.term_id for term in self.model.components[v].terms]
            for v in self.present
        }

        def term_notices(v: tuple[str, str], term_id: str) -> frozenset[str]:
            term = _term_of(self.model, v, term_id)
            return frozenset(
                self.model.notice_id_for(o) for o in term.obligations
            )

        ordered = list(self.present)

        def dfs(
            index: int,
            used_notices: frozenset[str],
            assignment: dict[int, bool],
        ) -> None:
            nonlocal best_cost, best_assignment
            # 已用声明单调不减：严格超过当前最优即可安全剪枝
            if len(used_notices) > best_cost:
                return
            if index == len(ordered):
                if len(used_notices) < best_cost:
                    best_cost = len(used_notices)
                    best_assignment = dict(assignment)
                return

            v = ordered[index]
            # 先尝试声明数少的条款，尽快压低上界
            candidates = sorted(
                domains[v], key=lambda t: (len(term_notices(v, t)), t)
            )
            for term_id in candidates:
                updates = {
                    self.var_index[(v, other)]: other == term_id
                    for other in domains[v]
                }
                if not self._consistent_with(assignment, updates):
                    continue
                dfs(
                    index + 1,
                    used_notices | term_notices(v, term_id),
                    {**assignment, **updates},
                )

        dfs(0, frozenset(), {})
        self.last_assignment = best_assignment
        return best_cost, best_assignment

    # ------------------------------------------------------------------ #
    # 赋值评估
    # ------------------------------------------------------------------ #
    def _notice_cost(self, assignment: dict[int, bool]) -> int:
        notices: set[str] = set()
        for (v, term_id), var in self.var_index.items():
            if assignment.get(var, False):
                term = _term_of(self.model, v, term_id)
                notices.update(self.model.notice_id_for(o) for o in term.obligations)
        return len(notices)

    def _consistent_with(
        self, base: dict[int, bool], updates: dict[int, bool]
    ) -> bool:
        """检查在 base 上叠加 updates 后是否有子句被完全证伪。"""
        merged = dict(base)
        merged.update(updates)
        for clause in self.clauses:
            violated = True
            for lit in clause:
                var = abs(lit) - 1
                if var not in merged:
                    violated = False
                    break
                value = merged[var]
                if lit > 0:
                    if value:
                        violated = False
                        break
                elif not value:
                    violated = False
                    break
            if violated:
                return False
        return True

    def effective_obligations(
        self, assignment: dict[int, bool]
    ) -> dict[tuple[str, str], frozenset[str]]:
        """根据完整赋值计算每个出现版本的有效义务（自带 + 传递）。"""
        chosen_term: dict[tuple[str, str], Term] = {}
        for (v, term_id), var in self.var_index.items():
            if assignment.get(var, False):
                chosen_term[v] = _term_of(self.model, v, term_id)

        result: dict[tuple[str, str], frozenset[str]] = {}
        for v in self.present:
            obligations: set[str] = set(chosen_term[v].obligations)
            for obligation in list(_all_obligations(self.model)):
                lowers = self.reachable.get((v, obligation), frozenset())
                for lower in lowers:
                    if lower in chosen_term and obligation in chosen_term[lower].obligations:
                        obligations.add(obligation)
                        break
            result[v] = frozenset(obligations)
        return result

    def selection(
        self, assignment: dict[int, bool]
    ) -> list[tuple[tuple[str, str], str]]:
        out = []
        for v in self.present:
            for term in self.model.components[v].terms:
                if assignment[self.var_index[(v, term.term_id)]]:
                    out.append((v, term.term_id))
                    break
        return out


# ---------------------------------------------------------------------- #
# 原子构建
# ---------------------------------------------------------------------- #
def _build_atoms(model: AuditModel) -> tuple[Atom, ...]:
    atoms: list[Atom] = []

    # 1) 打包文件 -> 版本出现
    for f in model.files:
        atoms.append(
            Atom(
                atom_id=f"file:{f.package_id}:{f.path}",
                kind="file",
                description=(
                    f"安装包 {f.package_id} 中的文件 {f.path} "
                    f"引入组件版本 {f.component}/{f.version}"
                ),
                evidence={
                    "package_id": f.package_id,
                    "path": f.path,
                    "component": f.component,
                    "version": f.version,
                },
                files=(
                    {
                        "package_id": f.package_id,
                        "path": f.path,
                        "component": f.component,
                        "version": f.version,
                    },
                ),
            )
        )

    # 2) 关系边
    for r in model.relationships:
        atoms.append(
            Atom(
                atom_id=(
                    f"rel:{r.relation}:{r.upper[0]}/{r.upper[1]}"
                    f"->{r.lower[0]}/{r.lower[1]}"
                ),
                kind="relationship",
                description=(
                    f"{r.upper[0]}/{r.upper[1]} 通过 {r.relation} 使用 "
                    f"{r.lower[0]}/{r.lower[1]}，义务按规则表向上传递"
                ),
                evidence={
                    "relation": r.relation,
                    "upper": {"component": r.upper[0], "version": r.upper[1]},
                    "lower": {"component": r.lower[0], "version": r.lower[1]},
                },
            )
        )

    # 3) 条款互斥（对称化，无序对只生成一个原子）
    pairs: dict[frozenset[str], set[str]] = {}
    for cv in model.components.values():
        for term in cv.terms:
            for other in term.incompatible_terms:
                key = frozenset((term.global_id, other))
                pairs.setdefault(key, set()).add(term.global_id)
    for key, declared_by in sorted(pairs.items(), key=lambda kv: sorted(kv[0])):
        a, b = sorted(key)
        atoms.append(
            Atom(
                atom_id=f"mutex:{a}|{b}",
                kind="mutex",
                description=f"条款互斥：{a} 与 {b} 不能同时选择",
                evidence={
                    "terms": [a, b],
                    "declared_by": sorted(declared_by),
                },
            )
        )

    # 4) 冲突义务对策略
    for pair in model.conflicting_obligations:
        a, b = sorted(pair)
        atoms.append(
            Atom(
                atom_id=f"conflict:{a}|{b}",
                kind="conflict_policy",
                description=f"义务冲突策略：{a} 与 {b} 不得在同一组件版本上共存",
                evidence={"obligations": [a, b], "source": "conflicting_obligations"},
            )
        )

    # 5) 禁用义务策略
    for obligation in sorted(model.forbidden_obligations):
        atoms.append(
            Atom(
                atom_id=f"forbidden:{obligation}",
                kind="forbidden_policy",
                description=f"禁用义务策略：任何组件版本不得有效持有 {obligation}",
                evidence={"obligation": obligation, "source": "forbidden_obligations"},
            )
        )

    return tuple(atoms)


# ---------------------------------------------------------------------- #
# 可达性：义务沿"允许传递该义务"的关系边向上层方向传播
# ---------------------------------------------------------------------- #
def _compute_reachability(
    model: AuditModel,
    present: list[tuple[str, str]],
    relationships: tuple[Relationship, ...],
) -> dict[tuple[tuple[str, str], str], frozenset[tuple[str, str]]]:
    obligations = sorted(_all_obligations(model))
    # 按关系类型建邻接表：upper -> [lower...]
    adj: dict[str, dict[tuple[str, str], list[tuple[str, str]]]] = {
        rt: {} for rt in model.rule_table.propagation
    }
    for rel in relationships:
        adj[rel.relation].setdefault(rel.upper, []).append(rel.lower)

    reachable: dict[tuple[tuple[str, str], str], frozenset[tuple[str, str]]] = {}
    for start in present:
        for obligation in obligations:
            seen: set[tuple[str, str]] = set()
            frontier = [start]
            while frontier:
                node = frontier.pop()
                for relation, neighbors in adj.items():
                    if not model.rule_table.propagates(relation, obligation):
                        continue
                    for nxt in neighbors.get(node, ()):
                        if nxt not in seen:
                            seen.add(nxt)
                            frontier.append(nxt)
            if seen:
                reachable[(start, obligation)] = frozenset(seen)
    return reachable


def _all_obligations(model: AuditModel) -> frozenset[str]:
    out: set[str] = set()
    for cv in model.components.values():
        for term in cv.terms:
            out.update(term.obligations)
    return frozenset(out)


# ---------------------------------------------------------------------- #
# 子句生成
# ---------------------------------------------------------------------- #
def _add_exactly_one(
    clauses: set[frozenset[int]],
    var_index: dict[tuple[tuple[str, str], str], int],
    v: tuple[str, str],
    model: AuditModel,
) -> None:
    vars_ = [var_index[(v, t.term_id)] for t in model.components[v].terms]
    # 至少选一个
    clauses.add(frozenset(i + 1 for i in vars_))
    # 至多一个
    for i in range(len(vars_)):
        for j in range(i + 1, len(vars_)):
            clauses.add(frozenset((-(vars_[i] + 1), -(vars_[j] + 1))))


def _add_mutex_clause(
    clauses: set[frozenset[int]],
    var_index: dict[tuple[tuple[str, str], str], int],
    atom: Atom,
) -> None:
    a, b = atom.evidence["terms"]
    va = _var_for_global_term(var_index, a)
    vb = _var_for_global_term(var_index, b)
    if va is not None and vb is not None:
        clauses.add(frozenset((-(va + 1), -(vb + 1))))


def _add_conflict_clause(
    clauses: set[frozenset[int]],
    var_index: dict[tuple[tuple[str, str], str], int],
    reachable: dict[tuple[tuple[str, str], str], frozenset[tuple[str, str]]],
    model: AuditModel,
    atom: Atom,
    present_set: frozenset[tuple[str, str]],
) -> None:
    obligation_a, obligation_b = atom.evidence["obligations"]
    for v in sorted(present_set):
        carriers_a = _carrying_terms(
            v, obligation_a, model, reachable, var_index, present_set
        )
        carriers_b = _carrying_terms(
            v, obligation_b, model, reachable, var_index, present_set
        )
        # 任意使 v 持有 a 的条款与任意使 v 持有 b 的条款不得同时选择
        for var_a in carriers_a:
            for var_b in carriers_b:
                clauses.add(frozenset((-(var_a + 1), -(var_b + 1))))


def _add_forbidden_clause(
    clauses: set[frozenset[int]],
    var_index: dict[tuple[tuple[str, str], str], int],
    reachable: dict[tuple[tuple[str, str], str], frozenset[tuple[str, str]]],
    model: AuditModel,
    atom: Atom,
    present_set: frozenset[tuple[str, str]],
) -> None:
    obligation = atom.evidence["obligation"]
    for v in sorted(present_set):
        for var in _carrying_terms(
            v, obligation, model, reachable, var_index, present_set
        ):
            # 任一使 v 有效持有该禁用义务的条款都不可选
            clauses.add(frozenset((-(var + 1),)))


def _carrying_terms(
    target: tuple[str, str],
    obligation: str,
    model: AuditModel,
    reachable: dict[tuple[tuple[str, str], str], frozenset[tuple[str, str]]],
    var_index: dict[tuple[tuple[str, str], str], int],
    present_set: frozenset[tuple[str, str]],
) -> set[int]:
    """选择后会让 target 有效持有 obligation 的条款变量集合。"""
    out: set[int] = set()
    # 自身条款自带
    for term in model.components[target].terms:
        if obligation in term.obligations and (target, term.term_id) in var_index:
            out.add(var_index[(target, term.term_id)])
    # 下层条款经传递带入
    for lower in sorted(reachable.get((target, obligation), frozenset())):
        if lower not in present_set:
            continue
        for term in model.components[lower].terms:
            if obligation in term.obligations and (lower, term.term_id) in var_index:
                out.add(var_index[(lower, term.term_id)])
    return out


def _var_for_global_term(
    var_index: dict[tuple[tuple[str, str], str], int], global_term_id: str
) -> Optional[int]:
    head, term_id = global_term_id.split("#", 1)
    component, version = head.split("/", 1)
    return var_index.get(((component, version), term_id))


# ---------------------------------------------------------------------- #
# DPLL SAT 求解器
# ---------------------------------------------------------------------- #
def dpll(
    clauses: tuple[frozenset[int], ...],
    n_vars: int,
    assignment: dict[int, bool],
) -> Optional[dict[int, bool]]:
    assignment = dict(assignment)

    # 单元传播
    changed = True
    while changed:
        changed = False
        for clause in clauses:
            unassigned: list[int] = []
            satisfied = False
            for lit in clause:
                var = abs(lit) - 1
                if var not in assignment:
                    unassigned.append(lit)
                else:
                    value = assignment[var]
                    if (lit > 0 and value) or (lit < 0 and not value):
                        satisfied = True
                        break
            if satisfied:
                continue
            if not unassigned:
                return None
            if len(unassigned) == 1:
                lit = unassigned[0]
                assignment[abs(lit) - 1] = lit > 0
                changed = True

    if len(assignment) == n_vars:
        return assignment

    # 纯文字（可选优化）
    polarities: dict[int, set[bool]] = {}
    for clause in clauses:
        for lit in clause:
            var = abs(lit) - 1
            if var not in assignment:
                polarities.setdefault(var, set()).add(lit > 0)
    for var, pols in polarities.items():
        if len(pols) == 1:
            value = next(iter(pols))
            result = dpll(clauses, n_vars, {**assignment, var: value})
            if result is not None:
                return result
            return None

    # 分支：选出现频次最高的未赋值变量
    freq: dict[int, int] = {}
    for clause in clauses:
        for lit in clause:
            var = abs(lit) - 1
            if var not in assignment:
                freq[var] = freq.get(var, 0) + 1
    var = max(freq, key=lambda i: (freq[i], -i))
    for value in (True, False):
        result = dpll(clauses, n_vars, {**assignment, var: value})
        if result is not None:
            return result
    return None


def _term_of(model: AuditModel, v: tuple[str, str], term_id: str):
    for term in model.components[v].terms:
        if term.term_id == term_id:
            return term
    raise KeyError(f"版本 {v} 不存在条款 {term_id}")
